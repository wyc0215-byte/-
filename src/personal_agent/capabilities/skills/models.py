"""Provider-neutral contracts for standalone V2 static skill governance."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from ..models import CapabilityDescriptor, CapabilityResult, ExecutionEnvironment


class SkillTerminalStatus(StrEnum):
    COMPLETED = "completed"
    UNKNOWN_SKILL = "unknown_skill"
    INVALID_MANIFEST = "invalid_manifest"
    STEP_DENIED = "step_denied"
    APPROVAL_UNAVAILABLE = "approval_unavailable"
    STEP_FAILED = "step_failed"
    MAX_STEPS_EXCEEDED = "max_steps_exceeded"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    RESULT_BUDGET_EXCEEDED = "result_budget_exceeded"
    SYSTEM_FAULT = "system_fault"


@dataclass(frozen=True)
class SkillCapabilityRef:
    capability_id: str
    capability_version: str


@dataclass(frozen=True)
class SkillManifest:
    skill_id: str
    version: str
    description: str
    allowed_capabilities: tuple[SkillCapabilityRef, ...]
    max_steps: int
    risk_level: str
    timeout_seconds: float
    result_budget_bytes: int
    input_schema: Mapping[str, object]
    output_schema: Mapping[str, object]
    instructions_hash: str
    manifest_hash: str


@dataclass(frozen=True)
class SkillStep:
    step_id: str
    capability_id: str
    capability_version: str
    arguments: Mapping[str, object]


@dataclass(frozen=True)
class SkillSnapshot:
    skill_id: str
    skill_version: str
    manifest_hash: str
    instructions_hash: str
    allowed_capabilities: tuple[SkillCapabilityRef, ...]
    max_steps: int
    timeout_seconds: float
    result_budget_bytes: int
    step_ids: tuple[str, ...]
    step_invocation_ids: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True)
class StaticSkillDefinition:
    manifest: SkillManifest
    instructions: str
    source_directory: Path


@dataclass(frozen=True)
class ValidatedSkill:
    definition: StaticSkillDefinition
    resolved_capabilities: tuple[CapabilityDescriptor, ...]

    @property
    def manifest(self) -> SkillManifest:
        return self.definition.manifest


@dataclass(frozen=True)
class SkillExecutionRequest:
    skill_run_id: str
    run_id: str
    user_id: str
    skill_id: str
    skill_version: str
    input: Mapping[str, object]
    planned_steps: tuple[SkillStep, ...]
    environment: ExecutionEnvironment
    interactive: bool
    allowed_capability_ids: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True)
class SkillExecutionResult:
    skill_run_id: str
    terminal_status: SkillTerminalStatus
    step_results: tuple[CapabilityResult, ...]
    final_stable_reference: str | None
    snapshot: SkillSnapshot
