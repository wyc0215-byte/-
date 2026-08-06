"""Process-local evidence and replay journal for static Skill runs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from ..models import ReconciliationRecord
from .models import SkillExecutionRequest, SkillExecutionResult, SkillSnapshot


@dataclass(frozen=True)
class SkillJournalKey:
    user_id: str
    skill_id: str
    skill_version: str
    skill_run_id: str


@dataclass(frozen=True)
class SkillIntent:
    skill_run_id: str
    run_id: str
    user_id: str
    skill_id: str
    skill_version: str
    input_hash: str
    fingerprint: str
    created_at: datetime


@dataclass(frozen=True)
class SkillAuditEvent:
    skill_run_id: str
    event_type: str
    reason_code: str
    step_id: str | None = None
    invocation_id: str | None = None


@dataclass(frozen=True)
class SkillRunSnapshot:
    intent: SkillIntent
    snapshot: SkillSnapshot
    terminal_result: SkillExecutionResult | None
    audit_events: tuple[SkillAuditEvent, ...]
    reconciliation: tuple[ReconciliationRecord, ...]


@dataclass(frozen=True)
class SkillReservation:
    status: str | None
    result: SkillExecutionResult | None = None


@dataclass
class _Entry:
    intent: SkillIntent
    snapshot: SkillSnapshot
    result: SkillExecutionResult | None = None


class InMemorySkillJournal:
    """In-memory only; it makes no cross-process durability claim."""

    def __init__(self) -> None:
        self._by_key: dict[SkillJournalKey, _Entry] = {}
        self._by_id: dict[str, _Entry] = {}
        self.audit_events: list[SkillAuditEvent] = []
        self.reconciliation: list[ReconciliationRecord] = []

    def reserve(self, request: SkillExecutionRequest, snapshot: SkillSnapshot) -> SkillReservation:
        key = SkillJournalKey(
            request.user_id, request.skill_id, request.skill_version, request.skill_run_id
        )
        input_hash = _hash(request.input)
        fingerprint = _fingerprint(request, snapshot, input_hash)
        existing = self._by_key.get(key)
        if existing is not None:
            if existing.intent.fingerprint != fingerprint:
                return SkillReservation("idempotency_conflict")
            if existing.result is None:
                return SkillReservation("idempotency_in_progress")
            return SkillReservation("idempotent_replay", existing.result)
        if request.skill_run_id in self._by_id:
            return SkillReservation("idempotency_conflict")
        intent = SkillIntent(
            request.skill_run_id,
            request.run_id,
            request.user_id,
            request.skill_id,
            request.skill_version,
            input_hash,
            fingerprint,
            request.created_at,
        )
        entry = _Entry(intent, snapshot)
        self._by_key[key] = entry
        self._by_id[request.skill_run_id] = entry
        return SkillReservation(None)

    def persist_intent(self, skill_run_id: str) -> None:
        self._entry(skill_run_id)

    def persist_snapshot(self, skill_run_id: str, snapshot: SkillSnapshot) -> None:
        entry = self._entry(skill_run_id)
        if entry.snapshot != snapshot:
            raise ValueError("snapshot mismatch")

    def persist_terminal(self, skill_run_id: str, result: SkillExecutionResult) -> None:
        entry = self._entry(skill_run_id)
        if result.skill_run_id != skill_run_id or result.snapshot != entry.snapshot:
            raise ValueError("terminal identity mismatch")
        entry.result = result

    def replace_terminal_after_audit_failure(
        self, skill_run_id: str, result: SkillExecutionResult
    ) -> None:
        self.persist_terminal(skill_run_id, result)

    def append_audit(self, event: SkillAuditEvent) -> None:
        self._entry(event.skill_run_id)
        self.audit_events.append(event)

    def enqueue_reconciliation(self, record: ReconciliationRecord) -> None:
        self.reconciliation.append(record)

    def snapshot_for(self, skill_run_id: str) -> SkillRunSnapshot:
        entry = self._entry(skill_run_id)
        return SkillRunSnapshot(
            entry.intent,
            entry.snapshot,
            entry.result,
            tuple(item for item in self.audit_events if item.skill_run_id == skill_run_id),
            tuple(item for item in self.reconciliation if item.invocation_id == skill_run_id),
        )

    def _entry(self, skill_run_id: str) -> _Entry:
        try:
            return self._by_id[skill_run_id]
        except KeyError as error:
            raise LookupError(f"unknown skill run: {skill_run_id}") from error


def _hash(value: object) -> str:
    return sha256(_canonical(value).encode()).hexdigest()


def _fingerprint(request: SkillExecutionRequest, snapshot: SkillSnapshot, input_hash: str) -> str:
    return _hash(
        {
            "run_id": request.run_id,
            "user_id": request.user_id,
            "skill_id": request.skill_id,
            "skill_version": request.skill_version,
            "environment": request.environment.value,
            "interactive": request.interactive,
            "allowed": sorted(request.allowed_capability_ids),
            "input_hash": input_hash,
            "steps": [
                {
                    "id": step.step_id,
                    "capability_id": step.capability_id,
                    "version": step.capability_version,
                    "arguments_hash": _hash(step.arguments),
                }
                for step in request.planned_steps
            ],
            "snapshot": {
                "manifest_hash": snapshot.manifest_hash,
                "instructions_hash": snapshot.instructions_hash,
                "allowed": [
                    (item.capability_id, item.capability_version)
                    for item in snapshot.allowed_capabilities
                ],
                "max_steps": snapshot.max_steps,
                "timeout": snapshot.timeout_seconds,
                "budget": snapshot.result_budget_bytes,
                "step_ids": snapshot.step_ids,
                "invocations": snapshot.step_invocation_ids,
            },
        }
    )


def _canonical(value: object) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=_reject,
        )
    except (TypeError, ValueError) as error:
        raise ValueError("unsupported journal fingerprint value") from error


def _reject(_: object) -> object:
    raise TypeError("unsupported journal fingerprint value")
