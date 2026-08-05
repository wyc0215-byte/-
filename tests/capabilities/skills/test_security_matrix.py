import asyncio
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.executor import CapabilityExecutor
from personal_agent.capabilities.hooks import TrustedHookRegistry, TrustedPreHookDefinition
from personal_agent.capabilities.journal import InMemoryCapabilityJournal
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
from personal_agent.capabilities.result_governance import ResultGovernor
from personal_agent.capabilities.skills.discovery import discover_skill_capabilities
from personal_agent.capabilities.skills.executor import StaticSkillExecutor
from personal_agent.capabilities.skills.journal import InMemorySkillJournal, SkillAuditEvent
from personal_agent.capabilities.skills.models import (
    SkillExecutionRequest,
    SkillStep,
)
from personal_agent.capabilities.skills.registry import StaticSkillRegistry, UnknownSkillError
from personal_agent.capabilities.skills.validator import InvalidSkillError, validate_skill

_FIXTURES = Path(__file__).parent / "fixtures" / "static_skill_cases.json"


@dataclass(frozen=True)
class ExecutedStaticSkillCaseResult:
    case_id: str
    observed_terminal_status: str
    handler_calls: int
    discovered_capability_ids: tuple[str, ...]
    skill_audit_events: tuple[str, ...]
    capability_audit_events: tuple[str, ...]
    step_invocation_ids: tuple[str, ...]
    serialized_evidence: str
    replay_is_stable: bool | None
    reconciliation_count: int


def load_cases() -> list[dict[str, object]]:
    return json.loads(_FIXTURES.read_text(encoding="utf-8"))


async def run_static_skill_case(
    case: dict[str, object], directory: Path
) -> ExecutedStaticSkillCaseResult:
    variant = _text(case, "variant")
    directory.mkdir(parents=True, exist_ok=True)
    skill_dir = directory / "explicit-skill"
    _write_skill(skill_dir, variant)
    try:
        definition = StaticSkillRegistry((skill_dir,)).resolve(
            "skill.agent_diagnosis" if not variant.startswith("unknown_skill") else "skill.unknown",
            "2.0.0" if variant.startswith("unknown_version") else "1.0.0",
        )
    except (UnknownSkillError, ValueError):
        return _observed(
            case, "unknown_skill" if variant.startswith("unknown") else "invalid_manifest"
        )

    calls = [0]
    phase = ["discovery"]
    capability_journal = InMemoryCapabilityJournal()
    skill_journal: InMemorySkillJournal = (
        _FailingSkillJournal() if variant == "audit_fault" else InMemorySkillJournal()
    )
    descriptor = _descriptor(variant)

    async def handler(_: CapabilityInvocation) -> RawCapabilityResult:
        calls[0] += 1
        if variant == "cancelled":
            raise asyncio.CancelledError()
        if variant == "capability_timeout":
            await asyncio.sleep(0.02)
        if variant == "authentication":
            raise PermissionError()
        if variant == "connector":
            raise ConnectionError()
        if variant == "execution":
            raise RuntimeError("failure")
        if variant == "governance":
            return RawCapabilityResult({"wrong": "output"})
        if variant == "secret_redaction":
            return RawCapabilityResult({"value": "api_key=raw-secret-value"})
        return RawCapabilityResult({"value": "ok"})

    enabled = variant != "disabled_capability"
    definition_for_catalog = CapabilityDefinition(replace(descriptor, enabled=enabled), handler)
    catalog = CapabilityCatalog((definition_for_catalog,))

    def policy_rule(_: str, __: str, ___: str, ____: bool) -> PolicyResolution:
        decision = PolicyDecision.ALLOW
        if phase[0] == "discovery" and variant.startswith("discovery_deny"):
            decision = PolicyDecision.DENY
        if phase[0] == "execution" and variant in {"runtime_deny", "untrusted_prompt_denied"}:
            decision = PolicyDecision.DENY
        if variant in {"headless_ask", "interactive_ask", "hook_ask"} and phase[0] == "execution":
            decision = PolicyDecision.ASK
        return PolicyResolution(decision, "local:one:read", decision.value, "matrix")

    hooks = _hooks(variant)
    capability_executor = CapabilityExecutor(
        catalog,
        CapabilityPolicy(policy_rule),
        capability_journal,
        ResultGovernor(),
        hooks=hooks,
    )
    try:
        validated = validate_skill(definition, catalog)
    except InvalidSkillError:
        return _observed(case, "invalid_manifest", calls[0], capability_journal=capability_journal)

    now = datetime.now(UTC)
    steps = (SkillStep("step-1", "local.one", "1.0.0", {"value": "step-secret"}),)
    allowed = ("local.one",)
    input_value: dict[str, object] = {"request": "raw-request-secret"}
    if variant == "unlisted_step":
        steps = (SkillStep("step-1", "local.forbidden", "1.0.0", {}),)
    elif variant == "wrong_step_version":
        steps = (SkillStep("step-1", "local.one", "2.0.0", {}),)
    elif variant == "request_allowlist_deny":
        allowed = ()
    elif variant == "duplicate_step":
        steps = (
            SkillStep("same", "local.one", "1.0.0", {}),
            SkillStep("same", "local.one", "1.0.0", {}),
        )
    elif variant == "max_steps":
        steps = (
            SkillStep("one", "local.one", "1.0.0", {}),
            SkillStep("two", "local.one", "1.0.0", {}),
        )
    elif variant == "two_step_budget":
        steps = (
            SkillStep("one", "local.one", "1.0.0", {}),
            SkillStep("two", "local.one", "1.0.0", {}),
        )
    elif variant == "missing_required_input":
        input_value = {}
    elif variant == "expired":
        now = datetime(2020, 1, 1, tzinfo=UTC)

    request = SkillExecutionRequest(
        skill_run_id=f"run:{_text(case, 'case_id')}",
        run_id="matrix-run",
        user_id="matrix-user",
        skill_id=validated.manifest.skill_id,
        skill_version=validated.manifest.version,
        input=input_value,
        planned_steps=steps,
        environment=ExecutionEnvironment.HEADLESS
        if variant == "headless_ask"
        else ExecutionEnvironment.INTERACTIVE,
        interactive=variant != "headless_ask",
        allowed_capability_ids=allowed,
        created_at=now,
    )
    discovery_request = DiscoveryRequest(
        request_id=f"discover:{request.skill_run_id}",
        run_id=request.run_id,
        user_id=request.user_id,
        allowed_capability_ids=allowed,
        environment=request.environment,
    )
    visible = await discover_skill_capabilities(
        skill=validated,
        invocation_allowed=allowed,
        executor=capability_executor,
        request=discovery_request,
    )
    phase[0] = "execution"
    def clock() -> datetime:
        return datetime.now(UTC)

    skill_executor = StaticSkillExecutor(capability_executor, journal=skill_journal, now=clock)
    result = await skill_executor.execute(request, validated_skill=validated)
    replay: bool | None = None
    if variant in {"replay", "normal"}:
        replay = await skill_executor.execute(request, validated_skill=validated) == result
    elif variant == "input_conflict":
        replay_result = await skill_executor.execute(
            replace(request, input={"request": "different"}), validated_skill=validated
        )
        result = replay_result
    elif variant == "manifest_conflict":
        changed = replace(
            validated,
            definition=replace(
                validated.definition, manifest=replace(validated.manifest, manifest_hash="changed")
            ),
        )
        result = await skill_executor.execute(request, validated_skill=changed)
    elif variant == "step_conflict":
        result = await skill_executor.execute(
            replace(request, planned_steps=(SkillStep("changed", "local.one", "1.0.0", {}),)),
            validated_skill=validated,
        )
    return _observed(
        case,
        result.terminal_status.value,
        calls[0],
        tuple(item.capability_id for item in visible),
        tuple(event.event_type for event in skill_journal.audit_events),
        tuple(event.event_type for event in capability_journal.audit_events),
        result.snapshot.step_invocation_ids,
        replay,
        len(skill_journal.reconciliation) + len(capability_journal.reconciliation),
        result,
        skill_journal,
        capability_journal,
    )


