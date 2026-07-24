"""User-scoped SQLAlchemy repository implementations."""

import json
import secrets
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from personal_agent.domain.enums import MemoryStatus, RunStatus
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import (
    InboundMessage,
    MemoryRecord,
    OutboundMessage,
    RunRecord,
)
from personal_agent.persistence.tables import (
    ApprovalRequestTable,
    MemoryEventTable,
    MessageTable,
    RunTable,
    SessionSummaryTable,
    SessionTable,
    UserMemoryTable,
)

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _token_hash(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def _key_hash(key: str) -> str:
    return sha256(key.encode("utf-8")).hexdigest()


def _ensure_aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _memory_record(row: UserMemoryTable, *, status: MemoryStatus | None = None) -> MemoryRecord:
    return MemoryRecord(
        memory_id=row.memory_id,
        user_id=row.user_id,
        key=row.memory_key,
        value=row.memory_value,
        source_message_id=row.source_message_id,
        confidence=row.confidence,
        importance=row.importance,
        status=status or row.status,
        valid_from=_ensure_aware(row.valid_from),
        valid_to=_ensure_aware(row.valid_to) if row.valid_to else None,
        superseded_by=row.superseded_by,
    )


def _run_record(row: RunTable) -> RunRecord:
    return RunRecord(
        run_id=row.run_id,
        input_message_id=row.input_message_id,
        output_message_id=row.output_message_id,
        user_id=row.user_id,
        session_id=row.session_id,
        execution_mode=row.execution_mode,
        skill_name=row.skill_name,
        skill_version=row.skill_version,
        skill_hash=row.skill_hash,
        status=row.status,
        error_code=row.error_code,
        created_at=_ensure_aware(row.created_at),
        completed_at=_ensure_aware(row.completed_at) if row.completed_at else None,
    )


class SqlMessageRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def append(self, message: InboundMessage | OutboundMessage) -> None:
        role = "user" if isinstance(message, InboundMessage) else "assistant"
        try:
            async with self._sessions() as session, session.begin():
                session_row = await session.get(
                    SessionTable,
                    (message.session_id, message.user_id),
                )
                if session_row is None:
                    session.add(
                        SessionTable(
                            session_id=message.session_id,
                            user_id=message.user_id,
                            created_at=message.created_at,
                            updated_at=message.created_at,
                        )
                    )
                else:
                    session_row.updated_at = message.created_at
                session.add(
                    MessageTable(
                        message_id=message.message_id,
                        session_id=message.session_id,
                        user_id=message.user_id,
                        role=role,
                        content=message.content,
                        created_at=message.created_at,
                    )
                )
        except SQLAlchemyError as error:
            raise DomainError(ErrorCode.DATABASE_ERROR, "could not append message") from error

    async def recent(
        self,
        user_id: str,
        session_id: str,
        limit: int,
        before_message_id: str | None = None,
    ) -> Sequence[dict[str, str]]:
        async with self._sessions() as session:
            predicates = [
                MessageTable.user_id == user_id,
                MessageTable.session_id == session_id,
            ]
            if before_message_id is not None:
                before = await session.scalar(
                    select(MessageTable).where(
                        MessageTable.user_id == user_id,
                        MessageTable.session_id == session_id,
                        MessageTable.message_id == before_message_id,
                    )
                )
                if before is not None:
                    predicates.append(
                        or_(
                            MessageTable.created_at < before.created_at,
                            and_(
                                MessageTable.created_at == before.created_at,
                                MessageTable.message_id < before.message_id,
                            ),
                        )
                    )
            rows = list(
                (
                    await session.scalars(
                        select(MessageTable)
                        .where(*predicates)
                        .order_by(MessageTable.created_at.desc(), MessageTable.message_id.desc())
                        .limit(limit)
                    )
                ).all()
            )
        rows.reverse()
        return [
            {
                "message_id": row.message_id,
                "role": row.role,
                "content": row.content,
                "created_at": _ensure_aware(row.created_at).isoformat(),
            }
            for row in rows
        ]

    async def find(self, user_id: str, message_id: str) -> dict[str, str] | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(MessageTable).where(
                    MessageTable.user_id == user_id,
                    MessageTable.message_id == message_id,
                )
            )
        if row is None:
            return None
        return {
            "message_id": row.message_id,
            "session_id": row.session_id,
            "role": row.role,
            "content": row.content,
            "created_at": _ensure_aware(row.created_at).isoformat(),
        }


