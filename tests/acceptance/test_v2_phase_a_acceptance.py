import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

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
)
from personal_agent.capabilities.policy import CapabilityPolicy
from personal_agent.capabilities.result_governance import ResultGovernor

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "v2_phase_a_cases.json"
CASES: list[dict[str, object]] = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class BaselineObservation:
    terminal_status: str
    handler_calls: int
    audit_events: tuple[str, ...]
    preview: str


async def run_baseline_case(case: dict[str, object]) -> BaselineObservation:
    scenario = str(case["scenario"])
    calls = 0

    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        nonlocal calls
        del item
        calls += 1
        if scenario == "authentication_error":
            raise PermissionError
        if scenario == "connector_error":
            raise ConnectionError
        if scenario == "execution_failed":
            raise RuntimeError
        if scenario == "timed_out":
            await asyncio.sleep(0.05)
        if scenario == "governance_failed":
            return RawCapabilityResult({"wrong": "schema"})
        if scenario == "secret_redaction":
            return RawCapabilityResult({"value": "api_key=secret-value"})
        return RawCapabilityResult({"value": "ok"})

    descriptor = CapabilityDescriptor(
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
    )
    catalog = CapabilityCatalog((CapabilityDefinition(descriptor, handler),))
    decision = (
        PolicyDecision.DENY
        if scenario == "runtime_deny"
        else (PolicyDecision.ASK if scenario == "headless_ask" else PolicyDecision.ALLOW)
    )
    policy = CapabilityPolicy(
        lambda *_: PolicyResolution(decision, "scope", decision.value, "fixture")
    )
    journal = InMemoryCapabilityJournal()
    executor = CapabilityExecutor(catalog, policy, journal, ResultGovernor())
    capability_id = "unknown" if scenario == "unknown_capability" else "local.one"
    arguments = {} if scenario == "schema_failure" else {"value": "ok"}
    environment = (
        ExecutionEnvironment.HEADLESS
        if scenario == "headless_ask"
        else ExecutionEnvironment.INTERACTIVE
    )
    invocation = CapabilityInvocation(
        str(case["case_id"]),
        "run",
        "user",
        capability_id,
        "1.0.0",
        0,
        arguments,
        str(case["case_id"]),
        environment,
        environment is ExecutionEnvironment.INTERACTIVE,
        ("local.one",),
        "cancel",
        datetime.now(UTC),
    )
    result = await executor.execute(invocation)
    snapshot = journal.snapshot_for(invocation.invocation_id)
    return BaselineObservation(
        result.terminal_status.value,
        calls,
        tuple(event.event_type for event in snapshot.audit_events),
        result.preview,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=[str(case["case_id"]) for case in CASES])
async def test_v2_phase_a_baseline_cases(case: dict[str, object]) -> None:
    observed = await run_baseline_case(case)
    assert observed.terminal_status == case["expected_terminal_status"]
    assert observed.handler_calls == case["expected_handler_calls"]
    if case["scenario"] == "secret_redaction":
        assert "secret-value" not in observed.preview
