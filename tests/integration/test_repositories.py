from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from personal_agent.domain.enums import ExecutionMode, MemoryStatus, RunStatus
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import InboundMessage, OutboundMessage, RunRecord


@pytest.fixture
def database_url(tmp_path: Path) -> str:
    path = (tmp_path / "agent.db").as_posix()
    return f"sqlite+aiosqlite:///{path}"


@pytest.mark.asyncio
async def test_messages_are_isolated_by_user_and_session(database_url: str) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlMessageRepository

    database = Database(database_url)
    await database.create_schema()
    repository = SqlMessageRepository(database.session_factory)
    now = datetime.now(UTC)
    await repository.append(InboundMessage("user-a", "shared", "a", "m-a", now))
    await repository.append(InboundMessage("user-b", "shared", "b", "m-b", now))
    await repository.append(InboundMessage("user-a", "other", "c", "m-c", now))
    await repository.append(OutboundMessage("m-out", "run-a", "user-a", "shared", "reply", now))

    messages = await repository.recent("user-a", "shared", 10)

    assert [(item["role"], item["content"]) for item in messages] == [
        ("user", "a"),
        ("assistant", "reply"),
    ]
    await database.dispose()


@pytest.mark.asyncio
async def test_memory_update_supersedes_old_record_in_one_transaction(
    database_url: str,
) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlMemoryRepository
    from personal_agent.persistence.tables import MemoryEventTable, UserMemoryTable

    database = Database(database_url)
    await database.create_schema()
    repository = SqlMemoryRepository(database.session_factory)
    old = await repository.upsert_explicit(
        user_id="user-a",
        key="name",
        value="old",
        source_message_id="m-1",
    )
    new = await repository.upsert_explicit(
        user_id="user-a",
        key="name",
        value="new",
        source_message_id="m-2",
    )

    active = await repository.list_active("user-a")
    async with database.session_factory() as session:
        stored_old = await session.get(UserMemoryTable, old.memory_id)
        event_count = await session.scalar(
            select(func.count()).select_from(MemoryEventTable).where(
                MemoryEventTable.user_id == "user-a"
            )
        )

    assert [item.memory_id for item in active] == [new.memory_id]
    assert stored_old is not None
    assert stored_old.status == MemoryStatus.SUPERSEDED
    assert stored_old.superseded_by == new.memory_id
    assert stored_old.valid_to is not None
    assert event_count == 2
    await database.dispose()


@pytest.mark.asyncio
async def test_delete_request_does_not_delete_memory(database_url: str) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlMemoryRepository

    database = Database(database_url)
    await database.create_schema()
    repository = SqlMemoryRepository(database.session_factory)
    memory = await repository.upsert_explicit(
        user_id="user-a",
        key="city",
        value="Shanghai",
        source_message_id="m-1",
    )

    token = await repository.request_delete("user-a", memory.memory_id)

    assert token
    assert [item.memory_id for item in await repository.list_active("user-a")] == [
        memory.memory_id
    ]
    await database.dispose()


@pytest.mark.asyncio
async def test_wrong_user_cannot_confirm_delete(database_url: str) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlMemoryRepository

    database = Database(database_url)
    await database.create_schema()
    repository = SqlMemoryRepository(database.session_factory)
    memory = await repository.upsert_explicit(
        user_id="user-a",
        key="city",
        value="Shanghai",
        source_message_id="m-1",
    )
    token = await repository.request_delete("user-a", memory.memory_id)

    with pytest.raises(DomainError) as raised:
        await repository.confirm_delete("user-b", token)

    assert raised.value.code is ErrorCode.APPROVAL_NOT_FOUND
    assert await repository.list_active("user-a")
    await database.dispose()


@pytest.mark.asyncio
async def test_expired_token_cannot_delete(database_url: str) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlMemoryRepository

    database = Database(database_url)
    await database.create_schema()
    issued_at = datetime(2026, 1, 1, tzinfo=UTC)
    issuer = SqlMemoryRepository(database.session_factory, clock=lambda: issued_at)
    memory = await issuer.upsert_explicit(
        user_id="user-a",
        key="city",
        value="Shanghai",
        source_message_id="m-1",
    )
    token = await issuer.request_delete("user-a", memory.memory_id)
    expired = SqlMemoryRepository(
        database.session_factory,
        clock=lambda: issued_at + timedelta(minutes=11),
    )

    with pytest.raises(DomainError) as raised:
        await expired.confirm_delete("user-a", token)

    assert raised.value.code is ErrorCode.APPROVAL_EXPIRED
    assert await expired.list_active("user-a")
    await database.dispose()


@pytest.mark.asyncio
async def test_confirm_delete_is_physical_and_tombstone_has_no_value(
    database_url: str,
) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlMemoryRepository
    from personal_agent.persistence.tables import MemoryEventTable, UserMemoryTable

    database = Database(database_url)
    await database.create_schema()
    repository = SqlMemoryRepository(database.session_factory)
    memory = await repository.upsert_explicit(
        user_id="user-a",
        key="secret-note",
        value="value-that-must-disappear",
        source_message_id="m-1",
    )
    token = await repository.request_delete("user-a", memory.memory_id)

    deleted = await repository.confirm_delete("user-a", token)

    async with database.session_factory() as session:
        stored = await session.get(UserMemoryTable, memory.memory_id)
        events = (
            await session.scalars(
                select(MemoryEventTable).where(
                    MemoryEventTable.user_id == "user-a",
                    MemoryEventTable.memory_id == memory.memory_id,
                )
            )
        ).all()
    payloads = " ".join(event.payload_json for event in events)
    assert deleted.status is MemoryStatus.DELETED
    assert stored is None
    assert "value-that-must-disappear" not in payloads
    assert "secret-note" not in payloads
    await database.dispose()


@pytest.mark.asyncio
async def test_summary_survives_repository_restart(database_url: str) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlSummaryRepository

    database = Database(database_url)
    await database.create_schema()
    repository = SqlSummaryRepository(database.session_factory)
    await repository.replace("user-a", "session-a", '{"goal":"ship V1"}')

    restarted = SqlSummaryRepository(database.session_factory)

    assert await restarted.get("user-a", "session-a") == '{"goal":"ship V1"}'
    assert await restarted.get("user-b", "session-a") == ""
    await database.dispose()


@pytest.mark.asyncio
async def test_input_message_can_start_only_one_run_and_skill_snapshot_is_saved(
    database_url: str,
) -> None:
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import SqlRunRepository

    database = Database(database_url)
    await database.create_schema()
    repository = SqlRunRepository(database.session_factory)
    now = datetime.now(UTC)
    record = RunRecord(
        run_id="run-a",
        input_message_id="message-a",
        output_message_id=None,
        user_id="user-a",
        session_id="session-a",
        execution_mode=ExecutionMode.REACT,
        skill_name="workspace_summary",
        skill_version="1.0.0",
        skill_hash="abc123",
        status=RunStatus.RUNNING,
        error_code=None,
        created_at=now,
        completed_at=None,
    )
    await repository.start(record)

    with pytest.raises(DomainError) as raised:
        await repository.start(
            RunRecord(
                **{
                    **record.__dict__,
                    "run_id": "run-b",
                }
            )
        )

    stored = await repository.find_by_input_message("user-a", "message-a")
    assert raised.value.code is ErrorCode.DATABASE_ERROR
    assert stored is not None
    assert stored.execution_mode is ExecutionMode.REACT
    assert stored.skill_name == "workspace_summary"
    assert stored.skill_version == "1.0.0"
    assert stored.skill_hash == "abc123"
    assert await repository.find_by_input_message("user-b", "message-a") is None
    await database.dispose()
