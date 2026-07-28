from datetime import UTC, datetime

import pytest

from personal_agent.capabilities.catalog import CapabilityCatalog, UnknownCapabilityError
from personal_agent.capabilities.models import (
    CapabilityDefinition,
    CapabilityDescriptor,
    CapabilityInvocation,
    DiscoveryRequest,
    ExecutionEnvironment,
    PolicyDecision,
    PolicyResolution,
    RawCapabilityResult,
    RiskLevel,
)
from personal_agent.capabilities.policy import CapabilityPolicy


async def handler(invocation: CapabilityInvocation) -> RawCapabilityResult:
    del invocation
    return RawCapabilityResult(content={"ok": True})


def definition(*, enabled: bool = True) -> CapabilityDefinition:
    return CapabilityDefinition(
        CapabilityDescriptor(
            capability_id="local.one",
            version="1.0.0",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            risk_level=RiskLevel.READ_ONLY,
            policy_scope="local:one:read",
            timeout_seconds=1.0,
            result_budget_bytes=1024,
            preview_budget_bytes=128,
            external_item_budget_bytes=128,
            external_aggregate_budget_bytes=256,
            enabled=enabled,
        ),
        handler,
    )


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


def test_catalog_requires_exact_enabled_registration() -> None:
    catalog = CapabilityCatalog((definition(),))
    assert catalog.resolve("local.one", "1.0.0").descriptor.capability_id == "local.one"
    with pytest.raises(UnknownCapabilityError):
        catalog.resolve("local.one", "2.0.0")
    with pytest.raises(ValueError, match="duplicate"):
        CapabilityCatalog((definition(), definition()))
    with pytest.raises(UnknownCapabilityError):
        CapabilityCatalog((definition(enabled=False),)).resolve("local.one", "1.0.0")


def test_policy_is_default_deny_and_independent_per_phase() -> None:
    calls: list[bool] = []

    def rule(user: str, capability: str, version: str, interactive: bool) -> PolicyResolution:
        del user, capability, version
        calls.append(interactive)
        return PolicyResolution(PolicyDecision.ALLOW, "scope", "allowed", "test")

    policy = CapabilityPolicy(rule)
    request = DiscoveryRequest("d", "r", "u", ("local.one",), ExecutionEnvironment.INTERACTIVE)
    assert policy.for_discovery(request, "local.one", "1.0.0").decision is PolicyDecision.ALLOW
    assert policy.for_invocation(invocation()).decision is PolicyDecision.ALLOW
    assert calls == [True, True]
    assert CapabilityPolicy().for_invocation(invocation()).decision is PolicyDecision.DENY
