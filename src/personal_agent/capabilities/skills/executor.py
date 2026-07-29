"""Stepwise execution of validated static Skills through Capability governance."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Protocol

from ..models import CapabilityInvocation, CapabilityResult, TerminalStatus
from .models import (
    SkillExecutionRequest,
    SkillExecutionResult,
    SkillSnapshot,
    SkillStep,
    SkillTerminalStatus,
    ValidatedSkill,
)


class CapabilityExecutorPort(Protocol):
    async def execute(self, invocation: CapabilityInvocation) -> CapabilityResult: ...


Now = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class StaticSkillExecutor:
    """Execute each allowed static Skill step through CapabilityExecutor."""

    def __init__(self, capability_executor: CapabilityExecutorPort, *, now: Now = _utc_now) -> None:
        self._capability_executor = capability_executor
        self._now = now

    async def execute(
        self,
        request: SkillExecutionRequest,
        *,
        validated_skill: ValidatedSkill,
    ) -> SkillExecutionResult:
        """Preflight and execute a bounded Skill plan without bypassing governance."""
        snapshot = _snapshot(request, validated_skill)
        manifest = validated_skill.manifest
        preflight_status = _preflight(request, validated_skill, self._now())
        if preflight_status is not None:
            return _result(request.skill_run_id, preflight_status, (), None, snapshot)

        effective_allowlist = tuple(
            sorted(
                {item.capability_id for item in manifest.allowed_capabilities}
                & set(request.allowed_capability_ids)
            )
        )
        deadline = request.created_at + timedelta(seconds=manifest.timeout_seconds)
        step_results: list[CapabilityResult] = []
        metadata_bytes = 0
        final_stable_reference: str | None = None

        for index, skill_step in enumerate(request.planned_steps):
            if self._now() >= deadline:
                return _result(
                    request.skill_run_id,
                    SkillTerminalStatus.TIMEOUT,
                    tuple(step_results),
                    final_stable_reference,
                    snapshot,
                )
            invocation = _invocation(request, skill_step, index, effective_allowlist)
            try:
                step_result = await self._capability_executor.execute(invocation)
            except Exception:
                return _result(
                    request.skill_run_id,
                    SkillTerminalStatus.SYSTEM_FAULT,
                    tuple(step_results),
                    final_stable_reference,
                    snapshot,
                )
            step_results.append(step_result)
            if step_result.terminal_status is not TerminalStatus.COMPLETED:
                return _result(
                    request.skill_run_id,
                    _skill_status(step_result.terminal_status),
                    tuple(step_results),
                    final_stable_reference,
                    snapshot,
                )

            final_stable_reference = step_result.stable_reference
            metadata_bytes += _governed_metadata_bytes(step_result)
            if metadata_bytes > manifest.result_budget_bytes:
                return _result(
                    request.skill_run_id,
                    SkillTerminalStatus.RESULT_BUDGET_EXCEEDED,
                    tuple(step_results),
                    final_stable_reference,
                    snapshot,
                )

        return _result(
            request.skill_run_id,
            SkillTerminalStatus.COMPLETED,
            tuple(step_results),
            final_stable_reference,
            snapshot,
        )


def _preflight(
    request: SkillExecutionRequest,
    skill: ValidatedSkill,
    now: datetime,
) -> SkillTerminalStatus | None:
    manifest = skill.manifest
    if request.skill_id != manifest.skill_id or request.skill_version != manifest.version:
        return SkillTerminalStatus.UNKNOWN_SKILL
    if len(request.planned_steps) > manifest.max_steps:
        return SkillTerminalStatus.MAX_STEPS_EXCEEDED
    step_ids = tuple(item.step_id for item in request.planned_steps)
    if not all(step_ids) or len(set(step_ids)) != len(step_ids):
        return SkillTerminalStatus.STEP_DENIED
    allowed_pairs = {
        (item.capability_id, item.capability_version) for item in manifest.allowed_capabilities
    }
    if any(
        (item.capability_id, item.capability_version) not in allowed_pairs
        or item.capability_id not in request.allowed_capability_ids
        for item in request.planned_steps
    ):
        return SkillTerminalStatus.STEP_DENIED
    input_schema_status = _input_schema_status(manifest.input_schema, request.input)
    if input_schema_status is not None:
        return input_schema_status
    deadline = request.created_at + timedelta(seconds=manifest.timeout_seconds)
    if now >= deadline:
        return SkillTerminalStatus.TIMEOUT
    return None


def _input_schema_status(
    schema: Mapping[str, object], value: Mapping[str, object]
) -> SkillTerminalStatus | None:
    if schema.get("type") != "object":
        return SkillTerminalStatus.INVALID_MANIFEST
    required = schema.get("required", ())
    if not isinstance(required, tuple | list) or not all(
        isinstance(item, str) for item in required
    ):
        return SkillTerminalStatus.INVALID_MANIFEST
    if any(item not in value for item in required):
        return SkillTerminalStatus.STEP_FAILED
    return None


def _snapshot(request: SkillExecutionRequest, skill: ValidatedSkill) -> SkillSnapshot:
    manifest = skill.manifest
    step_ids = tuple(item.step_id for item in request.planned_steps)
    return SkillSnapshot(
        skill_id=manifest.skill_id,
        skill_version=manifest.version,
        manifest_hash=manifest.manifest_hash,
        instructions_hash=manifest.instructions_hash,
        allowed_capabilities=manifest.allowed_capabilities,
        max_steps=manifest.max_steps,
        timeout_seconds=manifest.timeout_seconds,
        result_budget_bytes=manifest.result_budget_bytes,
        step_ids=step_ids,
        step_invocation_ids=tuple(
            f"{request.skill_run_id}:{index}:{step_id}" for index, step_id in enumerate(step_ids)
        ),
        created_at=request.created_at,
    )


def _invocation(
    request: SkillExecutionRequest,
    step: SkillStep,
    index: int,
    effective_allowlist: tuple[str, ...],
) -> CapabilityInvocation:
    invocation_id = f"{request.skill_run_id}:{index}:{step.step_id}"
    return CapabilityInvocation(
        invocation_id=invocation_id,
        run_id=request.run_id,
        user_id=request.user_id,
        capability_id=step.capability_id,
        capability_version=step.capability_version,
        invocation_order=index,
        arguments=step.arguments,
        idempotency_key=invocation_id,
        environment=request.environment,
        interactive=request.interactive,
        allowed_capability_ids=effective_allowlist,
        cancel_token_id=f"{request.skill_run_id}:{index}",
        created_at=request.created_at,
    )


def _skill_status(status: TerminalStatus) -> SkillTerminalStatus:
    statuses = {
        TerminalStatus.DENIED: SkillTerminalStatus.STEP_DENIED,
        TerminalStatus.APPROVAL_UNAVAILABLE: SkillTerminalStatus.APPROVAL_UNAVAILABLE,
        TerminalStatus.CANCELLED: SkillTerminalStatus.CANCELLED,
        TerminalStatus.TIMED_OUT: SkillTerminalStatus.TIMEOUT,
        TerminalStatus.SYSTEM_FAULT: SkillTerminalStatus.SYSTEM_FAULT,
    }
    return statuses.get(status, SkillTerminalStatus.STEP_FAILED)


def _governed_metadata_bytes(result: CapabilityResult) -> int:
    payload = {
        "preview": result.preview,
        "provenance": result.provenance,
        "redaction_markers": result.redaction_markers,
        "stable_reference": result.stable_reference,
    }
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return len(serialized.encode("utf-8"))


def _result(
    skill_run_id: str,
    terminal_status: SkillTerminalStatus,
    step_results: tuple[CapabilityResult, ...],
    final_stable_reference: str | None,
    snapshot: SkillSnapshot,
) -> SkillExecutionResult:
    return SkillExecutionResult(
        skill_run_id=skill_run_id,
        terminal_status=terminal_status,
        step_results=step_results,
        final_stable_reference=final_stable_reference,
        snapshot=snapshot,
    )
