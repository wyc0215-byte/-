"""Synchronous SQLite adapters for durable V2 governance evidence.

V2 journals are intentionally synchronous ports because reservation, intent, audit and
terminal writes are ordered inside the executor before an awaitable capability handler
is called.  The adapter uses a dedicated SQLite engine while V1 keeps its async
SQLAlchemy repositories unchanged.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_bytes, token_urlsafe
from typing import Any, cast

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from personal_agent.capabilities.journal import (
    Reservation,
)
from personal_agent.capabilities.journal import (
    _fingerprint as capability_fingerprint,
)
from personal_agent.capabilities.journal import (
    _intent as capability_intent,
)
from personal_agent.capabilities.models import (
    ApprovalGrant,
    ApprovalResolution,
    AuditEvent,
    AuthorizationSnapshot,
    CapabilityInvocation,
    CapabilityResult,
    InvocationIntent,
    JournalSnapshot,
    PolicyDecision,
    ReconciliationRecord,
    TerminalStatus,
)
from personal_agent.capabilities.skills.journal import (
    SkillAuditEvent,
    SkillIntent,
    SkillReservation,
    SkillRunSnapshot,
)
from personal_agent.capabilities.skills.journal import (
    _fingerprint as skill_fingerprint,
)
from personal_agent.capabilities.skills.journal import (
    _hash as skill_hash,
)
from personal_agent.capabilities.skills.models import (
    SkillCapabilityRef,
    SkillExecutionRequest,
    SkillExecutionResult,
    SkillSnapshot,
    SkillTerminalStatus,
)
from personal_agent.persistence.governance_tables import (
    GovernanceApprovalTable,
    GovernanceCapabilityAuditTable,
    GovernanceCapabilityAuthorizationTable,
    GovernanceCapabilityInvocationTable,
    GovernanceReconciliationTable,
    GovernanceSkillAuditTable,
    GovernanceSkillRunTable,
    GovernanceStableReferenceTable,
)


def _sync_sqlite_url(database_url: str) -> str:
    prefix = "sqlite+aiosqlite:///"
    if not database_url.startswith(prefix):
        raise ValueError("durable V2 governance requires SQLite")
    return "sqlite:///" + database_url.removeprefix(prefix)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _capability_result_payload(result: CapabilityResult) -> dict[str, object]:
    return {
        "terminal_status": result.terminal_status.value,
        "reason_code": result.reason_code,
        "preview": result.preview,
        "stable_reference": result.stable_reference,
        "provenance": result.provenance,
        "invocation_order": result.invocation_order,
        "redaction_markers": result.redaction_markers,
    }


def _capability_result(payload: dict[str, Any]) -> CapabilityResult:
    return CapabilityResult(
        terminal_status=TerminalStatus(payload["terminal_status"]),
        reason_code=str(payload["reason_code"]),
        preview=str(payload.get("preview", "")),
        stable_reference=payload.get("stable_reference"),
        provenance=tuple(payload.get("provenance", ())),
        invocation_order=int(payload.get("invocation_order", 0)),
        redaction_markers=tuple(payload.get("redaction_markers", ())),
    )


def _snapshot_payload(snapshot: SkillSnapshot) -> dict[str, object]:
    return {
        "skill_id": snapshot.skill_id,
        "skill_version": snapshot.skill_version,
        "manifest_hash": snapshot.manifest_hash,
        "instructions_hash": snapshot.instructions_hash,
        "allowed_capabilities": [
            {"capability_id": item.capability_id, "capability_version": item.capability_version}
            for item in snapshot.allowed_capabilities
        ],
        "max_steps": snapshot.max_steps,
        "timeout_seconds": snapshot.timeout_seconds,
        "result_budget_bytes": snapshot.result_budget_bytes,
        "step_ids": snapshot.step_ids,
        "step_invocation_ids": snapshot.step_invocation_ids,
        "created_at": snapshot.created_at.isoformat(),
    }


def _snapshot(payload: dict[str, Any]) -> SkillSnapshot:
    return SkillSnapshot(
        skill_id=str(payload["skill_id"]),
        skill_version=str(payload["skill_version"]),
        manifest_hash=str(payload["manifest_hash"]),
        instructions_hash=str(payload["instructions_hash"]),
        allowed_capabilities=tuple(
            SkillCapabilityRef(str(item["capability_id"]), str(item["capability_version"]))
            for item in payload["allowed_capabilities"]
        ),
        max_steps=int(payload["max_steps"]),
        timeout_seconds=float(payload["timeout_seconds"]),
        result_budget_bytes=int(payload["result_budget_bytes"]),
        step_ids=tuple(payload["step_ids"]),
        step_invocation_ids=tuple(payload["step_invocation_ids"]),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
    )


def _skill_result_payload(result: SkillExecutionResult) -> dict[str, object]:
    return {
        "skill_run_id": result.skill_run_id,
        "terminal_status": result.terminal_status.value,
        "step_results": [_capability_result_payload(item) for item in result.step_results],
        "final_stable_reference": result.final_stable_reference,
        "snapshot": _snapshot_payload(result.snapshot),
    }


def _skill_result(payload: dict[str, Any]) -> SkillExecutionResult:
    return SkillExecutionResult(
        skill_run_id=str(payload["skill_run_id"]),
        terminal_status=SkillTerminalStatus(payload["terminal_status"]),
        step_results=tuple(_capability_result(item) for item in payload["step_results"]),
        final_stable_reference=payload.get("final_stable_reference"),
        snapshot=_snapshot(payload["snapshot"]),
    )


class SqlGovernanceStore:
    """Implements all durable V2 governance storage ports over SQLite."""

    def __init__(self, database_url: str) -> None:
        self._sessions = sessionmaker(
            create_engine(_sync_sqlite_url(database_url)), expire_on_commit=False
        )

    def dispose(self) -> None:
        self._sessions.kw["bind"].dispose()

    def reserve(self, invocation: CapabilityInvocation) -> Reservation:
        fingerprint = capability_fingerprint(invocation)
        intent = capability_intent(invocation, fingerprint)
        with self._sessions.begin() as session:
            row = session.scalar(
                select(GovernanceCapabilityInvocationTable).where(
                    GovernanceCapabilityInvocationTable.user_id == invocation.user_id,
                    GovernanceCapabilityInvocationTable.capability_id == invocation.capability_id,
                    GovernanceCapabilityInvocationTable.capability_version
                    == invocation.capability_version,
                    GovernanceCapabilityInvocationTable.idempotency_key_hash
                    == intent.idempotency_key_hash,
                )
            )
            if row is not None:
                if row.fingerprint != fingerprint:
                    return Reservation("idempotency_conflict")
                if row.terminal_status is None:
                    return Reservation("idempotency_in_progress")
                return Reservation("idempotent_replay", self._row_result(row))
            if (
                session.get(GovernanceCapabilityInvocationTable, invocation.invocation_id)
                is not None
            ):
                return Reservation("idempotency_conflict")
            session.add(
                GovernanceCapabilityInvocationTable(
                    invocation_id=intent.invocation_id,
                    run_id=intent.run_id,
                    user_id=intent.user_id,
                    capability_id=intent.capability_id,
                    capability_version=intent.capability_version,
                    invocation_order=intent.invocation_order,
                    idempotency_key_hash=intent.idempotency_key_hash,
                    normalized_input_hash=intent.normalized_input_hash,
                    fingerprint=fingerprint,
                    created_at=intent.created_at,
                    intent_persisted=False,
                    terminal_status=None,
                    terminal_reason_code=None,
                    terminal_preview=None,
                    stable_reference=None,
                    provenance_json=None,
                    redaction_markers_json=None,
                )
            )
        return Reservation(None)

    def persist_intent(
        self, invocation: CapabilityInvocation, *, normalized_input_hash: str
    ) -> None:
        with self._sessions.begin() as session:
            row = self._capability_row(session, invocation.invocation_id)
            expected_key_hash = sha256(invocation.idempotency_key.encode()).hexdigest()
            if (
                row.run_id != invocation.run_id
                or row.user_id != invocation.user_id
                or row.capability_id != invocation.capability_id
                or row.capability_version != invocation.capability_version
                or row.invocation_order != invocation.invocation_order
                or row.idempotency_key_hash != expected_key_hash
                or _aware(row.created_at) != _aware(invocation.created_at)
            ):
                raise ValueError("intent identity mismatch")
            row.normalized_input_hash = normalized_input_hash
            row.intent_persisted = True

    def persist_authorization(self, snapshot: AuthorizationSnapshot) -> None:
        with self._sessions.begin() as session:
            row = self._capability_row(session, snapshot.invocation_id)
            if (
                not row.intent_persisted
                or row.normalized_input_hash != snapshot.normalized_input_hash
            ):
                raise ValueError("authorization input hash mismatch")
            if (
                session.get(GovernanceCapabilityAuthorizationTable, snapshot.invocation_id)
                is not None
            ):
                raise ValueError("authorization already persisted")
            session.add(
                GovernanceCapabilityAuthorizationTable(
                    invocation_id=snapshot.invocation_id,
                    policy_decision=snapshot.policy_decision.value,
                    normalized_scope=snapshot.normalized_scope,
                    normalized_input_hash=snapshot.normalized_input_hash,
                    approval_id=snapshot.approval_id,
                    hook_versions_json=_canonical(snapshot.hook_versions),
                )
            )

    def persist_terminal(self, invocation_id: str, result: CapabilityResult) -> None:
        self._write_terminal(invocation_id, result)

    def replace_terminal_after_audit_failure(
        self, invocation_id: str, result: CapabilityResult
    ) -> None:
        self._write_terminal(invocation_id, result)

    def append_audit(self, event: AuditEvent) -> None:
        with self._sessions.begin() as session:
            self._capability_row(session, event.invocation_id)
            sequence = self._next_sequence(
                session, GovernanceCapabilityAuditTable, "invocation_id", event.invocation_id
            )
            session.add(
                GovernanceCapabilityAuditTable(
                    invocation_id=event.invocation_id,
                    sequence_number=sequence,
                    event_type=event.event_type,
                    reason_code=event.reason_code,
                )
            )

    def enqueue_reconciliation(self, record: ReconciliationRecord) -> None:
        with self._sessions.begin() as session:
            session.add(
                GovernanceReconciliationTable(
                    correlation_id=record.invocation_id, reason_code=record.reason_code
                )
            )

    def snapshot_for(self, invocation_id: str) -> JournalSnapshot:
        with self._sessions() as session:
            row = self._capability_row(session, invocation_id)
            authorization = session.get(GovernanceCapabilityAuthorizationTable, invocation_id)
            audit_rows = session.scalars(
                select(GovernanceCapabilityAuditTable)
                .where(GovernanceCapabilityAuditTable.invocation_id == invocation_id)
                .order_by(GovernanceCapabilityAuditTable.sequence_number)
            ).all()
            reconciliation_rows = session.scalars(
                select(GovernanceReconciliationTable).where(
                    GovernanceReconciliationTable.correlation_id == invocation_id
                )
            ).all()
            return JournalSnapshot(
                intent=InvocationIntent(
                    row.invocation_id,
                    row.run_id,
                    row.user_id,
                    row.capability_id,
                    row.capability_version,
                    row.invocation_order,
                    row.idempotency_key_hash,
                    row.normalized_input_hash,
                    _aware(row.created_at),
                ),
                authorization=None
                if authorization is None
                else AuthorizationSnapshot(
                    authorization.invocation_id,
                    PolicyDecision(authorization.policy_decision),
                    authorization.normalized_scope,
                    authorization.normalized_input_hash,
                    authorization.approval_id,
                    tuple(json.loads(authorization.hook_versions_json)),
                ),
                terminal_result=None if row.terminal_status is None else self._row_result(row),
                audit_events=tuple(
                    AuditEvent(item.invocation_id, item.event_type, item.reason_code)
                    for item in audit_rows
                ),
                reconciliation=tuple(
                    ReconciliationRecord(item.correlation_id, item.reason_code)
                    for item in reconciliation_rows
                ),
            )

    def create(
        self,
        invocation: CapabilityInvocation,
        *,
        normalized_scope: str,
        normalized_input_hash: str,
        expires_after: timedelta,
    ) -> ApprovalGrant:
        token = token_urlsafe(32)
        approval_id = token_urlsafe(12)
        salt = token_bytes(32)
        with self._sessions.begin() as session:
            session.add(
                GovernanceApprovalTable(
                    approval_id=approval_id,
                    token_salt_hex=salt.hex(),
                    token_hash=_salted_token_hash(salt, token),
                    user_id=invocation.user_id,
                    run_id=invocation.run_id,
                    invocation_id=invocation.invocation_id,
                    capability_id=invocation.capability_id,
                    capability_version=invocation.capability_version,
                    normalized_scope=normalized_scope,
                    normalized_input_hash=normalized_input_hash,
                    expires_at=datetime.now(UTC) + expires_after,
                    status="pending",
                    consumed_at=None,
                )
            )
        return ApprovalGrant(approval_id=approval_id, token=token)

    def authorize(
        self,
        invocation: CapabilityInvocation,
        *,
        normalized_scope: str,
        normalized_input_hash: str,
        presented_token: str | None,
    ) -> ApprovalResolution:
        if presented_token is None:
            return ApprovalResolution(False, None, "approval_token_missing")
        with self._sessions.begin() as session:
            rows = session.scalars(select(GovernanceApprovalTable)).all()
            for row in rows:
                candidate = _salted_token_hash(bytes.fromhex(row.token_salt_hex), presented_token)
                if not compare_digest(row.token_hash, candidate):
                    continue
                if row.status == "approved":
                    return ApprovalResolution(False, row.approval_id, "approval_consumed")
                if row.status == "expired" or _aware(row.expires_at) <= datetime.now(UTC):
                    row.status = "expired"
                    return ApprovalResolution(False, row.approval_id, "approval_expired")
                if not (
                    row.user_id == invocation.user_id
                    and row.run_id == invocation.run_id
                    and row.invocation_id == invocation.invocation_id
                    and row.capability_id == invocation.capability_id
                    and row.capability_version == invocation.capability_version
                    and row.normalized_scope == normalized_scope
                    and row.normalized_input_hash == normalized_input_hash
                ):
                    return ApprovalResolution(False, row.approval_id, "approval_binding_mismatch")
                row.status = "approved"
                row.consumed_at = datetime.now(UTC)
                return ApprovalResolution(True, row.approval_id, "approval_granted")
        return ApprovalResolution(False, None, "approval_token_invalid")

    def put(self, value: str) -> str:
        reference = f"governed:{sha256(value.encode()).hexdigest()}"
        with self._sessions.begin() as session:
            if session.get(GovernanceStableReferenceTable, reference) is None:
                session.add(
                    GovernanceStableReferenceTable(
                        reference=reference,
                        content_hash=sha256(value.encode()).hexdigest(),
                        value=value,
                    )
                )
        return reference

    def reserve_skill(
        self, request: SkillExecutionRequest, snapshot: SkillSnapshot
    ) -> SkillReservation:
        input_hash = skill_hash(request.input)
        fingerprint = skill_fingerprint(request, snapshot, input_hash)
        with self._sessions.begin() as session:
            row = session.get(GovernanceSkillRunTable, request.skill_run_id)
            if row is not None:
                if (
                    row.user_id != request.user_id
                    or row.skill_id != request.skill_id
                    or row.skill_version != request.skill_version
                    or row.fingerprint != fingerprint
                ):
                    return SkillReservation("idempotency_conflict")
                if row.terminal_result_json is None:
                    return SkillReservation("idempotency_in_progress")
                return SkillReservation(
                    "idempotent_replay", _skill_result(json.loads(row.terminal_result_json))
                )
            session.add(
                GovernanceSkillRunTable(
                    skill_run_id=request.skill_run_id,
                    run_id=request.run_id,
                    user_id=request.user_id,
                    skill_id=request.skill_id,
                    skill_version=request.skill_version,
                    input_hash=input_hash,
                    fingerprint=fingerprint,
                    created_at=request.created_at,
                    intent_persisted=False,
                    snapshot_json=_canonical(_snapshot_payload(snapshot)),
                    terminal_status=None,
                    terminal_result_json=None,
                )
            )
        return SkillReservation(None)

    def persist_skill_intent(self, skill_run_id: str) -> None:
        with self._sessions.begin() as session:
            self._skill_row(session, skill_run_id).intent_persisted = True

    def persist_skill_snapshot(self, skill_run_id: str, snapshot: SkillSnapshot) -> None:
        with self._sessions.begin() as session:
            row = self._skill_row(session, skill_run_id)
            if _snapshot(json.loads(row.snapshot_json)) != snapshot:
                raise ValueError("snapshot mismatch")

    def persist_skill_terminal(self, skill_run_id: str, result: SkillExecutionResult) -> None:
        with self._sessions.begin() as session:
            row = self._skill_row(session, skill_run_id)
            if (
                result.skill_run_id != skill_run_id
                or _snapshot(json.loads(row.snapshot_json)) != result.snapshot
            ):
                raise ValueError("terminal identity mismatch")
            row.terminal_status = result.terminal_status.value
            row.terminal_result_json = _canonical(_skill_result_payload(result))

    def append_skill_audit(self, event: SkillAuditEvent) -> None:
        with self._sessions.begin() as session:
            self._skill_row(session, event.skill_run_id)
            sequence = self._next_sequence(
                session, GovernanceSkillAuditTable, "skill_run_id", event.skill_run_id
            )
            session.add(
                GovernanceSkillAuditTable(
                    skill_run_id=event.skill_run_id,
                    sequence_number=sequence,
                    event_type=event.event_type,
                    reason_code=event.reason_code,
                    step_id=event.step_id,
                    invocation_id=event.invocation_id,
                )
            )

    def skill_snapshot_for(self, skill_run_id: str) -> SkillRunSnapshot:
        with self._sessions() as session:
            row = self._skill_row(session, skill_run_id)
            snapshot = _snapshot(json.loads(row.snapshot_json))
            audits = session.scalars(
                select(GovernanceSkillAuditTable)
                .where(GovernanceSkillAuditTable.skill_run_id == skill_run_id)
                .order_by(GovernanceSkillAuditTable.sequence_number)
            ).all()
            reconciliation_rows = session.scalars(
                select(GovernanceReconciliationTable).where(
                    GovernanceReconciliationTable.correlation_id == skill_run_id
                )
            ).all()
            return SkillRunSnapshot(
                intent=SkillIntent(
                    row.skill_run_id,
                    row.run_id,
                    row.user_id,
                    row.skill_id,
                    row.skill_version,
                    row.input_hash,
                    row.fingerprint,
                    _aware(row.created_at),
                ),
                snapshot=snapshot,
                terminal_result=None
                if row.terminal_result_json is None
                else _skill_result(json.loads(row.terminal_result_json)),
                audit_events=tuple(
                    SkillAuditEvent(
                        item.skill_run_id,
                        item.event_type,
                        item.reason_code,
                        item.step_id,
                        item.invocation_id,
                    )
                    for item in audits
                ),
                reconciliation=tuple(
                    ReconciliationRecord(item.correlation_id, item.reason_code)
                    for item in reconciliation_rows
                ),
            )

    # Adapt the static-skill journal port to names that avoid clashing with capability methods.
    def reserve_skill_port(
        self, request: SkillExecutionRequest, snapshot: SkillSnapshot
    ) -> SkillReservation:
        return self.reserve_skill(request, snapshot)

    def _write_terminal(self, invocation_id: str, result: CapabilityResult) -> None:
        with self._sessions.begin() as session:
            row = self._capability_row(session, invocation_id)
            payload = _capability_result_payload(result)
            row.terminal_status = result.terminal_status.value
            row.terminal_reason_code = result.reason_code
            row.terminal_preview = result.preview
            row.stable_reference = result.stable_reference
            row.provenance_json = _canonical(payload["provenance"])
            row.redaction_markers_json = _canonical(payload["redaction_markers"])

    @staticmethod
    def _capability_row(
        session: Session, invocation_id: str
    ) -> GovernanceCapabilityInvocationTable:
        row = session.get(GovernanceCapabilityInvocationTable, invocation_id)
        if row is None:
            raise LookupError(f"unknown invocation: {invocation_id}")
        return row

    @staticmethod
    def _skill_row(session: Session, skill_run_id: str) -> GovernanceSkillRunTable:
        row = session.get(GovernanceSkillRunTable, skill_run_id)
        if row is None:
            raise LookupError(f"unknown skill run: {skill_run_id}")
        return row

    @staticmethod
    def _next_sequence(
        session: Session,
        table: type[object],
        field_name: str,
        value: str,
    ) -> int:
        typed_table = cast(Any, table)
        sequence_column = typed_table.sequence_number
        column = cast(Any, getattr(typed_table, field_name))
        current = session.scalar(select(func.max(sequence_column)).where(column == value))
        return int(cast(int, current or 0)) + 1

    @staticmethod
    def _row_result(row: GovernanceCapabilityInvocationTable) -> CapabilityResult:
        if row.terminal_status is None:
            raise ValueError("missing terminal status")
        return CapabilityResult(
            terminal_status=TerminalStatus(row.terminal_status),
            reason_code=row.terminal_reason_code or "terminal_missing_reason",
            preview=row.terminal_preview or "",
            stable_reference=row.stable_reference,
            provenance=tuple(json.loads(row.provenance_json or "[]")),
            invocation_order=row.invocation_order,
            redaction_markers=tuple(json.loads(row.redaction_markers_json or "[]")),
        )


class SqlSkillJournal:
    """Skill-port facade over the shared SQLite governance store."""

    def __init__(self, store: SqlGovernanceStore) -> None:
        self._store = store

    def reserve(self, request: SkillExecutionRequest, snapshot: SkillSnapshot) -> SkillReservation:
        return self._store.reserve_skill(request, snapshot)

    def persist_intent(self, skill_run_id: str) -> None:
        self._store.persist_skill_intent(skill_run_id)

    def persist_snapshot(self, skill_run_id: str, snapshot: SkillSnapshot) -> None:
        self._store.persist_skill_snapshot(skill_run_id, snapshot)

    def persist_terminal(self, skill_run_id: str, result: SkillExecutionResult) -> None:
        self._store.persist_skill_terminal(skill_run_id, result)

    def replace_terminal_after_audit_failure(
        self, skill_run_id: str, result: SkillExecutionResult
    ) -> None:
        self._store.persist_skill_terminal(skill_run_id, result)

    def append_audit(self, event: SkillAuditEvent) -> None:
        self._store.append_skill_audit(event)

    def enqueue_reconciliation(self, record: ReconciliationRecord) -> None:
        self._store.enqueue_reconciliation(record)

    def snapshot_for(self, skill_run_id: str) -> SkillRunSnapshot:
        return self._store.skill_snapshot_for(skill_run_id)


def _salted_token_hash(salt: bytes, token: str) -> str:
    return sha256(salt + token.encode()).hexdigest()
