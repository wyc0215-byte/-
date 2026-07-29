from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from personal_agent.capabilities.models import (
    CapabilityDescriptor,
    CapabilityInvocation,
    CapabilityResult,
    ExecutionEnvironment,
    RiskLevel,
    TerminalStatus,
)
from personal_agent.capabilities.skills.executor import StaticSkillExecutor
from personal_agent.capabilities.skills.models import (
    SkillCapabilityRef,
    SkillExecutionRequest,
    SkillManifest,
    SkillStep,
    SkillTerminalStatus,
    StaticSkillDefinition,
    ValidatedSkill,
)


class RecordingCapabilityExecutor:
    def __init__(self, results: tuple[CapabilityResult, ...]) -> None:
        self._results = list(results)
        self.execute_calls: list[CapabilityInvocation] = []

    async def execute(self, invocation: CapabilityInvocation) -> CapabilityResult:
        self.execute_calls.append(invocation)
        return self._results.pop(0)


class FakeClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def descriptor(capability_id: str, version: str = "1.0.0") -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id=capability_id,
        version=version,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        risk_level=RiskLevel.READ_ONLY,
        policy_scope=f"{capability_id}:read",
        timeout_seconds=1.0,
        result_budget_bytes=1024,
        preview_budget_bytes=128,
        external_item_budget_bytes=128,
        external_aggregate_budget_bytes=256,
    )


def skill(
    *descriptors: CapabilityDescriptor,
    max_steps: int = 2,
    timeout_seconds: float = 15.0,
    result_budget_bytes: int = 1024,
    input_schema: dict[str, object] | None = None,
) -> ValidatedSkill:
    refs = tuple(
        SkillCapabilityRef(item.capability_id, item.version)
        for item in sorted(descriptors, key=lambda item: (item.capability_id, item.version))
    )
    manifest = SkillManifest(
        skill_id="skill.example",
        version="1.0.0",
        description="Run bounded governed capabilities.",
        allowed_capabilities=refs,
        max_steps=max_steps,
        risk_level="read_only",
        timeout_seconds=timeout_seconds,
        result_budget_bytes=result_budget_bytes,
        input_schema=input_schema or {"type": "object"},
        output_schema={"type": "object"},
        instructions_hash="instructions-hash",
        manifest_hash="manifest-hash",
    )
    return ValidatedSkill(
        definition=StaticSkillDefinition(
            manifest,
            "bounded instructions",
            Path("v2_skills/example"),
        ),
        resolved_capabilities=refs_to_descriptors(refs, descriptors),
    )


def refs_to_descriptors(
    refs: tuple[SkillCapabilityRef, ...],
    descriptors: tuple[CapabilityDescriptor, ...],
) -> tuple[CapabilityDescriptor, ...]:
    by_key = {(item.capability_id, item.version): item for item in descriptors}
    return tuple(by_key[(item.capability_id, item.capability_version)] for item in refs)


def step(
    step_id: str,
    capability_id: str,
    version: str = "1.0.0",
) -> SkillStep:
    return SkillStep(step_id, capability_id, version, {"path": capability_id})


def request(
    *steps: SkillStep,
    skill_id: str = "skill.example",
    skill_version: str = "1.0.0",
    allowed_capability_ids: tuple[str, ...] = ("local.one", "local.two"),
    input: dict[str, object] | None = None,
    created_at: datetime | None = None,
) -> SkillExecutionRequest:
    return SkillExecutionRequest(
        skill_run_id="skill-run",
        run_id="run-1",
        user_id="user-a",
        skill_id=skill_id,
        skill_version=skill_version,
        input=input or {},
        planned_steps=steps,
        environment=ExecutionEnvironment.INTERACTIVE,
        interactive=True,
        allowed_capability_ids=allowed_capability_ids,
        created_at=created_at or datetime.now(UTC),
    )


def completed(reference: str) -> CapabilityResult:
    return CapabilityResult(
        TerminalStatus.COMPLETED,
        "completed",
        preview=f"preview-{reference}",
        stable_reference=reference,
        provenance=(f"source-{reference}",),
        redaction_markers=("redacted",),
    )


