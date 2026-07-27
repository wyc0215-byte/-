"""Immutable V1 domain models."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from personal_agent.domain.enums import (
    ExecutionMode,
    MemoryStatus,
    ProgressStage,
    RiskLevel,
    RunStatus,
)


@dataclass(frozen=True)
class InboundMessage:
    user_id: str
    session_id: str
    content: str
    message_id: str
    created_at: datetime


@dataclass(frozen=True)
class OutboundMessage:
    message_id: str
    run_id: str
    user_id: str
    session_id: str
    content: str
    created_at: datetime


@dataclass(frozen=True)
class MemoryRecord:
    memory_id: str
    user_id: str
    key: str
    value: str
    source_message_id: str
    confidence: float
    importance: float
    status: MemoryStatus
    valid_from: datetime
    valid_to: datetime | None = None
    superseded_by: str | None = None


@dataclass(frozen=True)
class ContextBundle:
    user_profile: tuple[MemoryRecord, ...]
    session_summary: str
    recent_messages: tuple[dict[str, str], ...]
    estimated_tokens: int


@dataclass(frozen=True)
class RouteDecision:
    mode: ExecutionMode
    skill_name: str | None = None


@dataclass(frozen=True)
class RuntimeRequest:
    run_id: str
    message_id: str
    user_id: str
    session_id: str
    mode: ExecutionMode
    user_content: str
    context: ContextBundle
    skill_name: str | None = None
    skill_version: str | None = None
    skill_instructions: str | None = None


@dataclass(frozen=True)
class RuntimeResult:
    content: str
    tool_events: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    provider_session_id: str | None = None


@dataclass(frozen=True)
class ProgressEvent:
    run_id: str
    stage: ProgressStage
    tool_name: str | None = None
    tool_risk: RiskLevel | None = None


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    input_message_id: str
    output_message_id: str | None
    user_id: str
    session_id: str
    execution_mode: ExecutionMode
    skill_name: str | None
    skill_version: str | None
    skill_hash: str | None
    status: RunStatus
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None
