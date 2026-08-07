"""Durable user-scoped storage for experiment proposals, plans, and runs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_bytes, token_urlsafe

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from personal_agent.persistence.experiment_tables import (
    ExperimentApprovalTable,
    ExperimentAuditTable,
    ExperimentCandidateTable,
    ExperimentEvidenceTable,
    ExperimentPlanTable,
    ExperimentProposalTable,
    ExperimentReconciliationTable,
    ExperimentRunTable,
)

from .models import canonical_hash


def _sync_sqlite_url(database_url: str) -> str:
    prefix = "sqlite+aiosqlite:///"
    if not database_url.startswith(prefix):
        raise ValueError("experiment storage requires SQLite")
    return "sqlite:///" + database_url.removeprefix(prefix)


def _payload(value: dict[str, object]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class StoredExperiment:
    run_id: str
    user_id: str
    plan_id: str
    status: str
    result: dict[str, object] | None


class SqlExperimentStore:
    """Small durable port; every read and mutation is scoped by ``user_id``."""

    def __init__(self, database_url: str) -> None:
        self._sessions = sessionmaker(
            create_engine(_sync_sqlite_url(database_url)), expire_on_commit=False
        )

    def dispose(self) -> None:
        self._sessions.kw["bind"].dispose()

    def create_proposal(self, proposal_id: str, user_id: str, value: dict[str, object]) -> str:
        serialized = _payload(value)
        proposal_hash = sha256(serialized.encode()).hexdigest()
        with self._sessions.begin() as session:
            if session.get(ExperimentProposalTable, proposal_id) is not None:
                raise ValueError("proposal already exists")
            session.add(
                ExperimentProposalTable(
                    proposal_id=proposal_id,
                    user_id=user_id,
                    proposal_hash=proposal_hash,
                    payload_json=serialized,
                    created_at=datetime.now(UTC),
                )
            )
        return proposal_hash

    def create_plan(
        self,
        plan_id: str,
        proposal_id: str,
        user_id: str,
        source_revision: str,
        value: dict[str, object],
    ) -> str:
        serialized = _payload(value)
        plan_hash = sha256(serialized.encode()).hexdigest()
        with self._sessions.begin() as session:
            proposal = session.get(ExperimentProposalTable, proposal_id)
            if proposal is None or proposal.user_id != user_id:
                raise LookupError("proposal not found")
            if session.get(ExperimentPlanTable, plan_id) is not None:
                raise ValueError("plan already exists")
            session.add(
                ExperimentPlanTable(
                    plan_id=plan_id,
                    proposal_id=proposal_id,
                    user_id=user_id,
                    source_revision=source_revision,
                    plan_hash=plan_hash,
                    payload_json=serialized,
                    created_at=datetime.now(UTC),
                )
            )
        return plan_hash

    def reserve_run(
        self,
        run_id: str,
        user_id: str,
        plan_id: str,
        idempotency_material: dict[str, object],
    ) -> StoredExperiment:
        key = canonical_hash(idempotency_material)
        with self._sessions.begin() as session:
            plan = session.get(ExperimentPlanTable, plan_id)
            if plan is None or plan.user_id != user_id:
                raise LookupError("plan not found")
            row = session.scalar(
                select(ExperimentRunTable).where(
                    ExperimentRunTable.user_id == user_id,
                    ExperimentRunTable.idempotency_hash == key,
                )
            )
            if row is not None:
                if row.plan_id != plan_id:
                    raise ValueError("idempotency conflict")
                return _stored(row)
            session.add(
                ExperimentRunTable(
                    run_id=run_id,
                    user_id=user_id,
                    plan_id=plan_id,
                    idempotency_hash=key,
                    status="reserved",
                    result_json=None,
                    created_at=datetime.now(UTC),
                    completed_at=None,
                )
            )
        return StoredExperiment(run_id, user_id, plan_id, "reserved", None)

    def complete_run(
        self, run_id: str, user_id: str, status: str, result: dict[str, object]
    ) -> None:
        with self._sessions.begin() as session:
            row = self._run(session, run_id, user_id)
            if row.status != "reserved":
                raise ValueError("run is not active")
            row.status = status
            row.result_json = _payload(result)
            row.completed_at = datetime.now(UTC)

    def cancel_run(self, run_id: str, user_id: str) -> StoredExperiment:
        with self._sessions.begin() as session:
            row = self._run(session, run_id, user_id)
            if row.status != "reserved":
                raise ValueError("run is not cancellable")
            row.status = "cancelled"
            row.result_json = _payload({"reason_code": "cancelled_by_user"})
            row.completed_at = datetime.now(UTC)
            return _stored(row)

    def get_run(self, run_id: str, user_id: str) -> StoredExperiment | None:
        with self._sessions() as session:
            row = session.scalar(
                select(ExperimentRunTable).where(
                    ExperimentRunTable.run_id == run_id, ExperimentRunTable.user_id == user_id
                )
            )
            return None if row is None else _stored(row)

    def append_audit(
        self,
        run_id: str,
        user_id: str,
        event_type: str,
        reason_code: str,
        payload: dict[str, object],
    ) -> None:
        with self._sessions.begin() as session:
            self._run(session, run_id, user_id)
            sequence = session.scalar(
                select(func.max(ExperimentAuditTable.sequence_number)).where(
                    ExperimentAuditTable.run_id == run_id
                )
            )
            session.add(
                ExperimentAuditTable(
                    run_id=run_id,
                    sequence_number=(sequence or 0) + 1,
                    event_type=event_type,
                    reason_code=reason_code,
                    payload_json=_payload(payload),
                )
            )

    def create_evidence(
        self,
        evidence_id: str,
        user_id: str,
        proposal_id: str,
        manifest_hash: str,
        payload: dict[str, object],
    ) -> None:
        with self._sessions.begin() as session:
            proposal = session.get(ExperimentProposalTable, proposal_id)
            if proposal is None or proposal.user_id != user_id:
                raise LookupError("proposal not found")
            session.add(
                ExperimentEvidenceTable(
                    evidence_id=evidence_id,
                    proposal_id=proposal_id,
                    user_id=user_id,
                    manifest_hash=manifest_hash,
                    payload_json=_payload(payload),
                    created_at=datetime.now(UTC),
                )
            )

    def create_candidate(
        self,
        candidate_id: str,
        user_id: str,
        plan_id: str,
        patch_hash: str,
        payload: dict[str, object],
    ) -> None:
        with self._sessions.begin() as session:
            plan = session.get(ExperimentPlanTable, plan_id)
            if plan is None or plan.user_id != user_id:
                raise LookupError("plan not found")
            session.add(
                ExperimentCandidateTable(
                    candidate_id=candidate_id,
                    plan_id=plan_id,
                    user_id=user_id,
                    patch_hash=patch_hash,
                    payload_json=_payload(payload),
                    created_at=datetime.now(UTC),
                )
            )

    def create_approval(
        self,
        approval_id: str,
        user_id: str,
        operation: str,
        binding: dict[str, object],
        expires_after: timedelta,
    ) -> str:
        token = token_urlsafe(32)
        salt = token_bytes(32)
        binding_hash = canonical_hash(binding)
        token_hash = sha256(salt + token.encode()).hexdigest()
        with self._sessions.begin() as session:
            session.add(
                ExperimentApprovalTable(
                    approval_id=approval_id,
                    user_id=user_id,
                    operation=operation,
                    binding_hash=binding_hash,
                    token_hash=token_hash,
                    expires_at=datetime.now(UTC) + expires_after,
                    status="pending",
                    consumed_at=None,
                    payload_json=_payload({"salt": salt.hex(), "binding": binding}),
                )
            )
        return token

    def consume_approval(
        self, user_id: str, token: str, operation: str, binding: dict[str, object]
    ) -> str:
        binding_hash = canonical_hash(binding)
        with self._sessions.begin() as session:
            rows = session.scalars(
                select(ExperimentApprovalTable).where(
                    ExperimentApprovalTable.user_id == user_id,
                    ExperimentApprovalTable.operation == operation,
                )
            ).all()
            for row in rows:
                payload = json.loads(row.payload_json)
                candidate = sha256(bytes.fromhex(str(payload["salt"])) + token.encode()).hexdigest()
                if not compare_digest(row.token_hash, candidate):
                    continue
                if row.status != "pending":
                    raise ValueError("approval consumed")
                if _aware(row.expires_at) <= datetime.now(UTC):
                    row.status = "expired"
                    raise ValueError("approval expired")
                if row.binding_hash != binding_hash:
                    raise ValueError("approval binding mismatch")
                row.status = "consumed"
                row.consumed_at = datetime.now(UTC)
                return row.approval_id
        raise LookupError("approval not found")

    def mark_reconciliation(
        self, run_id: str, user_id: str, reason_code: str, payload: dict[str, object]
    ) -> None:
        with self._sessions.begin() as session:
            self._run(session, run_id, user_id)
            session.add(
                ExperimentReconciliationTable(
                    run_id=run_id,
                    user_id=user_id,
                    reason_code=reason_code,
                    payload_json=_payload(payload),
                    created_at=datetime.now(UTC),
                )
            )

    @staticmethod
    def _run(session: Session, run_id: str, user_id: str) -> ExperimentRunTable:
        row = session.scalar(
            select(ExperimentRunTable).where(
                ExperimentRunTable.run_id == run_id, ExperimentRunTable.user_id == user_id
            )
        )
        if row is None:
            raise LookupError("run not found")
        return row


def _stored(row: ExperimentRunTable) -> StoredExperiment:
    return StoredExperiment(
        row.run_id,
        row.user_id,
        row.plan_id,
        row.status,
        None if row.result_json is None else json.loads(row.result_json),
    )