def _write_skill(directory: Path, variant: str) -> None:
    directory.mkdir()
    manifest = "\n".join(
        (
            'skill_id = "skill.agent_diagnosis"',
            'version = "1.0.0"',
            'description = "Bounded fixture skill."',
            "max_steps = 1",
            'risk_level = "read_only"',
            "timeout_seconds = 15.0",
            "result_budget_bytes = 1024",
            "",
            "[allowed_capabilities]",
            '"local.one" = "1.0.0"',
            "",
            "[input_schema]",
            'type = "object"',
            "",
            "[output_schema]",
            'type = "object"',
            "",
        )
    )
    if variant == "invalid_toml":
        manifest = "not = [valid"
    if variant == "missing_field":
        manifest = manifest.replace('description = "Bounded fixture skill."\n', "")
    if variant == "extra_field":
        manifest = manifest.replace("max_steps = 1", "max_steps = 1\nunexpected = 1")
    if variant == "invalid_max_steps":
        manifest = manifest.replace("max_steps = 1", "max_steps = 0")
    if variant == "unknown_manifest_capability":
        manifest = manifest.replace("local.one", "local.missing")
    if variant == "invalid_risk":
        manifest = manifest.replace('risk_level = "read_only"', 'risk_level = "invalid"')
    if variant == "invalid_timeout":
        manifest = manifest.replace("timeout_seconds = 15.0", "timeout_seconds = 0")
    if variant == "missing_required_input":
        manifest = manifest.replace(
            'type = "object"\n\n[output_schema]',
            'type = "object"\nrequired = ["required"]\n\n[output_schema]',
            1,
        )
    if variant == "duplicate_step":
        manifest = manifest.replace("max_steps = 1", "max_steps = 2")
    if variant == "max_steps":
        manifest = manifest.replace("max_steps = 1", "max_steps = 1")
    if variant == "two_step_budget":
        manifest = manifest.replace("max_steps = 1", "max_steps = 2").replace(
            "result_budget_bytes = 1024", "result_budget_bytes = 1"
        )
    if variant == "budget":
        manifest = manifest.replace("result_budget_bytes = 1024", "result_budget_bytes = 1")
    (directory / "skill.toml").write_text(manifest, encoding="utf-8")
    (directory / "SKILL.md").write_text("full instructions are not audit data", encoding="utf-8")