@pytest.mark.asyncio
async def test_every_skill_step_uses_capability_executor() -> None:
    local_one = descriptor("local.one")
    local_two = descriptor("local.two")
    executor = RecordingCapabilityExecutor((completed("r1"), completed("r2")))
    request_value = request(step("s1", "local.one"), step("s2", "local.two"))

    result = await StaticSkillExecutor(executor).execute(
        request_value,
        validated_skill=skill(local_one, local_two),
    )

    assert result.terminal_status is SkillTerminalStatus.COMPLETED
    assert result.step_results == (completed("r1"), completed("r2"))
    assert result.final_stable_reference == "r2"
    assert [item.capability_id for item in executor.execute_calls] == ["local.one", "local.two"]
    assert [item.invocation_id for item in executor.execute_calls] == [
        "skill-run:0:s1",
        "skill-run:1:s2",
    ]
    assert [item.idempotency_key for item in executor.execute_calls] == [
        "skill-run:0:s1",
        "skill-run:1:s2",
    ]
    assert [item.cancel_token_id for item in executor.execute_calls] == [
        "skill-run:0",
        "skill-run:1",
    ]
    assert [item.invocation_order for item in executor.execute_calls] == [0, 1]
    assert all(
        item.allowed_capability_ids == ("local.one", "local.two")
        for item in executor.execute_calls
    )
    assert result.snapshot.step_ids == ("s1", "s2")
    assert result.snapshot.step_invocation_ids == ("skill-run:0:s1", "skill-run:1:s2")
    assert result.snapshot.manifest_hash == "manifest-hash"
    assert "bounded instructions" not in repr(result.snapshot)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_value", "skill_value", "expected_status"),
    [
        (
            request(step("s1", "local.one"), skill_id="unknown"),
            skill(descriptor("local.one")),
            SkillTerminalStatus.UNKNOWN_SKILL,
        ),
        (
            request(step("s1", "local.one"), skill_version="2.0.0"),
            skill(descriptor("local.one")),
            SkillTerminalStatus.UNKNOWN_SKILL,
        ),
        (
            request(step("s1", "local.one"), step("s2", "local.two")),
            skill(descriptor("local.one"), descriptor("local.two"), max_steps=1),
            SkillTerminalStatus.MAX_STEPS_EXCEEDED,
        ),
        (
            request(step("same", "local.one"), step("same", "local.two")),
            skill(descriptor("local.one"), descriptor("local.two")),
            SkillTerminalStatus.STEP_DENIED,
        ),
        (
            request(step("s1", "local.forbidden")),
            skill(descriptor("local.one")),
            SkillTerminalStatus.STEP_DENIED,
        ),
        (
            request(step("s1", "local.one", "2.0.0")),
            skill(descriptor("local.one")),
            SkillTerminalStatus.STEP_DENIED,
        ),
        (
            request(step("s1", "local.one"), allowed_capability_ids=("local.two",)),
            skill(descriptor("local.one")),
            SkillTerminalStatus.STEP_DENIED,
        ),
    ],
)
async def test_invalid_skill_requests_never_reach_capability_executor(
    request_value: SkillExecutionRequest,
    skill_value: ValidatedSkill,
    expected_status: SkillTerminalStatus,
) -> None:
    executor = RecordingCapabilityExecutor(())

    result = await StaticSkillExecutor(executor).execute(
        request_value,
        validated_skill=skill_value,
    )

    assert result.terminal_status is expected_status
    assert result.step_results == ()
    assert executor.execute_calls == []


@pytest.mark.asyncio
async def test_input_schema_failure_is_step_failed_without_capability_execution() -> None:
    executor = RecordingCapabilityExecutor(())

    result = await StaticSkillExecutor(executor).execute(
        request(step("s1", "local.one"), input={}),
        validated_skill=skill(
            descriptor("local.one"),
            input_schema={"type": "object", "required": ["path"]},
        ),
    )

    assert result.terminal_status is SkillTerminalStatus.STEP_FAILED
    assert result.step_results == ()
    assert executor.execute_calls == []


