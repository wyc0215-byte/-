from datetime import UTC, datetime, timedelta

import pytest

from personal_agent.capabilities.approval import InMemoryCapabilityApproval
from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.executor import CapabilityExecutor
from personal_agent.capabilities.hooks import TrustedHookRegistry, TrustedPreHookDefinition
from personal_agent.capabilities.journal import InMemoryCapabilityJournal, normalized_input_hash
from personal_agent.capabilities.models import (
    CapabilityDefinition,
    CapabilityDescriptor,
    CapabilityInvocation,
    ExecutionEnvironment,
    PolicyDecision,
    PolicyResolution,
    RawCapabilityResult,
    RiskLevel,
    TerminalStatus,
)
from personal_agent.capabilities.policy import CapabilityPolicy
from personal_agent.capabilities.result_governance import ResultGovernor


def invocation(*, capability_id: str = "local.one") -> CapabilityInvocation:
    return CapabilityInvocation(
        "i",
        "r",
        "u",
        capability_id,
        "1.0.0",
        0,
        {"value": "ok"},
        "key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.one",),
        "cancel",
        datetime.now(UTC),
    )


def executor(
    *,
    decision: PolicyDecision = PolicyDecision.ALLOW,
    calls: list[str] | None = None,
    journal: InMemoryCapabilityJournal | None = None,
    hooks: TrustedHookRegistry | None = None,
    approvals: InMemoryCapabilityApproval | None = None,
) -> CapabilityExecutor:
    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        (calls if calls is not None else []).append("called")
        return RawCapabilityResult({"value": "ok"})

    definition = CapabilityDefinition(
        CapabilityDescriptor(
            "local.one",
            "1.0.0",
            {"type": "object", "required": ("value",)},
            {"type": "object", "required": ("value",)},
            RiskLevel.READ_ONLY,
            "scope",
            1.0,
            1024,
            128,
            128,
            256,
        ),
        handler,
    )

    def rule(user: str, cap: str, version: str, interactive: bool) -> PolicyResolution:
        del user, cap, version, interactive
        return PolicyResolution(decision, "scope", decision.value, "test")

    return CapabilityExecutor(
        CapabilityCatalog((definition,)),
        CapabilityPolicy(rule),
        journal or InMemoryCapabilityJournal(),
        ResultGovernor(),
        approvals=approvals,
        hooks=hooks,
    )


@pytest.mark.asyncio
async def test_executor_runs_full_allow_lifecycle() -> None:
    calls: list[str] = []
    result = await executor(calls=calls).execute(invocation())
    assert result.terminal_status is TerminalStatus.COMPLETED
    assert calls == ["called"]


@pytest.mark.asyncio
async def test_executor_persists_consistent_pre_execution_snapshot() -> None:
    calls: list[str] = []
    journal = InMemoryCapabilityJournal()
    item = CapabilityInvocation(
        "i",
        "r",
        "u",
        "local.one",
        "1.0.0",
        0,
        {"value": "raw-input-secret"},
        "plain-idempotency-key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.one",),
        "cancel",
        datetime.now(UTC),
    )

    result = await executor(calls=calls, journal=journal).execute(item)

    stored = journal.snapshot_for(item.invocation_id)
    assert result.terminal_status is TerminalStatus.COMPLETED
    assert calls == ["called"]
    assert stored.terminal_result == result
    assert stored.intent.normalized_input_hash == normalized_input_hash(item)
    assert stored.authorization is not None
    assert stored.authorization.policy_decision is PolicyDecision.ALLOW
    assert stored.authorization.normalized_scope == "scope"
    assert stored.authorization.normalized_input_hash == stored.intent.normalized_input_hash
    assert stored.authorization.approval_id is None
    assert "authorization_snapshot" in {event.event_type for event in stored.audit_events}
    assert "raw-input-secret" not in repr(stored)
    assert item.idempotency_key not in repr(stored)


