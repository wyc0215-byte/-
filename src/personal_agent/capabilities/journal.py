"""Process-local evidence journal for the standalone Phase A baseline."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256

from .models import (
    AuditEvent,
    AuthorizationSnapshot,
    CapabilityInvocation,
    CapabilityResult,
    InvocationIntent,
    JournalKey,
    JournalSnapshot,
    ReconciliationRecord,
)


@dataclass
class _Entry:
    intent: InvocationIntent
    fingerprint: str
    authorization: AuthorizationSnapshot | None = None
    result: CapabilityResult | None = None


@dataclass(frozen=True)
class Reservation:
    status: str | None
    result: CapabilityResult | None = None


class InMemoryCapabilityJournal:
    """In-memory only; it makes no cross-process durability claim."""

    def __init__(self) -> None:
        self._by_key: dict[JournalKey, _Entry] = {}
        self._by_id: dict[str, _Entry] = {}
        self.audit_events: list[AuditEvent] = []
        self.reconciliation: list[ReconciliationRecord] = []

    def reserve(self, invocation: CapabilityInvocation) -> Reservation:
        key = _journal_key(invocation)
        fingerprint = _fingerprint(invocation)
        existing = self._by_key.get(key)
        if existing is not None:
            if existing.fingerprint != fingerprint:
                return Reservation("idempotency_conflict")
            if existing.result is None:
                return Reservation("idempotency_in_progress")
            return Reservation("idempotent_replay", existing.result)
        if invocation.invocation_id in self._by_id:
            return Reservation("idempotency_conflict")
        intent = _intent(invocation, fingerprint)
        entry = _Entry(intent=intent, fingerprint=fingerprint)
        self._by_key[key] = entry
        self._by_id[invocation.invocation_id] = entry
        return Reservation(None)

    def persist_intent(
        self, invocation: CapabilityInvocation, *, normalized_input_hash: str
    ) -> None:
        entry = self._entry_for_id(invocation.invocation_id)
        if not _matches_intent_identity(entry.intent, invocation):
            raise ValueError("intent identity mismatch")
        entry.intent = InvocationIntent(
            invocation_id=entry.intent.invocation_id,
            run_id=entry.intent.run_id,
            user_id=entry.intent.user_id,
            capability_id=entry.intent.capability_id,
            capability_version=entry.intent.capability_version,
            invocation_order=entry.intent.invocation_order,
            idempotency_key_hash=entry.intent.idempotency_key_hash,
            normalized_input_hash=normalized_input_hash,
            created_at=entry.intent.created_at,
        )

    def persist_authorization(self, snapshot: AuthorizationSnapshot) -> None:
        entry = self._entry_for_id(snapshot.invocation_id)
        if snapshot.normalized_input_hash != entry.intent.normalized_input_hash:
            raise ValueError("authorization input hash mismatch")
        entry.authorization = snapshot

    def persist_terminal(self, invocation_id: str, result: CapabilityResult) -> None:
        self._entry_for_id(invocation_id).result = result

    def replace_terminal_after_audit_failure(
        self, invocation_id: str, result: CapabilityResult
    ) -> None:
        self._entry_for_id(invocation_id).result = result

    def append_audit(self, event: AuditEvent) -> None:
        self.audit_events.append(event)

    def enqueue_reconciliation(self, record: ReconciliationRecord) -> None:
        self.reconciliation.append(record)

    def snapshot_for(self, invocation_id: str) -> JournalSnapshot:
        entry = self._entry_for_id(invocation_id)
        return JournalSnapshot(
            intent=entry.intent,
            authorization=entry.authorization,
            terminal_result=entry.result,
            audit_events=tuple(
                item for item in self.audit_events if item.invocation_id == invocation_id
            ),
            reconciliation=tuple(
                item for item in self.reconciliation if item.invocation_id == invocation_id
            ),
        )

    def _entry_for_id(self, invocation_id: str) -> _Entry:
        try:
            return self._by_id[invocation_id]
        except KeyError as error:
            raise LookupError(f"unknown invocation: {invocation_id}") from error


def _matches_intent_identity(intent: InvocationIntent, invocation: CapabilityInvocation) -> bool:
    return (
        intent.invocation_id == invocation.invocation_id
        and intent.run_id == invocation.run_id
        and intent.user_id == invocation.user_id
        and intent.capability_id == invocation.capability_id
        and intent.capability_version == invocation.capability_version
        and intent.invocation_order == invocation.invocation_order
        and intent.idempotency_key_hash == sha256(invocation.idempotency_key.encode()).hexdigest()
        and intent.created_at == invocation.created_at
    )


def _journal_key(invocation: CapabilityInvocation) -> JournalKey:
    return JournalKey(
        user_id=invocation.user_id,
        capability_id=invocation.capability_id,
        capability_version=invocation.capability_version,
        idempotency_key=invocation.idempotency_key,
    )


def normalized_input_hash(invocation: CapabilityInvocation) -> str:
    return sha256(
        json.dumps(invocation.arguments, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _fingerprint(invocation: CapabilityInvocation) -> str:
    return normalized_input_hash(invocation)


def _intent(invocation: CapabilityInvocation, fingerprint: str) -> InvocationIntent:
    return InvocationIntent(
        invocation_id=invocation.invocation_id,
        run_id=invocation.run_id,
        user_id=invocation.user_id,
        capability_id=invocation.capability_id,
        capability_version=invocation.capability_version,
        invocation_order=invocation.invocation_order,
        idempotency_key_hash=sha256(invocation.idempotency_key.encode()).hexdigest(),
        normalized_input_hash=fingerprint,
        created_at=invocation.created_at,
    )