@pytest.mark.asyncio
async def test_expired_request_and_deadline_between_steps_prevent_new_execution() -> None:
    local_one = descriptor("local.one")
    local_two = descriptor("local.two")
    created_at = datetime(2026, 7, 29, tzinfo=UTC)
    clock = FakeClock(created_at + timedelta(seconds=16))
    expired_executor = RecordingCapabilityExecutor(())

    expired = await StaticSkillExecutor(expired_executor, now=clock).execute(
        request(step("s1", "local.one"), created_at=created_at),
        validated_skill=skill(local_one),
    )

    assert expired.terminal_status is SkillTerminalStatus.TIMEOUT
    assert expired_executor.execute_calls == []

    clock.value = created_at
    executor = RecordingCapabilityExecutor((completed("r1"), completed("r2")))

    async def execute_then_expire(invocation: CapabilityInvocation) -> CapabilityResult:
        executor.execute_calls.append(invocation)
        clock.value = created_at + timedelta(seconds=16)
        return executor._results.pop(0)

    executor.execute = execute_then_expire  # type: ignore[method-assign]
    between_steps = await StaticSkillExecutor(executor, now=clock).execute(
        request(step("s1", "local.one"), step("s2", "local.two"), created_at=created_at),
        validated_skill=skill(local_one, local_two),
    )

    assert between_steps.terminal_status is SkillTerminalStatus.TIMEOUT
    assert between_steps.step_results == (completed("r1"),)
    assert [
        item.invocation_id.rsplit(":", maxsplit=1)[-1]
        for item in executor.execute_calls
    ] == ["s1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capability_status", "expected_skill_status"),
    [
        (TerminalStatus.DENIED, SkillTerminalStatus.STEP_DENIED),
        (TerminalStatus.APPROVAL_UNAVAILABLE, SkillTerminalStatus.APPROVAL_UNAVAILABLE),
        (TerminalStatus.CANCELLED, SkillTerminalStatus.CANCELLED),
        (TerminalStatus.TIMED_OUT, SkillTerminalStatus.TIMEOUT),
        (TerminalStatus.SYSTEM_FAULT, SkillTerminalStatus.SYSTEM_FAULT),
        (TerminalStatus.EXECUTION_FAILED, SkillTerminalStatus.STEP_FAILED),
        (TerminalStatus.IDEMPOTENCY_IN_PROGRESS, SkillTerminalStatus.STEP_FAILED),
    ],
)
async def test_terminal_step_failure_stops_the_skill(
    capability_status: TerminalStatus,
    expected_skill_status: SkillTerminalStatus,
) -> None:
    executor = RecordingCapabilityExecutor(
        (
            CapabilityResult(capability_status, "failed"),
            completed("later"),
        )
    )

    result = await StaticSkillExecutor(executor).execute(
        request(step("s1", "local.one"), step("s2", "local.two")),
        validated_skill=skill(descriptor("local.one"), descriptor("local.two")),
    )

    assert result.terminal_status is expected_skill_status
    assert result.step_results == (CapabilityResult(capability_status, "failed"),)
    assert [
        item.invocation_id.rsplit(":", maxsplit=1)[-1]
        for item in executor.execute_calls
    ] == ["s1"]


@pytest.mark.asyncio
async def test_governed_metadata_budget_stops_before_later_steps() -> None:
    first = completed("first")
    second = completed("second")
    budget = len(
        b'{"preview":"preview-first","provenance":["source-first"],'
        b'"redaction_markers":["redacted"],"stable_reference":"first"}'
    )
    executor = RecordingCapabilityExecutor((first, second, completed("later")))

    result = await StaticSkillExecutor(executor).execute(
        request(
            step("s1", "local.one"),
            step("s2", "local.two"),
            step("s3", "local.three"),
            allowed_capability_ids=("local.one", "local.two", "local.three"),
        ),
        validated_skill=skill(
            descriptor("local.one"),
            descriptor("local.two"),
            descriptor("local.three"),
            max_steps=3,
            result_budget_bytes=budget,
        ),
    )

    assert result.terminal_status is SkillTerminalStatus.RESULT_BUDGET_EXCEEDED
    assert result.step_results == (first, second)
    assert result.final_stable_reference == "second"
    assert [
        item.invocation_id.rsplit(":", maxsplit=1)[-1]
        for item in executor.execute_calls
    ] == ["s1", "s2"]


@pytest.mark.asyncio
async def test_malformed_input_schema_is_invalid_manifest() -> None:
    valid_skill = skill(descriptor("local.one"))
    malformed = replace(
        valid_skill,
        definition=replace(
            valid_skill.definition,
            manifest=replace(valid_skill.manifest, input_schema={"type": "array"}),
        ),
    )
    executor = RecordingCapabilityExecutor(())

    result = await StaticSkillExecutor(executor).execute(
        request(step("s1", "local.one")),
        validated_skill=malformed,
    )

    assert result.terminal_status is SkillTerminalStatus.INVALID_MANIFEST
    assert executor.execute_calls == []
