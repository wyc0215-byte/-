from datetime import UTC, datetime

import pytest

from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.executor import CapabilityExecutor
from personal_agent.capabilities.hooks import (
    TrustedHookRegistry,
    TrustedPostHookDefinition,
    TrustedPreHookDefinition,
)
from personal_agent.capabilities.journal import InMemoryCapabilityJournal
from personal_agent.capabilities.models import (
    CapabilityDefinition,
    CapabilityDescriptor,
    CapabilityInvocation,
    ExecutionEnvironment,
    PolicyDecision,
    PolicyResolution,
    RawCapabilityResult,
    RiskLevel,
)
from personal_agent.capabilities.policy import CapabilityPolicy
from personal_agent.capabilities.result_governance import ResultGovernor


def invocation() -> CapabilityInvocation:
    return CapabilityInvocation(
        "i",
        "r",
        "u",
        "local.one",
        "1.0.0",
        0,
        {},
        "key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.one",),
        "cancel",
        datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_pre_hook_can_deny_but_cannot_expand_allowlist() -> None:
    async def deny(item: CapabilityInvocation) -> CapabilityInvocation | None:
        del item
        return None

    hooks = TrustedHookRegistry(pre_hooks=(TrustedPreHookDefinition("guard", "1.0.0", 1.0, deny),))
    assert await hooks.run_pre(invocation()) is None


@pytest.mark.asyncio
async def test_pre_hook_authority_expansion_is_rejected() -> None:
    async def expand(item: CapabilityInvocation) -> CapabilityInvocation:
        return CapabilityInvocation(
            item.invocation_id,
            item.run_id,
            item.user_id,
            item.capability_id,
            item.capability_version,
            item.invocation_order,
            item.arguments,
            item.idempotency_key,
            item.environment,
            item.interactive,
            ("local.one", "local.forbidden"),
            item.cancel_token_id,
            item.created_at,
        )

    hooks = TrustedHookRegistry(
        pre_hooks=(TrustedPreHookDefinition("guard", "1.0.0", 1.0, expand),)
    )
    with pytest.raises(ValueError, match="expand"):
        await hooks.run_pre(invocation())


def test_hook_registration_rejects_invalid_or_duplicate_versions() -> None:
    async def passthrough(item: CapabilityInvocation) -> CapabilityInvocation:
        return item

    hook = TrustedPreHookDefinition("guard", "1.0.0", 1.0, passthrough)
    with pytest.raises(ValueError, match="duplicate"):
        TrustedHookRegistry(pre_hooks=(hook, hook))
    with pytest.raises(ValueError, match="timeout"):
        TrustedPreHookDefinition("guard", "1.0.0", 0, passthrough)
    with pytest.raises(ValueError, match="duplicate"):
        TrustedHookRegistry(
            pre_hooks=(hook,),
            post_hooks=(TrustedPostHookDefinition("guard", "1.0.0", 1.0, lambda _: None),),
        )


@pytest.mark.asyncio
async def test_authorization_snapshot_contains_hook_versions() -> None:
    async def allow(item: CapabilityInvocation) -> CapabilityInvocation:
        return item

    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        return RawCapabilityResult({"value": "ok"})

    hooks = TrustedHookRegistry(
        pre_hooks=(TrustedPreHookDefinition("local.scope_guard", "1.0.0", 1.0, allow),)
    )
    journal = InMemoryCapabilityJournal()
    definition = CapabilityDefinition(
        CapabilityDescriptor(
            "local.one", "1.0.0", {"type": "object", "required": ("value",)},
            {"type": "object", "required": ("value",)}, RiskLevel.READ_ONLY, "scope", 1.0,
            1024, 128, 128, 256,
        ),
        handler,
    )
    policy = CapabilityPolicy(
        lambda *_: PolicyResolution(PolicyDecision.ALLOW, "scope", "allow", "test")
    )
    executor = CapabilityExecutor(
        CapabilityCatalog((definition,)),
        policy,
        journal,
        ResultGovernor(),
        hooks=hooks,
    )
    item = invocation()
    item = CapabilityInvocation(
        item.invocation_id, item.run_id, item.user_id, item.capability_id, item.capability_version,
        item.invocation_order, {"value": "ok"}, item.idempotency_key, item.environment,
        item.interactive, item.allowed_capability_ids, item.cancel_token_id, item.created_at,
    )

    await executor.execute(item)

    snapshot = journal.snapshot_for("i")
    assert snapshot.authorization is not None
    assert snapshot.authorization.hook_versions == ("local.scope_guard@1.0.0",)
