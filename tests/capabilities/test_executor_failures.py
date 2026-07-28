import asyncio
from datetime import UTC, datetime

import pytest

from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.executor import CapabilityExecutor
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
    TerminalStatus,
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
        {"value": "ok"},
        "key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.one",),
        "cancel",
        datetime.now(UTC),
    )


def build(handler) -> CapabilityExecutor:
    definition = CapabilityDefinition(
        CapabilityDescriptor(
            "local.one",
            "1.0.0",
            {"type": "object", "required": ("value",)},
            {"type": "object", "required": ("value",)},
            RiskLevel.READ_ONLY,
            "scope",
            0.01,
            1024,
            128,
            128,
            256,
        ),
        handler,
    )
    policy = CapabilityPolicy(
        lambda *_: PolicyResolution(PolicyDecision.ALLOW, "scope", "allow", "test")
    )
    return CapabilityExecutor(
        CapabilityCatalog((definition,)), policy, InMemoryCapabilityJournal(), ResultGovernor()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (PermissionError(), TerminalStatus.AUTHENTICATION_ERROR),
        (ConnectionError(), TerminalStatus.CONNECTOR_ERROR),
        (RuntimeError(), TerminalStatus.EXECUTION_FAILED),
    ],
)
async def test_handler_failures_are_governed(failure: Exception, status: TerminalStatus) -> None:
    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        raise failure

    assert (await build(handler).execute(invocation())).terminal_status is status


@pytest.mark.asyncio
async def test_handler_timeout_is_governed() -> None:
    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        await asyncio.sleep(1)
        return RawCapabilityResult({"value": "ok"})

    assert (await build(handler).execute(invocation())).terminal_status is TerminalStatus.TIMED_OUT