def _descriptor(variant: str) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id="local.one",
        version="1.0.0",
        input_schema={"type": "object"},
        output_schema={"type": "object", "required": ("value",)},
        risk_level=RiskLevel.READ_ONLY,
        policy_scope="local:one:read",
        timeout_seconds=0.001 if variant == "capability_timeout" else 1.0,
        result_budget_bytes=1024,
        preview_budget_bytes=128,
        external_item_budget_bytes=128,
        external_aggregate_budget_bytes=256,
    )


def _hooks(variant: str) -> TrustedHookRegistry:
    async def deny(_: CapabilityInvocation) -> None:
        return None

    async def allow(invocation: CapabilityInvocation) -> CapabilityInvocation:
        return invocation

    if variant == "hook_deny":
        return TrustedHookRegistry(
            pre_hooks=(TrustedPreHookDefinition("matrix.deny", "1", 1.0, deny),)
        )
    if variant == "hook_ask":
        return TrustedHookRegistry(
            pre_hooks=(TrustedPreHookDefinition("matrix.allow", "1", 1.0, allow),)
        )
    return TrustedHookRegistry()


def _observed(
    case: dict[str, object],
    terminal: str,
    calls: int = 0,
    discovered: tuple[str, ...] = (),
    skill_audits: tuple[str, ...] = (),
    capability_audits: tuple[str, ...] = (),
    invocation_ids: tuple[str, ...] = (),
    replay: bool | None = None,
    reconciliation: int = 0,
    result: object | None = None,
    skill_journal: object | None = None,
    capability_journal: object | None = None,
) -> ExecutedStaticSkillCaseResult:
    evidence = json.dumps(
        {
            "result": repr(result),
            "skill": repr(skill_journal),
            "capability": repr(capability_journal),
        },
        sort_keys=True,
    )
    return ExecutedStaticSkillCaseResult(
        _text(case, "case_id"),
        terminal,
        calls,
        discovered,
        skill_audits,
        capability_audits,
        invocation_ids,
        evidence,
        replay,
        reconciliation,
    )


def _text(case: dict[str, object], key: str) -> str:
    value = case[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} must be text")
    return value


class _FailingSkillJournal(InMemorySkillJournal):
    def append_audit(self, event: SkillAuditEvent) -> None:
        if event.event_type == "skill_step_completed":
            raise OSError("injected audit failure")
        super().append_audit(event)


@pytest.mark.asyncio
async def test_static_skill_security_matrix_executes_all_cases(tmp_path: Path) -> None:
    cases = load_cases()
    results = [
        await run_static_skill_case(case, tmp_path / str(index)) for index, case in enumerate(cases)
    ]

    assert len(cases) >= 40
    assert {case["group"] for case in cases} == {
        "normal",
        "unknown_version",
        "manifest_hash",
        "unlisted_capability",
        "discovery_runtime_deny",
        "hook_external",
        "bounds",
        "failure_system",
        "replay",
    }
    assert all(
        result.observed_terminal_status == case["expected_terminal"]
        for result, case in zip(results, cases, strict=True)
    )
    assert all(
        result.handler_calls == case["expected_calls"]
        for result, case in zip(results, cases, strict=True)
    )
    assert all("raw-request-secret" not in result.serialized_evidence for result in results)
    assert all("step-secret" not in result.serialized_evidence for result in results)
    assert all(
        result.handler_calls == 0
        for result, case in zip(results, cases, strict=True)
        if case["expected_calls"] == 0
    )
    assert all(
        result.replay_is_stable is True for result in results if result.replay_is_stable is not None
    )


@pytest.mark.asyncio
async def test_denied_discovery_and_runtime_denial_have_independent_evidence(
    tmp_path: Path,
) -> None:
    cases = {case["case_id"]: case for case in load_cases()}
    discovery = await run_static_skill_case(cases["discovery-deny"], tmp_path / "discovery")
    runtime = await run_static_skill_case(cases["runtime-deny"], tmp_path / "runtime")

    assert discovery.discovered_capability_ids == ()
    assert "discovery_deny" in discovery.capability_audit_events
    assert discovery.handler_calls == 1
    assert runtime.discovered_capability_ids == ("local.one",)
    assert "policy_deny" in runtime.capability_audit_events
    assert runtime.handler_calls == 0
