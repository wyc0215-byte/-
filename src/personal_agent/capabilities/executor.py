"""The only execution path for standalone Phase A Capabilities."""

from __future__ import annotations

import asyncio

from .approval import InMemoryCapabilityApproval
from .catalog import CapabilityCatalog, UnknownCapabilityError
from .hooks import TrustedHookRegistry
from .journal import InMemoryCapabilityJournal, normalized_input_hash
from .models import (
    AuditEvent,
    AuthorizationSnapshot,
    CapabilityInvocation,
    CapabilityResult,
    DiscoveryAuditFailure,
    DiscoveryRequest,
    EmergencyFaultSink,
    ExecutionEnvironment,
    PolicyDecision,
    ReconciliationRecord,
    TerminalStatus,
    UnrecoverableAuditFailure,
)
from .policy import CapabilityPolicy
from .result_governance import ResultGovernor


class _NoOpEmergencyFaultSink:
    def record(self, failure: UnrecoverableAuditFailure) -> None:
        del failure


class CapabilityExecutor:
    def __init__(
        self,
        catalog: CapabilityCatalog,
        policy: CapabilityPolicy,
        journal: InMemoryCapabilityJournal,
        governor: ResultGovernor,
        approvals: InMemoryCapabilityApproval | None = None,
        hooks: TrustedHookRegistry | None = None,
        *,
        emergency_fault_sink: EmergencyFaultSink | None = None,
    ) -> None:
        self._catalog = catalog
        self._policy = policy
        self._journal = journal
        self._governor = governor
        self._approvals = approvals or InMemoryCapabilityApproval()
        self._hooks = hooks or TrustedHookRegistry()
        self._emergency_fault_sink = emergency_fault_sink or _NoOpEmergencyFaultSink()

    async def discover(self, request: DiscoveryRequest) -> tuple[object, ...]:
        visible: list[object] = []
        for descriptor in self._catalog.registered():
            if descriptor.capability_id not in request.allowed_capability_ids:
                continue
            resolution = self._policy.for_discovery(
                request, descriptor.capability_id, descriptor.version
            )
            if resolution.decision is PolicyDecision.ALLOW:
                visible.append(descriptor)
                continue
            event = AuditEvent(request.request_id, "discovery_deny", resolution.reason_code)
            if not self._append_audit_or_fault(request.request_id, event):
                raise DiscoveryAuditFailure(request.request_id, event.event_type)
        return tuple(visible)

    async def execute(
        self,
        invocation: CapabilityInvocation,
        *,
        approval_token: str | None = None,
    ) -> CapabilityResult:
        reservation = self._journal.reserve(invocation)
        if reservation.status == "idempotent_replay":
            return reservation.result or _result(
                TerminalStatus.SYSTEM_FAULT, "missing_replay_result"
            )
        if reservation.status == "idempotency_in_progress":
            return _result(TerminalStatus.IDEMPOTENCY_IN_PROGRESS, reservation.status)
        if reservation.status == "idempotency_conflict":
            return _result(TerminalStatus.IDEMPOTENCY_CONFLICT, reservation.status)
        try:
            definition = self._catalog.resolve(
                invocation.capability_id, invocation.capability_version
            )
        except UnknownCapabilityError:
            return await self._terminal(
                invocation, _result(TerminalStatus.UNKNOWN_CAPABILITY, "unknown_capability")
            )
        if invocation.capability_id not in invocation.allowed_capability_ids:
            return await self._terminal(
                invocation, _result(TerminalStatus.DENIED, "invocation_allowlist_deny")
            )
        schema_error = _validate_schema(definition.descriptor.input_schema, invocation.arguments)
        if schema_error is not None:
            return await self._terminal(
                invocation, _result(TerminalStatus.SCHEMA_FAILED, schema_error)
            )
        try:
            if definition.semantic_validator is not None:
                definition.semantic_validator(invocation)
        except ValueError as error:
            return await self._terminal(
                invocation, _result(TerminalStatus.SEMANTIC_FAILED, str(error))
            )
        try:
            restricted = await self._hooks.run_pre(invocation)
        except (TimeoutError, ValueError):
            return await self._terminal(
                invocation, _result(TerminalStatus.SYSTEM_FAULT, "pre_hook_failed")
            )
        if restricted is None:
            return await self._terminal(
                invocation, _result(TerminalStatus.DENIED, "pre_hook_denied")
            )
        resolution = self._policy.for_invocation(restricted)
        policy_event = AuditEvent(
            restricted.invocation_id,
            "policy_" + resolution.decision.value,
            resolution.reason_code,
        )
        if not self._append_audit_or_fault(restricted.invocation_id, policy_event):
            return await self._terminal_fault(restricted)
        if resolution.decision is PolicyDecision.DENY:
            return await self._terminal(
                restricted, _result(TerminalStatus.DENIED, resolution.reason_code)
            )
        input_hash = normalized_input_hash(restricted)
        approval_id: str | None = None
        if resolution.decision is PolicyDecision.ASK:
            if (
                restricted.environment is ExecutionEnvironment.HEADLESS
                or not restricted.interactive
            ):
                return await self._terminal(
                    restricted,
                    _result(TerminalStatus.APPROVAL_UNAVAILABLE, "approval_unavailable"),
                )
            authorized = self._approvals.authorize(
                restricted,
                normalized_scope=resolution.normalized_scope,
                normalized_input_hash=input_hash,
                presented_token=approval_token,
            )
            if not authorized.allowed:
                return await self._terminal(
                    restricted,
                    _result(TerminalStatus.APPROVAL_UNAVAILABLE, authorized.reason_code),
                )
            approval_id = authorized.approval_id
        try:
            self._journal.persist_intent(restricted, normalized_input_hash=input_hash)
        except Exception:
            return await self._terminal(
                restricted, _result(TerminalStatus.SYSTEM_FAULT, "intent_persistence_failed")
            )
        if not self._append_audit_or_fault(
            restricted.invocation_id,
            AuditEvent(restricted.invocation_id, "intent_persisted", "persisted"),
        ):
            return await self._terminal_fault(restricted)
        try:
            self._journal.persist_authorization(
                AuthorizationSnapshot(
                    restricted.invocation_id,
                    resolution.decision,
                    resolution.normalized_scope,
                    input_hash,
                    approval_id,
                    self._hooks.versions,
                )
            )
        except Exception:
            return await self._terminal(
                restricted,
                _result(TerminalStatus.SYSTEM_FAULT, "authorization_persistence_failed"),
            )
        if not self._append_audit_or_fault(
            restricted.invocation_id,
            AuditEvent(restricted.invocation_id, "authorization_snapshot", "persisted"),
        ):
            return await self._terminal_fault(restricted)
        execute_started_event = AuditEvent(
            restricted.invocation_id, "execute_started", "started"
        )
        if not self._append_audit_or_fault(restricted.invocation_id, execute_started_event):
            return await self._terminal_fault(restricted)
        try:
            raw = await asyncio.wait_for(
                definition.handler(restricted), timeout=definition.descriptor.timeout_seconds
            )
        except TimeoutError:
            return await self._terminal(
                restricted, _result(TerminalStatus.TIMED_OUT, "execution_timeout")
            )
        except PermissionError:
            return await self._terminal(
                restricted,
                _result(TerminalStatus.AUTHENTICATION_ERROR, "authentication_error"),
            )
        except ConnectionError:
            return await self._terminal(
                restricted, _result(TerminalStatus.CONNECTOR_ERROR, "connector_error")
            )
        except asyncio.CancelledError:
            return await self._terminal(
                restricted, _result(TerminalStatus.CANCELLED, "cancelled")
            )
        except Exception:
            return await self._terminal(
                restricted, _result(TerminalStatus.EXECUTION_FAILED, "execution_failed")
            )
        if not self._append_audit_or_fault(
            restricted.invocation_id,
            AuditEvent(restricted.invocation_id, "execute_completed", "completed"),
        ):
            return await self._terminal_fault(restricted)
        governed = self._governor.govern(definition.descriptor, restricted, raw)
        if governed.terminal_status is not TerminalStatus.COMPLETED:
            return await self._terminal(restricted, governed)
        if not self._append_audit_or_fault(
            restricted.invocation_id,
            AuditEvent(restricted.invocation_id, "result_governed", "completed"),
        ):
            return await self._terminal_fault(restricted)
        try:
            await self._hooks.run_post(governed)
        except (TimeoutError, ValueError):
            return await self._terminal(
                restricted, _result(TerminalStatus.SYSTEM_FAULT, "post_hook_failed")
            )
        return await self._terminal(restricted, governed)

    async def _terminal_fault(self, invocation: CapabilityInvocation) -> CapabilityResult:
        return await self._terminal(
            invocation,
            _result(TerminalStatus.SYSTEM_FAULT, "audit_failed", invocation.invocation_order),
        )

    async def _terminal(
        self, invocation: CapabilityInvocation, terminal: CapabilityResult
    ) -> CapabilityResult:
        try:
            self._journal.persist_terminal(invocation.invocation_id, terminal)
        except Exception:
            self._report_audit_fault(invocation.invocation_id, "terminal_persisted")
            return _result(
                TerminalStatus.SYSTEM_FAULT,
                "terminal_persistence_failed",
                invocation.invocation_order,
            )
        event = AuditEvent(invocation.invocation_id, "terminal_persisted", terminal.reason_code)
        if not self._append_audit_or_fault(invocation.invocation_id, event):
            return self._replace_terminal_with_audit_fault(invocation)
        legacy_event = AuditEvent(invocation.invocation_id, "terminal", terminal.reason_code)
        if not self._append_audit_or_fault(invocation.invocation_id, legacy_event):
            return self._replace_terminal_with_audit_fault(invocation)
        return terminal

    def _replace_terminal_with_audit_fault(
        self, invocation: CapabilityInvocation
    ) -> CapabilityResult:
        fault = _result(TerminalStatus.SYSTEM_FAULT, "audit_failed", invocation.invocation_order)
        try:
            self._journal.replace_terminal_after_audit_failure(invocation.invocation_id, fault)
        except Exception as error:
            self._report_audit_fault(invocation.invocation_id, "terminal_persisted")
            raise UnrecoverableAuditFailure(
                invocation.invocation_id, "terminal_persisted"
            ) from error
        return fault

    def _append_audit_or_fault(self, correlation_id: str, event: AuditEvent) -> bool:
        try:
            self._journal.append_audit(event)
            return True
        except Exception:
            self._report_audit_fault(correlation_id, event.event_type)
            return False

    def _report_audit_fault(self, correlation_id: str, event_type: str) -> None:
        failure = UnrecoverableAuditFailure(correlation_id, event_type)
        try:
            self._journal.enqueue_reconciliation(
                ReconciliationRecord(correlation_id, "audit_failed")
            )
        except Exception:
            pass
        try:
            self._emergency_fault_sink.record(failure)
        except Exception as error:
            raise UnrecoverableAuditFailure(correlation_id, event_type) from error



def _validate_schema(schema: object, arguments: object) -> str | None:
    if (
        not isinstance(schema, dict)
        or schema.get("type") != "object"
        or not isinstance(arguments, dict)
    ):
        return "input_schema_invalid"
    required = schema.get("required", ())
    if not isinstance(required, tuple):
        return "input_schema_invalid"
    if any(not isinstance(key, str) or key not in arguments for key in required):
        return "input_schema_required_field_missing"
    return None


def _result(status: TerminalStatus, reason_code: str, order: int = 0) -> CapabilityResult:
    return CapabilityResult(status, reason_code, invocation_order=order)