@pytest.mark.asyncio
async def test_interactive_ask_persists_opaque_approval_id() -> None:
    calls: list[str] = []
    journal = InMemoryCapabilityJournal()
    approvals = InMemoryCapabilityApproval()
    item = invocation()
    grant = approvals.create(
        item,
        normalized_scope="scope",
        normalized_input_hash=normalized_input_hash(item),
        expires_after=timedelta(minutes=1),
    )

    result = await executor(
        decision=PolicyDecision.ASK,
        calls=calls,
        journal=journal,
        approvals=approvals,
    ).execute(item, approval_token=grant.token)

    snapshot = journal.snapshot_for(item.invocation_id)
    assert result.terminal_status is TerminalStatus.COMPLETED
    assert calls == ["called"]
    assert snapshot.authorization is not None
    assert snapshot.authorization.policy_decision is PolicyDecision.ASK
    assert snapshot.authorization.approval_id == grant.approval_id
    assert grant.token not in repr(snapshot)
    assert "token_hash" not in repr(snapshot)
    assert approvals.authorize(
        item,
        normalized_scope="scope",
        normalized_input_hash=normalized_input_hash(item),
        presented_token=grant.token,
    ).reason_code == "approval_consumed"


@pytest.mark.asyncio
async def test_interactive_ask_rejects_tampered_input_without_consuming_grant() -> None:
    calls: list[str] = []
    approvals = InMemoryCapabilityApproval()
    original = invocation()
    grant = approvals.create(
        original,
        normalized_scope="scope",
        normalized_input_hash=normalized_input_hash(original),
        expires_after=timedelta(minutes=1),
    )
    changed = CapabilityInvocation(
        "tampered-invocation",
        original.run_id,
        original.user_id,
        original.capability_id,
        original.capability_version,
        original.invocation_order,
        {"value": "changed"},
        "tampered-idempotency-key",
        original.environment,
        original.interactive,
        original.allowed_capability_ids,
        original.cancel_token_id,
        original.created_at,
    )

    ask_executor = executor(
        decision=PolicyDecision.ASK,
        calls=calls,
        approvals=approvals,
    )
    tampered = await ask_executor.execute(changed, approval_token=grant.token)
    accepted = await ask_executor.execute(original, approval_token=grant.token)

    assert tampered.terminal_status is TerminalStatus.APPROVAL_UNAVAILABLE
    assert tampered.reason_code == "approval_binding_mismatch"
    assert accepted.terminal_status is TerminalStatus.COMPLETED
    assert calls == ["called"]


@pytest.mark.asyncio
async def test_identity_mutation_before_persistence_fails_closed() -> None:
    calls: list[str] = []
    journal = InMemoryCapabilityJournal()

    async def mutate(item: CapabilityInvocation) -> CapabilityInvocation:
        return CapabilityInvocation(
            item.invocation_id,
            item.run_id,
            "changed-user",
            item.capability_id,
            item.capability_version,
            item.invocation_order,
            item.arguments,
            item.idempotency_key,
            item.environment,
            item.interactive,
            item.allowed_capability_ids,
            item.cancel_token_id,
            item.created_at,
        )

    hooks = TrustedHookRegistry(
        pre_hooks=(TrustedPreHookDefinition("test.mutate", "1.0.0", 1.0, mutate),)
    )
    result = await executor(calls=calls, journal=journal, hooks=hooks).execute(invocation())

    assert result.terminal_status is TerminalStatus.SYSTEM_FAULT
    assert calls == []
    assert journal.snapshot_for("i").intent.user_id == "u"


@pytest.mark.asyncio
async def test_unknown_and_runtime_deny_never_call_handler() -> None:
    calls: list[str] = []
    denied = await executor(decision=PolicyDecision.DENY, calls=calls).execute(invocation())
    unknown = await executor(calls=calls).execute(invocation(capability_id="unknown"))
    assert denied.terminal_status is TerminalStatus.DENIED
    assert unknown.terminal_status is TerminalStatus.UNKNOWN_CAPABILITY
    assert calls == []


@pytest.mark.asyncio
async def test_headless_ask_fails_closed() -> None:
    item = invocation()
    item = CapabilityInvocation(
        item.invocation_id,
        item.run_id,
        item.user_id,
        item.capability_id,
        item.capability_version,
        item.invocation_order,
        item.arguments,
        item.idempotency_key,
        ExecutionEnvironment.HEADLESS,
        False,
        item.allowed_capability_ids,
        item.cancel_token_id,
        item.created_at,
    )
    result = await executor(decision=PolicyDecision.ASK).execute(item)
    assert result.terminal_status is TerminalStatus.APPROVAL_UNAVAILABLE
