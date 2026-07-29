from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_agent.capabilities.models import (
    CapabilityDescriptor,
    CapabilityResult,
    ExecutionEnvironment,
    RiskLevel,
    TerminalStatus,
)
from personal_agent.capabilities.skills import (
    SkillCapabilityRef,
    SkillExecutionRequest,
    SkillExecutionResult,
    SkillManifest,
    SkillSnapshot,
    SkillStep,
    SkillTerminalStatus,
    StaticSkillDefinition,
    ValidatedSkill,
)


def descriptor() -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id="local.example",
        version="1.0.0",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        risk_level=RiskLevel.READ_ONLY,
        policy_scope="local:example:read",
        timeout_seconds=1.0,
        result_budget_bytes=1024,
        preview_budget_bytes=128,
        external_item_budget_bytes=256,
        external_aggregate_budget_bytes=512,
    )


def valid_manifest() -> SkillManifest:
    return SkillManifest(
        skill_id="skill.example",
        version="1.0.0",
        description="Run an example governed capability.",
        allowed_capabilities=(SkillCapabilityRef("local.example", "1.0.0"),),
        max_steps=1,
        risk_level="read_only",
        timeout_seconds=15.0,
        result_budget_bytes=1024,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        instructions_hash="instructions-sha",
        manifest_hash="manifest-sha",
    )


def snapshot() -> SkillSnapshot:
    return SkillSnapshot(
        skill_id="skill.example",
        skill_version="1.0.0",
        manifest_hash="manifest-sha",
        instructions_hash="instructions-sha",
        allowed_capabilities=(SkillCapabilityRef("local.example", "1.0.0"),),
        max_steps=1,
        timeout_seconds=15.0,
        result_budget_bytes=1024,
        step_ids=("step-1",),
        step_invocation_ids=("skill-run:0:step-1",),
        created_at=datetime.now(UTC),
    )


def test_skill_models_are_immutable_and_provider_neutral() -> None:
    manifest = valid_manifest()

    with pytest.raises(FrozenInstanceError):
        manifest.max_steps = 100  # type: ignore[misc]

    assert "claude" not in repr(manifest).casefold()
    assert "sdk" not in repr(manifest).casefold()


def test_skill_terminal_statuses_are_explicit() -> None:
    assert {item.value for item in SkillTerminalStatus} == {
        "completed",
        "unknown_skill",
        "invalid_manifest",
        "step_denied",
        "approval_unavailable",
        "step_failed",
        "max_steps_exceeded",
        "timeout",
        "cancelled",
        "result_budget_exceeded",
        "system_fault",
    }


def test_skill_contracts_connect_without_raw_snapshot_content() -> None:
    manifest = valid_manifest()
    definition = StaticSkillDefinition(
        manifest=manifest,
        instructions="full instructions must not enter the snapshot",
        source_directory=Path("v2_skills/example"),
    )
    validated = ValidatedSkill(definition=definition, resolved_capabilities=(descriptor(),))
    step = SkillStep(
        step_id="step-1",
        capability_id="local.example",
        capability_version="1.0.0",
        arguments={"input": "raw request input must not enter the snapshot"},
    )
    request = SkillExecutionRequest(
        skill_run_id="skill-run",
        run_id="run-1",
        user_id="user-a",
        skill_id="skill.example",
        skill_version="1.0.0",
        input={"input": "raw request input must not enter the snapshot"},
        planned_steps=(step,),
        environment=ExecutionEnvironment.INTERACTIVE,
        interactive=True,
        allowed_capability_ids=("local.example",),
        created_at=datetime.now(UTC),
    )
    result = SkillExecutionResult(
        skill_run_id=request.skill_run_id,
        terminal_status=SkillTerminalStatus.COMPLETED,
        step_results=(
            CapabilityResult(
                terminal_status=TerminalStatus.COMPLETED,
                reason_code="completed",
            ),
        ),
        final_stable_reference="result://skill-run",
        snapshot=snapshot(),
    )

    assert validated.manifest is manifest
    assert result.skill_run_id == request.skill_run_id
    assert result.snapshot.skill_id == manifest.skill_id
    assert "full instructions" not in repr(result.snapshot)
    assert "raw request input" not in repr(result.snapshot)
