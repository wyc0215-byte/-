from datetime import UTC, datetime

import pytest

from personal_agent.capabilities.hooks import (
    TrustedHookRegistry,
    TrustedPreHookDefinition,
)
from personal_agent.capabilities.models import CapabilityInvocation, ExecutionEnvironment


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