class SqlMemoryRepository:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        clock: Clock = _utc_now,
    ) -> None:
        self._sessions = sessions
        self._clock = clock

    async def list_active(self, user_id: str) -> Sequence[MemoryRecord]:
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    select(UserMemoryTable)
                    .where(
                        UserMemoryTable.user_id == user_id,
                        UserMemoryTable.status == MemoryStatus.ACTIVE,
                    )
                    .order_by(UserMemoryTable.memory_key)
                )
            ).all()
        return [_memory_record(row) for row in rows]

    async def upsert_explicit(
        self,
        *,
        user_id: str,
        key: str,
        value: str,
        source_message_id: str,
    ) -> MemoryRecord:
        now = self._clock()
        memory_id = uuid4().hex
        try:
            async with self._sessions() as session, session.begin():
                old = await session.scalar(
                    select(UserMemoryTable)
                    .where(
                        UserMemoryTable.user_id == user_id,
                        UserMemoryTable.memory_key == key,
                        UserMemoryTable.status == MemoryStatus.ACTIVE,
                    )
                    .with_for_update()
                )
                if old is not None:
                    old.status = MemoryStatus.SUPERSEDED
                    old.valid_to = now
                    old.superseded_by = memory_id
                    old.updated_at = now
                    await session.flush()
                row = UserMemoryTable(
                    memory_id=memory_id,
                    user_id=user_id,
                    memory_key=key,
                    memory_value=value,
                    source_message_id=source_message_id,
                    confidence=1.0,
                    importance=1.0,
                    status=MemoryStatus.ACTIVE,
                    valid_from=now,
                    valid_to=None,
                    superseded_by=None,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.add(
                    MemoryEventTable(
                        event_id=uuid4().hex,
                        memory_id=memory_id,
                        user_id=user_id,
                        event_type="created" if old is None else "updated",
                        payload_json=json.dumps(
                            {
                                "key_hash": _key_hash(key),
                                "source_message_id": source_message_id,
                            },
                            separators=(",", ":"),
                        ),
                        created_at=now,
                    )
                )
            return _memory_record(row)
        except SQLAlchemyError as error:
            raise DomainError(ErrorCode.DATABASE_ERROR, "could not store memory") from error

    async def request_delete(self, user_id: str, memory_id: str) -> str:
        now = self._clock()
        token = secrets.token_urlsafe(32)
        async with self._sessions() as session, session.begin():
            memory = await session.scalar(
                select(UserMemoryTable).where(
                    UserMemoryTable.user_id == user_id,
                    UserMemoryTable.memory_id == memory_id,
                    UserMemoryTable.status == MemoryStatus.ACTIVE,
                )
            )
            if memory is None:
                raise DomainError(ErrorCode.MEMORY_NOT_FOUND, "memory not found")
            session.add(
                ApprovalRequestTable(
                    approval_id=uuid4().hex,
                    token_hash=_token_hash(token),
                    user_id=user_id,
                    action="forget_memory",
                    resource_id=memory_id,
                    status="pending",
                    expires_at=now + timedelta(minutes=10),
                    created_at=now,
                    decided_at=None,
                )
            )
        return token

    async def confirm_delete(self, user_id: str, approval_token: str) -> MemoryRecord:
        now = self._clock()
        async with self._sessions() as session, session.begin():
            approval = await session.scalar(
                select(ApprovalRequestTable)
                .where(
                    ApprovalRequestTable.user_id == user_id,
                    ApprovalRequestTable.token_hash == _token_hash(approval_token),
                    ApprovalRequestTable.status == "pending",
                )
                .with_for_update()
            )
            if approval is None:
                raise DomainError(ErrorCode.APPROVAL_NOT_FOUND, "approval not found")
            if _ensure_aware(approval.expires_at) <= now:
                raise DomainError(ErrorCode.APPROVAL_EXPIRED, "approval expired")
            memory = await session.scalar(
                select(UserMemoryTable)
                .where(
                    UserMemoryTable.user_id == user_id,
                    UserMemoryTable.memory_id == approval.resource_id,
                    UserMemoryTable.status == MemoryStatus.ACTIVE,
                )
                .with_for_update()
            )
            if memory is None:
                raise DomainError(ErrorCode.MEMORY_NOT_FOUND, "memory not found")
            deleted = _memory_record(memory, status=MemoryStatus.DELETED)
            deleted = MemoryRecord(
                **{
                    **deleted.__dict__,
                    "valid_to": now,
                }
            )
            session.add(
                MemoryEventTable(
                    event_id=uuid4().hex,
                    memory_id=memory.memory_id,
                    user_id=user_id,
                    event_type="deleted",
                    payload_json=json.dumps(
                        {"key_hash": _key_hash(memory.memory_key)},
                        separators=(",", ":"),
                    ),
                    created_at=now,
                )
            )
            await session.delete(memory)
            approval.status = "approved"
            approval.decided_at = now
        return deleted

    async def deny_delete(self, user_id: str, approval_token: str) -> None:
        now = self._clock()
        async with self._sessions() as session, session.begin():
            approval = await session.scalar(
                select(ApprovalRequestTable)
                .where(
                    ApprovalRequestTable.user_id == user_id,
                    ApprovalRequestTable.token_hash == _token_hash(approval_token),
                    ApprovalRequestTable.status == "pending",
                )
                .with_for_update()
            )
            if approval is None:
                raise DomainError(ErrorCode.APPROVAL_NOT_FOUND, "approval not found")
            if _ensure_aware(approval.expires_at) <= now:
                raise DomainError(ErrorCode.APPROVAL_EXPIRED, "approval expired")
            approval.status = "denied"
            approval.decided_at = now


class SqlSummaryRepository:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        clock: Clock = _utc_now,
    ) -> None:
        self._sessions = sessions
        self._clock = clock

    async def get(self, user_id: str, session_id: str) -> str:
        async with self._sessions() as session:
            row = await session.get(SessionSummaryTable, (session_id, user_id))
        return "" if row is None else row.summary_json

    async def replace(self, user_id: str, session_id: str, summary: str) -> None:
        now = self._clock()
        async with self._sessions() as session, session.begin():
            row = await session.get(SessionSummaryTable, (session_id, user_id))
            if row is None:
                session.add(
                    SessionSummaryTable(
                        session_id=session_id,
                        user_id=user_id,
                        summary_json=summary,
                        source_until_message_id=None,
                        version=1,
                        updated_at=now,
                    )
                )
            else:
                row.summary_json = summary
                row.version += 1
                row.updated_at = now


class SqlRunRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def find_by_input_message(
        self,
        user_id: str,
        input_message_id: str,
    ) -> RunRecord | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(RunTable).where(
                    RunTable.user_id == user_id,
                    RunTable.input_message_id == input_message_id,
                )
            )
        return None if row is None else _run_record(row)

    async def start(self, record: RunRecord) -> None:
        try:
            async with self._sessions() as session, session.begin():
                session.add(
                    RunTable(
                        run_id=record.run_id,
                        input_message_id=record.input_message_id,
                        output_message_id=record.output_message_id,
                        user_id=record.user_id,
                        session_id=record.session_id,
                        execution_mode=record.execution_mode,
                        skill_name=record.skill_name,
                        skill_version=record.skill_version,
                        skill_hash=record.skill_hash,
                        status=record.status,
                        error_code=record.error_code,
                        created_at=record.created_at,
                        completed_at=record.completed_at,
                    )
                )
        except IntegrityError as error:
            raise DomainError(ErrorCode.DATABASE_ERROR, "run already exists") from error

    async def complete(
        self,
        run_id: str,
        output_message_id: str,
        completed_at: datetime,
    ) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get(RunTable, run_id)
            if row is None:
                raise DomainError(ErrorCode.DATABASE_ERROR, "run not found")
            row.output_message_id = output_message_id
            row.status = RunStatus.COMPLETED
            row.completed_at = completed_at

    async def fail(self, run_id: str, error_code: str, completed_at: datetime) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get(RunTable, run_id)
            if row is None:
                raise DomainError(ErrorCode.DATABASE_ERROR, "run not found")
            row.status = RunStatus.FAILED
            row.error_code = error_code
            row.completed_at = completed_at
