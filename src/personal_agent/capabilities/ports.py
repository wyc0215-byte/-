"""Durable storage ports for V2 capability and static-skill governance."""

from __future__ import annotations

from datetime import timedelta
from typing import Protocol

from .journal import Reservation
from .models import (
    ApprovalGrant,
    ApprovalResolution,
    AuditEvent,
    AuthorizationSnapshot,
    CapabilityInvocation,
    CapabilityResult,
    JournalSnapshot,
    ReconciliationRecord,
)
from .skills.journal import SkillAuditEvent, SkillReservation, SkillRunSnapshot
from .skills.models import SkillExecutionRequest, SkillExecutionResult, SkillSnapshot


class CapabilityJournalPort(Protocol):
    def reserve(self, invocation: CapabilityInvocation) -> Reservation: ...

    def persist_intent(
        self, invocation: CapabilityInvocation, *, normalized_input_hash: str
    ) -> None: ...

    def persist_authorization(self, snapshot: AuthorizationSnapshot) -> None: ...

    def persist_terminal(self, invocation_id: str, result: CapabilityResult) -> None: ...

    def replace_terminal_after_audit_failure(
        self, invocation_id: str, result: CapabilityResult
    ) -> None: ...

    def append_audit(self, event: AuditEvent) -> None: ...

    def enqueue_reconciliation(self, record: ReconciliationRecord) -> None: ...

    def snapshot_for(self, invocation_id: str) -> JournalSnapshot: ...


class CapabilityApprovalPort(Protocol):
    def create(
        self,
        invocation: CapabilityInvocation,
        *,
        normalized_scope: str,
        normalized_input_hash: str,
        expires_after: timedelta,
    ) -> ApprovalGrant: ...

    def authorize(
        self,
        invocation: CapabilityInvocation,
        *,
        normalized_scope: str,
        normalized_input_hash: str,
        presented_token: str | None,
    ) -> ApprovalResolution: ...


class StableReferenceStorePort(Protocol):
    def put(self, value: str) -> str: ...


class SkillJournalPort(Protocol):
    def reserve(
        self, request: SkillExecutionRequest, snapshot: SkillSnapshot
    ) -> SkillReservation: ...

    def persist_intent(self, skill_run_id: str) -> None: ...

    def persist_snapshot(self, skill_run_id: str, snapshot: SkillSnapshot) -> None: ...

    def persist_terminal(self, skill_run_id: str, result: SkillExecutionResult) -> None: ...

    def replace_terminal_after_audit_failure(
        self, skill_run_id: str, result: SkillExecutionResult
    ) -> None: ...

    def append_audit(self, event: SkillAuditEvent) -> None: ...

    def enqueue_reconciliation(self, record: ReconciliationRecord) -> None: ...

    def snapshot_for(self, skill_run_id: str) -> SkillRunSnapshot: ...
