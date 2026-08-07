"""Pydantic request and response schemas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MessageCreate(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    message_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=64_000)


class MessageResponse(BaseModel):
    run_id: str
    session_id: str
    content: str
    status: Literal["completed"] = "completed"


class MemoryCreate(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=4096)


class UserAction(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)


class ExperimentProposalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    project_ref: str = Field(min_length=1, max_length=256)
    requested_change: str = Field(min_length=1, max_length=16_000)
    scope_paths: tuple[str, ...] = Field(min_length=1, max_length=32)
    acceptance_criteria: tuple[str, ...] = Field(min_length=1, max_length=32)


class ExperimentEvidenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    proposal_id: str = Field(min_length=1, max_length=128)
    paths: tuple[str, ...] = Field(min_length=1, max_length=32)
    max_item_bytes: int = Field(gt=0, le=256 * 1024)
    max_total_bytes: int = Field(gt=0, le=4 * 1024 * 1024)


class ExperimentPlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    source_revision: str = Field(min_length=1, max_length=128)
    registered_commands: tuple[str, ...] = Field(min_length=1, max_length=8)


class ExperimentCandidateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    patch_hash: str = Field(min_length=64, max_length=64)
    title: str = Field(min_length=1, max_length=256)


class ExperimentApprovalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    operation: Literal["run", "apply_patch", "rollback", "retain", "cleanup"]
    binding: dict[str, object]


class ExperimentApprovalConsume(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    token: str = Field(min_length=32, max_length=512)
    binding: dict[str, object]


class ExperimentRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=16, max_length=256)
    approval_token: str = Field(min_length=32, max_length=512)
