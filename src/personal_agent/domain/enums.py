"""V1 domain enumerations."""

from enum import StrEnum


class ExecutionMode(StrEnum):
    DIRECT = "direct"
    REACT = "react"


class ProgressStage(StrEnum):
    PREPARING_CONTEXT = "preparing_context"
    CALLING_MODEL = "calling_model"
    EXECUTING_TOOL = "executing_tool"
    SAVING_RESULT = "saving_result"
    COMPLETED = "completed"


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class RiskLevel(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    EXTERNAL_EFFECT = "external_effect"
    DESTRUCTIVE = "destructive"


class PolicyDecision(StrEnum):
    ALLOW = "allow"
    REQUIRE_CONFIRMATION = "require_confirmation"
    DENY = "deny"


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    DELETED = "deleted"
