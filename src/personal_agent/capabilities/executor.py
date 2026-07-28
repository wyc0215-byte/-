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
    DiscoveryRequest,
    ExecutionEnvironment,
    PolicyDecision,
    ReconciliationRecord,
    TerminalStatus,
)
from .policy import CapabilityPolicy
from .result_governance import ResultGovernor


class CapabilityExecutor:
    def __init__(
        self,
        catalog: CapabilityCatalog,
        policy: CapabilityPolicy,
        journal: InMemoryCapabilityJournal,
        governor: ResultGovernor,
        approvals: InMemoryCapabilityApproval | None = None,
        hooks: TrustedHookRegistry | None = None,
    ) -> None:
        self._catalog = catalog
        self._policy = policy
        self._journal = journal
        self._governor = governor
        self._approvals = approvals or InMemoryCapabilityApproval()
        self._hooks = hooks or TrustedHookRegistry()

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
            else:
                self._journal.append_audit(
                    AuditEvent(request.request_id, "discovery_deny", resolution.reason_code)
                )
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
                invocation, TerminalStatus.UNKNOWN_CAPABILITY, "unknown_capability"
            )
        if invocation.capability_id not in invocation.allowed_capability_ids:
            return await self._terminal(
                invocation, TerminalStatus.DENIED, "invocation_allowlist_deny"
            )
        schema_error = _validate_schema(definition.descriptor.input_schema, invocation.arguments)
        if schema_error is not None:
            return await self._terminal(invocation, TerminalStatus.SCHEMA_FAILED, schema_error)
        try:
            if definition.semantic_validator is not None:
                definition.semantic_validator(invocation)
        except ValueError as error:
            return await self._terminal(invocation, TerminalStatus.SEMANTIC_FAILED, str(error))
        try:
            restricted = await self._hooks.run_pre(invocation)
        except (TimeoutError, ValueError):
            return await self._terminal(invocation, TerminalStatus.SYSTEM_FAULT, "pre_hook_failed")
        if restricted is None:
            return await self._terminal(invocation, TerminalStatus.DENIED, "pre_hook_denied")
        resolution = self._policy.for_invocation(restricted)
        await self._audit(restricted, "policy_" + resolution.decision.value, resolution.reason_code)
        if resolution.decision is PolicyDecision.DENY:
            return await self._terminal(restricted, TerminalStatus.DENIED, resolution.reason_code)
        input_hash = normalized_input_hash(restricted)
        approval_id: str | None = None
        if resolution.decision is PolicyDecision.ASK:
            if (
                restricted.environment is ExecutionEnvironment.HEADLESS
                or not restricted.interactive
            ):
                return await self._terminal(
                    restricted, TerminalStatus.APPROVAL_UNAVAILABLE, "approval_unavailable"
                )
            authorized = self._approvals.authorize(
                restricted,
                normalized_scope=resolution.normalized_scope,
                normalized_input_hash=input_hash,
                presented_token=approval_token,
            )
            if not authorized.allowed:
                return await self._terminal(
                    restricted, TerminalStatus.APPROVAL_UNAVAILABLE, authorized.reason_code
                )
            approval_id = authorized.approval_id
        try:
            self._journal.persist_intent(restricted, normalized_input_hash=input_hash)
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
            await self._audit(restricted, "authorization_snapshot", "persisted")
        except Exception:
            return await self._terminal(
                restricted, TerminalStatus.SYSTEM_FAULT, "intent_persistence_failed"
            )
        try:
            await self._audit(restricted, "execute_started", "started")
            raw = await asyncio.wait_for(
                definition.handler(restricted), timeout=definition.descriptor.timeout_seconds
            )
        except TimeoutError:
            return await self._terminal(restricted, TerminalStatus.TIMED_OUT, "execution_timeout")
        except PermissionError:
            return await self._terminal(
                restricted, TerminalStatus.AUTHENTICATION_ERROR, "authentication_error"
            )
        except ConnectionError:
            return await self._terminal(
                restricted, TerminalStatus.CONNECTOR_ERROR, "connector_error"
            )
        except asyncio.CancelledError:
            return await self._terminal(restricted, TerminalStatus.CANCELLED, "cancelled")
        except Exception:
            return await self._terminal(
                restricted, TerminalStatus.EXECUTION_FAILED, "execution_failed"
            )
        governed = self._governor.govern(definition.descriptor, restricted, raw)
        if governed.terminal_status is not TerminalStatus.COMPLETED:
            return await self._terminal(restricted, governed.terminal_status, governed.reason_code)
        try:
            await self._hooks.run_post(governed)
        except (TimeoutError, ValueError):
            return await self._terminal(restricted, TerminalStatus.SYSTEM_FAULT, "post_hook_failed")
        return await self._terminal(restricted, TerminalStatus.COMPLETED, "completed", governed)

    async def _audit(
        self, invocation: CapabilityInvocation, event_type: str, reason_code: str
    ) -> None:
        self._journal.append_audit(AuditEvent(invocation.invocation_id, event_type, reason_code))

    async def _terminal(
        self,
        invocation: CapabilityInvocation,
        status: TerminalStatus,
        reason_code: str,
        result: CapabilityResult | None = None,
    ) -> CapabilityResult:
        terminal = result or _result(status, reason_code, invocation.invocation_order)
        try:
            self._journal.persist_terminal(invocation.invocation_id, terminal)
            await self._audit(invocation, "terminal", terminal.reason_code)
        except Exception:
            self._journal.enqueue_reconciliation(
                ReconciliationRecord(invocation.invocation_id, "terminal_persistence_failed")
            )
            return _result(TerminalStatus.SYSTEM_FAULT, "terminal_persistence_failed")
        return terminal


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
