from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_agent.capabilities.models import (
    CapabilityInvocation,
    CapabilityResult,
    ExecutionEnvironment,
    TerminalStatus,
)
from personal_agent.capabilities.skills.executor import StaticSkillExecutor
from personal_agent.capabilities.skills.journal import InMemorySkillJournal, SkillAuditEvent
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
    def __init__(self) -> None:
        self.calls: list[CapabilityInvocation] = []

    async def execute(self, invocation: CapabilityInvocation) -> CapabilityResult:
        self.calls.append(invocation)
        return CapabilityResult(
            TerminalStatus.COMPLETED,
            "completed",
            preview="governed-preview",
            stable_reference="governed:reference",
        )


def validated_skill(*, manifest_hash: str = "manifest-hash") -> ValidatedSkill:
    manifest = SkillManifest(
        skill_id="skill.example",
        version="1.0.0",
        description="Run a bounded capability.",
        allowed_capabilities=(SkillCapabilityRef("local.one", "1.0.0"),),
        max_steps=1,
        risk_level="read_only",
        timeout_seconds=15.0,
        result_budget_bytes=1024,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        instructions_hash="instructions-hash",
        manifest_hash=manifest_hash,
    )
    return ValidatedSkill(
        StaticSkillDefinition(manifest, "full instructions are secret", Path("v2_skills/example")),
        (),
    )


def request(*, input: dict[str, object] | None = None) -> SkillExecutionRequest:
    return SkillExecutionRequest(
        skill_run_id="skill-run",
        run_id="run-1",
        user_id="user-a",
        skill_id="skill.example",
        skill_version="1.0.0",
        input=input or {"secret": "raw-request-secret"},
        planned_steps=(
            SkillStep("diagnose", "local.one", "1.0.0", {"token": "step-secret"}),
        ),
        environment=ExecutionEnvironment.INTERACTIVE,
        interactive=True,
        allowed_capability_ids=("local.one",),
        created_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_skill_snapshot_and_audit_are_persisted_without_raw_content() -> None:
    journal = InMemorySkillJournal()
    capability_executor = RecordingCapabilityExecutor()
    result = await StaticSkillExecutor(capability_executor, journal=journal).execute(
        request(), validated_skill=validated_skill()
    )

    stored = journal.snapshot_for("skill-run")

    assert result.terminal_status is SkillTerminalStatus.COMPLETED
    assert stored.snapshot.manifest_hash == "manifest-hash"
    assert stored.snapshot.instructions_hash == "instructions-hash"
    assert stored.snapshot.step_invocation_ids == ("skill-run:0:diagnose",)
    assert [event.event_type for event in stored.audit_events] == [
        "skill_intent_persisted",
        "skill_snapshot_persisted",
        "skill_started",
        "skill_step_started",
        "skill_step_completed",
        "skill_terminal_persisted",
    ]
    assert "raw-request-secret" not in repr(stored)
    assert "step-secret" not in repr(stored)
    assert "full instructions" not in repr(stored)


@pytest.mark.asyncio
async def test_terminal_skill_replay_does_not_reexecute_capability() -> None:
    journal = InMemorySkillJournal()
    capability_executor = RecordingCapabilityExecutor()
    executor = StaticSkillExecutor(capability_executor, journal=journal)
    first = await executor.execute(request(), validated_skill=validated_skill())
    audit_count = len(journal.audit_events)

    replay = await executor.execute(request(), validated_skill=validated_skill())

    assert replay == first
    assert len(capability_executor.calls) == 1
    assert len(journal.audit_events) == audit_count


@pytest.mark.asyncio
async def test_changed_input_or_snapshot_conflicts_without_capability_execution() -> None:
    journal = InMemorySkillJournal()
    capability_executor = RecordingCapabilityExecutor()
    executor = StaticSkillExecutor(capability_executor, journal=journal)
    await executor.execute(request(), validated_skill=validated_skill())

    changed_input = await executor.execute(
        request(input={"secret": "changed"}), validated_skill=validated_skill()
    )
    changed_manifest = await executor.execute(
        request(),
        validated_skill=validated_skill(manifest_hash="new"),
    )

    assert changed_input.terminal_status is SkillTerminalStatus.SYSTEM_FAULT
    assert changed_manifest.terminal_status is SkillTerminalStatus.SYSTEM_FAULT
    assert len(capability_executor.calls) == 1


@pytest.mark.asyncio
async def test_audit_failure_replaces_terminal_result_and_records_reconciliation() -> None:
    class FailingJournal(InMemorySkillJournal):
        def append_audit(self, event: SkillAuditEvent) -> None:
            if event.event_type == "skill_step_completed":
                raise OSError("audit unavailable")
            super().append_audit(event)

    journal = FailingJournal()
    capability_executor = RecordingCapabilityExecutor()
    executor = StaticSkillExecutor(capability_executor, journal=journal)

    fault = await executor.execute(request(), validated_skill=validated_skill())
    replay = await executor.execute(request(), validated_skill=validated_skill())

    assert fault.terminal_status is SkillTerminalStatus.SYSTEM_FAULT
    assert replay == fault
    assert len(capability_executor.calls) == 1
    assert journal.reconciliation[0].invocation_id == "skill-run"
    assert journal.reconciliation[0].reason_code == "audit_failed"


@pytest.mark.asyncio
async def test_preflight_timeout_is_audited_and_replayed() -> None:
    journal = InMemorySkillJournal()
    capability_executor = RecordingCapabilityExecutor()
    expired = request()
    expired = SkillExecutionRequest(
        **{**expired.__dict__, "created_at": datetime(2020, 1, 1, tzinfo=UTC)}
    )
    executor = StaticSkillExecutor(capability_executor, journal=journal)

    first = await executor.execute(expired, validated_skill=validated_skill())
    replay = await executor.execute(expired, validated_skill=validated_skill())

    assert first.terminal_status is SkillTerminalStatus.TIMEOUT
    assert replay == first
    assert capability_executor.calls == []
    assert [event.event_type for event in journal.snapshot_for("skill-run").audit_events] == [
        "skill_intent_persisted",
        "skill_snapshot_persisted",
        "skill_started",
        "skill_timed_out",
        "skill_terminal_persisted",
    ]
