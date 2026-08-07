"""Provider-neutral, immutable contracts for isolated coding experiments."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from types import MappingProxyType
from typing import Never, cast

from .errors import ExperimentContractError, ExperimentContractErrorCode

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:")


class ModuleProposalStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class PatchApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ExperimentWorkspaceStatus(StrEnum):
    PLANNED = "planned"
    ACTIVE = "active"
    RETAINED = "retained"
    CLEANED = "cleaned"
    CLEANUP_FAILED = "cleanup_failed"


class WorkspaceBackend(StrEnum):
    DIRECTORY_SNAPSHOT = "directory_snapshot"
    GIT_WORKTREE = "git_worktree"
    DIRECTORY = "directory"  # Legacy Task 7/8 contract value; not manager-selectable.


class WorkspaceCleanupPolicy(StrEnum):
    REMOVE = "remove"
    RETAIN = "retain"


class ExperimentRunStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


class ExperimentDecision(StrEnum):
    """Public experiment outcomes; detailed run state retains timeout evidence."""

    PASSED = "passed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INCONCLUSIVE = "inconclusive"


class ArtifactKind(StrEnum):
    STDOUT = "stdout"
    STDERR = "stderr"
    PATCH = "patch"
    DIFF_PREVIEW = "diff_preview"
    TEST_REPORT = "test_report"
    LINT_REPORT = "lint_report"
    TYPE_CHECK_REPORT = "type_check_report"
    BUILD_REPORT = "build_report"
    WORKSPACE_SNAPSHOT = "workspace_snapshot"
    REFERENCE_SNAPSHOT = "reference_snapshot"


class CommandCategory(StrEnum):
    TEST = "test"
    LINT = "lint"
    TYPE_CHECK = "type_check"
    BUILD = "build"


class ApprovalDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


class PatchChangeKind(StrEnum):
    ADD = "add"
    MODIFY = "modify"
    DELETE = "delete"
    RENAME = "rename"


def _error(code: ExperimentContractErrorCode, message: str) -> Never:
    raise ExperimentContractError(code, message)


def validate_identifier(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _error(ExperimentContractErrorCode.INVALID_IDENTIFIER, f"{name} must be non-empty")
    return value


def validate_sha256(value: str, name: str) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        _error(
            ExperimentContractErrorCode.INVALID_HASH,
            f"{name} must be a lowercase SHA-256 hex digest",
        )
    return value


def validate_relative_project_path(value: str, name: str = "path") -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        _error(
            ExperimentContractErrorCode.INVALID_RELATIVE_PATH, f"{name} must be a non-empty path"
        )
    normalized = value.replace("\\", "/")
    if (
        normalized.startswith("/")
        or normalized.startswith("//")
        or _DRIVE_PATH_RE.match(normalized)
    ):
        _error(ExperimentContractErrorCode.INVALID_RELATIVE_PATH, f"{name} must be relative")
    segments = normalized.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        _error(
            ExperimentContractErrorCode.INVALID_RELATIVE_PATH, f"{name} contains an invalid segment"
        )
    return normalized


def _validate_datetime(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _error(ExperimentContractErrorCode.INVALID_TIMESTAMP, f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def _freeze_json(value: object, name: str) -> object:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                _error(
                    ExperimentContractErrorCode.INVALID_SERIALIZED_VALUE,
                    f"{name} keys must be strings",
                )
            frozen[key] = _freeze_json(item, name)
        return MappingProxyType(frozen)
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return tuple(_freeze_json(item, name) for item in value)
    _error(ExperimentContractErrorCode.INVALID_SERIALIZED_VALUE, f"{name} must contain JSON values")


def _frozen_mapping(value: Mapping[str, object], name: str) -> Mapping[str, object]:
    frozen = _freeze_json(value, name)
    if not isinstance(frozen, Mapping):
        _error(ExperimentContractErrorCode.INVALID_SERIALIZED_VALUE, f"{name} must be a mapping")
    return cast(Mapping[str, object], frozen)


@dataclass(frozen=True)
class ExperimentBudget:
    max_candidates: int
    max_rounds: int
    total_timeout_ms: int
    command_timeout_ms: int
    max_output_bytes: int
    max_artifact_bytes: int
    max_disk_bytes: int
    max_concurrency: int

    def __post_init__(self) -> None:
        for field_name in (field.name for field in fields(self)):
            if not isinstance(getattr(self, field_name), int) or getattr(self, field_name) <= 0:
                _error(ExperimentContractErrorCode.INVALID_BUDGET, f"{field_name} must be positive")
        if self.command_timeout_ms > self.total_timeout_ms:
            _error(
                ExperimentContractErrorCode.INVALID_BUDGET, "command timeout exceeds total timeout"
            )
        if self.max_concurrency > self.max_candidates:
            _error(
                ExperimentContractErrorCode.INVALID_BUDGET, "concurrency exceeds candidate budget"
            )


@dataclass(frozen=True)
class ExperimentApprovalSnapshot:
    approval_id: str
    actor_id: str
    request_hash: str
    policy_snapshot_hash: str
    scope_snapshot_hash: str
    expires_at: datetime
    decision: ApprovalDecision
    reason: str

    def __post_init__(self) -> None:
        for name in ("approval_id", "actor_id", "reason"):
            validate_identifier(getattr(self, name), name)
        for name in ("request_hash", "policy_snapshot_hash", "scope_snapshot_hash"):
            validate_sha256(getattr(self, name), name)
        object.__setattr__(self, "expires_at", _validate_datetime(self.expires_at, "expires_at"))


@dataclass(frozen=True)
class ModuleProposal:
    proposal_id: str
    project_ref: str
    requested_change: str
    requested_by: str
    scope_paths: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    status: ModuleProposalStatus
    created_at: datetime

    def __post_init__(self) -> None:
        for name in ("proposal_id", "project_ref", "requested_by"):
            validate_identifier(getattr(self, name), name)
        if not isinstance(self.requested_change, str) or not self.requested_change.strip():
            _error(
                ExperimentContractErrorCode.MISSING_REQUIRED_FIELD,
                "requested_change must be explicit",
            )
        object.__setattr__(
            self,
            "scope_paths",
            tuple(validate_relative_project_path(path, "scope_path") for path in self.scope_paths),
        )
        object.__setattr__(
            self,
            "acceptance_criteria",
            tuple(
                _validate_text(item, "acceptance_criterion") for item in self.acceptance_criteria
            ),
        )
        object.__setattr__(self, "created_at", _validate_datetime(self.created_at, "created_at"))


@dataclass(frozen=True)
class CandidateSpec:
    candidate_id: str
    experiment_id: str
    module_proposal_id: str
    title: str
    patch_id: str
    command_plan_hash: str
    approval: ExperimentApprovalSnapshot
    created_at: datetime

    def __post_init__(self) -> None:
        for name in ("candidate_id", "experiment_id", "module_proposal_id", "patch_id"):
            validate_identifier(getattr(self, name), name)
        _validate_text(self.title, "title")
        validate_sha256(self.command_plan_hash, "command_plan_hash")
        object.__setattr__(self, "created_at", _validate_datetime(self.created_at, "created_at"))


@dataclass(frozen=True)
class ExperimentSpec:
    experiment_id: str
    project_ref: str
    source_revision: str
    module_proposal: ModuleProposal
    candidates: tuple[CandidateSpec, ...]
    budget: ExperimentBudget
    approval: ExperimentApprovalSnapshot
    created_at: datetime

    def __post_init__(self) -> None:
        for name in ("experiment_id", "project_ref", "source_revision"):
            validate_identifier(getattr(self, name), name)
        if not self.candidates or len({item.candidate_id for item in self.candidates}) != len(
            self.candidates
        ):
            _error(
                ExperimentContractErrorCode.INVALID_CROSS_REFERENCE,
                "candidates must have unique identifiers",
            )
        for candidate in self.candidates:
            if (
                candidate.experiment_id != self.experiment_id
                or candidate.module_proposal_id != self.module_proposal.proposal_id
            ):
                _error(
                    ExperimentContractErrorCode.INVALID_CROSS_REFERENCE,
                    "candidate does not belong to experiment",
                )
        object.__setattr__(self, "created_at", _validate_datetime(self.created_at, "created_at"))


@dataclass(frozen=True)
class PatchFileChange:
    """One executable, structured text-file operation.

    `in_requested_scope` is preview evidence derived by the trusted path policy;
    patch application does not trust the caller-provided value.
    """

    operation_id: str
    change_kind: PatchChangeKind
    source_path: str | None
    target_path: str | None
    before_sha256: str | None
    after_sha256: str | None
    after_content: str | None
    in_requested_scope: bool

    def __post_init__(self) -> None:
        validate_identifier(self.operation_id, "operation_id")
        if self.source_path is not None:
            object.__setattr__(
                self, "source_path", validate_relative_project_path(self.source_path, "source_path")
            )
        if self.target_path is not None:
            object.__setattr__(
                self, "target_path", validate_relative_project_path(self.target_path, "target_path")
            )
        if self.before_sha256 is not None:
            validate_sha256(self.before_sha256, "before_sha256")
        if self.after_sha256 is not None:
            validate_sha256(self.after_sha256, "after_sha256")
        if self.after_content is not None:
            if "\x00" in self.after_content:
                _error(
                    ExperimentContractErrorCode.INVALID_SCHEMA, "after_content cannot contain NUL"
                )
            if sha256(self.after_content.encode("utf-8")).hexdigest() != self.after_sha256:
                _error(
                    ExperimentContractErrorCode.PATCH_HASH_MISMATCH, "after_content hash mismatch"
                )
        self._validate_operation()

    def _validate_operation(self) -> None:
        if self.change_kind is PatchChangeKind.ADD:
            valid = (
                self.source_path is None
                and self.target_path is not None
                and self.before_sha256 is None
                and self.after_sha256 is not None
                and self.after_content is not None
            )
        elif self.change_kind is PatchChangeKind.MODIFY:
            valid = (
                self.source_path is not None
                and self.source_path == self.target_path
                and self.before_sha256 is not None
                and self.after_sha256 is not None
                and self.after_content is not None
            )
        elif self.change_kind is PatchChangeKind.DELETE:
            valid = (
                self.source_path is not None
                and self.target_path is None
                and self.before_sha256 is not None
                and self.after_sha256 is None
                and self.after_content is None
            )
        else:
            valid = (
                self.source_path is not None
                and self.target_path is not None
                and self.source_path != self.target_path
                and self.before_sha256 is not None
                and self.before_sha256 == self.after_sha256
                and self.after_content is None
            )
        if not valid:
            _error(ExperimentContractErrorCode.INVALID_SCHEMA, "invalid patch operation fields")


@dataclass(frozen=True)
class WorkspacePatch:
    patch_id: str
    experiment_id: str
    candidate_id: str
    base_revision: str
    files: tuple[PatchFileChange, ...]
    diff_reference: str
    content_hash: str
    preview: str
    approval_status: PatchApprovalStatus
    path_policy_version: str
    rollback_reference: str

    def __post_init__(self) -> None:
        for name in (
            "patch_id",
            "experiment_id",
            "candidate_id",
            "base_revision",
            "diff_reference",
            "path_policy_version",
            "rollback_reference",
        ):
            validate_identifier(getattr(self, name), name)
        if not self.files:
            _error(ExperimentContractErrorCode.INVALID_SCHEMA, "patch requires file changes")
        if len({item.operation_id for item in self.files}) != len(self.files):
            _error(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "patch operation identifiers must be unique",
            )
        operation_paths = tuple(
            frozenset(path for path in (item.source_path, item.target_path) if path is not None)
            for item in self.files
        )
        if any(
            left & right
            for index, left in enumerate(operation_paths)
            for right in operation_paths[index + 1 :]
        ):
            _error(ExperimentContractErrorCode.INVALID_SCHEMA, "patch paths must not overlap")
        validate_sha256(self.content_hash, "content_hash")
        if self.content_hash != canonical_hash(
            {
                "patch_id": self.patch_id,
                "experiment_id": self.experiment_id,
                "candidate_id": self.candidate_id,
                "base_revision": self.base_revision,
                "files": [
                    {
                        "operation_id": item.operation_id,
                        "change_kind": item.change_kind.value,
                        "source_path": item.source_path,
                        "target_path": item.target_path,
                        "before_sha256": item.before_sha256,
                        "after_sha256": item.after_sha256,
                        "after_content": item.after_content,
                    }
                    for item in self.files
                ],
                "diff_reference": self.diff_reference,
                "path_policy_version": self.path_policy_version,
            }
        ):
            _error(ExperimentContractErrorCode.PATCH_HASH_MISMATCH, "patch content hash mismatch")


@dataclass(frozen=True)
class ExperimentWorkspace:
    workspace_id: str
    experiment_id: str
    candidate_id: str
    source_revision: str
    relative_path: str
    backend: WorkspaceBackend
    owner: str
    lifecycle_status: ExperimentWorkspaceStatus
    cleanup_policy: WorkspaceCleanupPolicy
    created_at: datetime
    retained_at: datetime | None = None

    def __post_init__(self) -> None:
        for name in (
            "workspace_id",
            "experiment_id",
            "candidate_id",
            "source_revision",
            "owner",
        ):
            validate_identifier(getattr(self, name), name)
        object.__setattr__(
            self,
            "relative_path",
            validate_relative_project_path(self.relative_path, "relative_path"),
        )
        if isinstance(self.backend, str):
            object.__setattr__(self, "backend", WorkspaceBackend(self.backend))
        if isinstance(self.cleanup_policy, str):
            object.__setattr__(self, "cleanup_policy", WorkspaceCleanupPolicy(self.cleanup_policy))
        object.__setattr__(self, "created_at", _validate_datetime(self.created_at, "created_at"))
        if self.retained_at is not None:
            object.__setattr__(
                self, "retained_at", _validate_datetime(self.retained_at, "retained_at")
            )


@dataclass(frozen=True)
class CommandEvidence:
    command_id: str
    command_plan_hash: str
    argv_hash: str
    cwd_relative_path: str
    category: CommandCategory

    def __post_init__(self) -> None:
        validate_identifier(self.command_id, "command_id")
        validate_sha256(self.command_plan_hash, "command_plan_hash")
        validate_sha256(self.argv_hash, "argv_hash")
        object.__setattr__(
            self,
            "cwd_relative_path",
            validate_relative_project_path(self.cwd_relative_path, "cwd_relative_path"),
        )


@dataclass(frozen=True)
class ExperimentRun:
    run_id: str
    experiment_id: str
    candidate_id: str | None
    command: CommandEvidence
    started_at: datetime
    finished_at: datetime
    timeout_ms: int
    cancel_requested: bool
    exit_code: int | None
    stdout_artifact_id: str | None
    stderr_artifact_id: str | None
    output_truncated: bool
    resource_usage: Mapping[str, object]
    status: ExperimentRunStatus

    def __post_init__(self) -> None:
        for name in ("run_id", "experiment_id"):
            validate_identifier(getattr(self, name), name)
        if self.candidate_id is not None:
            validate_identifier(self.candidate_id, "candidate_id")
        for name in ("stdout_artifact_id", "stderr_artifact_id"):
            value = getattr(self, name)
            if value is not None:
                validate_identifier(value, name)
        if not isinstance(self.timeout_ms, int) or self.timeout_ms <= 0:
            _error(ExperimentContractErrorCode.INVALID_BUDGET, "timeout_ms must be positive")
        started_at = _validate_datetime(self.started_at, "started_at")
        finished_at = _validate_datetime(self.finished_at, "finished_at")
        if finished_at < started_at:
            _error(ExperimentContractErrorCode.INVALID_TIMESTAMP, "finished_at precedes started_at")
        if self.status is ExperimentRunStatus.CANCELLED and not self.cancel_requested:
            _error(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "cancelled runs require cancel_requested",
            )
        object.__setattr__(self, "started_at", started_at)
        object.__setattr__(self, "finished_at", finished_at)
        object.__setattr__(
            self, "resource_usage", _frozen_mapping(self.resource_usage, "resource_usage")
        )


@dataclass(frozen=True)
class ArtifactReference:
    artifact_id: str
    kind: ArtifactKind
    uri: str
    media_type: str
    size_bytes: int
    sha256: str
    producer: str
    experiment_id: str
    candidate_id: str | None
    retention: str
    created_at: datetime

    def __post_init__(self) -> None:
        for name in ("artifact_id", "uri", "media_type", "producer", "experiment_id", "retention"):
            validate_identifier(getattr(self, name), name)
        if self.candidate_id is not None:
            validate_identifier(self.candidate_id, "candidate_id")
        if not isinstance(self.size_bytes, int) or self.size_bytes < 0:
            _error(ExperimentContractErrorCode.INVALID_SCHEMA, "size_bytes must be non-negative")
        validate_sha256(self.sha256, "sha256")
        object.__setattr__(self, "created_at", _validate_datetime(self.created_at, "created_at"))


@dataclass(frozen=True)
class ExperimentResult:
    result_id: str
    experiment_id: str
    candidate_id: str
    module_proposal_id: str
    baseline_runs: tuple[ExperimentRun, ...]
    candidate_runs: tuple[ExperimentRun, ...]
    correctness: Mapping[str, object]
    test_summary: Mapping[str, object]
    lint_summary: Mapping[str, object]
    build_summary: Mapping[str, object]
    duration_ms: int
    resource_usage: Mapping[str, object]
    failure_artifact_ids: tuple[str, ...]
    artifacts: tuple[ArtifactReference, ...]
    provenance: object
    decision: ExperimentDecision
    created_at: datetime

    def __post_init__(self) -> None:
        for name in ("result_id", "experiment_id", "candidate_id", "module_proposal_id"):
            validate_identifier(getattr(self, name), name)
        if not isinstance(self.duration_ms, int) or self.duration_ms < 0:
            _error(ExperimentContractErrorCode.INVALID_SCHEMA, "duration_ms must be non-negative")
        for run in self.baseline_runs:
            if run.experiment_id != self.experiment_id or run.candidate_id is not None:
                _error(ExperimentContractErrorCode.INVALID_CROSS_REFERENCE, "invalid baseline run")
        for run in self.candidate_runs:
            if run.experiment_id != self.experiment_id or run.candidate_id != self.candidate_id:
                _error(ExperimentContractErrorCode.INVALID_CROSS_REFERENCE, "invalid candidate run")
        for artifact in self.artifacts:
            if artifact.experiment_id != self.experiment_id or artifact.candidate_id not in {
                None,
                self.candidate_id,
            }:
                _error(ExperimentContractErrorCode.INVALID_CROSS_REFERENCE, "invalid artifact")
        for artifact_id in self.failure_artifact_ids:
            validate_identifier(artifact_id, "failure_artifact_id")
        for name in (
            "correctness",
            "test_summary",
            "lint_summary",
            "build_summary",
            "resource_usage",
        ):
            object.__setattr__(self, name, _frozen_mapping(getattr(self, name), name))
        object.__setattr__(self, "created_at", _validate_datetime(self.created_at, "created_at"))


def _validate_text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _error(ExperimentContractErrorCode.INVALID_SCHEMA, f"{name} must be non-empty")
    return value


def canonical_json(value: Mapping[str, object]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_hash(value: Mapping[str, object]) -> str:
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


def to_dict(value: object) -> object:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, datetime):
        return _validate_datetime(value, "datetime").isoformat().replace("+00:00", "Z")
    if isinstance(value, Mapping):
        return {key: to_dict(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [to_dict(item) for item in value]
    dataclass_fields = getattr(value, "__dataclass_fields__", None)
    if isinstance(dataclass_fields, dict):
        return {field_name: to_dict(getattr(value, field_name)) for field_name in dataclass_fields}
    if value is None or isinstance(value, str | int | float | bool):
        return value
    _error(ExperimentContractErrorCode.INVALID_SERIALIZED_VALUE, "value is not serializable")


def _parse_mapping(value: object, expected: set[str], name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        _error(ExperimentContractErrorCode.INVALID_SCHEMA, f"{name} must be an object")
    item = cast(Mapping[str, object], value)
    actual = set(item)
    missing = expected - actual
    extra = actual - expected
    if missing:
        _error(
            ExperimentContractErrorCode.MISSING_REQUIRED_FIELD,
            f"{name} missing {sorted(missing)!r}",
        )
    if extra:
        _error(
            ExperimentContractErrorCode.UNKNOWN_FIELD,
            f"{name} has unknown fields {sorted(extra)!r}",
        )
    return item


def _parse_datetime(value: object, name: str) -> datetime:
    if not isinstance(value, str):
        _error(ExperimentContractErrorCode.INVALID_TIMESTAMP, f"{name} must be a timestamp")
    timestamp = cast(str, value)
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_TIMESTAMP, f"invalid {name}"
        ) from error
    return _validate_datetime(parsed, name)


def _parse_enum[Enum: StrEnum](enum_type: type[Enum], value: object, name: str) -> Enum:
    if not isinstance(value, str):
        _error(ExperimentContractErrorCode.INVALID_ENUM_VALUE, f"{name} must be a string")
    try:
        return enum_type(cast(str, value))
    except ValueError as error:
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_ENUM_VALUE, f"invalid {name}"
        ) from error


def module_proposal_from_dict(value: object) -> ModuleProposal:
    item = _parse_mapping(value, {field.name for field in fields(ModuleProposal)}, "ModuleProposal")
    return ModuleProposal(
        proposal_id=_require_str(item, "proposal_id"),
        project_ref=_require_str(item, "project_ref"),
        requested_change=_require_str(item, "requested_change"),
        requested_by=_require_str(item, "requested_by"),
        scope_paths=_parse_string_tuple(item["scope_paths"], "scope_paths"),
        acceptance_criteria=_parse_string_tuple(item["acceptance_criteria"], "acceptance_criteria"),
        status=_parse_enum(ModuleProposalStatus, item["status"], "status"),
        created_at=_parse_datetime(item["created_at"], "created_at"),
    )


def experiment_budget_from_dict(value: object) -> ExperimentBudget:
    item = _parse_mapping(
        value, {field.name for field in fields(ExperimentBudget)}, "ExperimentBudget"
    )
    return ExperimentBudget(**{name: _require_int(item, name) for name in item})


def approval_snapshot_from_dict(value: object) -> ExperimentApprovalSnapshot:
    item = _parse_mapping(
        value,
        {field.name for field in fields(ExperimentApprovalSnapshot)},
        "ExperimentApprovalSnapshot",
    )
    return ExperimentApprovalSnapshot(
        approval_id=_require_str(item, "approval_id"),
        actor_id=_require_str(item, "actor_id"),
        request_hash=_require_str(item, "request_hash"),
        policy_snapshot_hash=_require_str(item, "policy_snapshot_hash"),
        scope_snapshot_hash=_require_str(item, "scope_snapshot_hash"),
        expires_at=_parse_datetime(item["expires_at"], "expires_at"),
        decision=_parse_enum(ApprovalDecision, item["decision"], "decision"),
        reason=_require_str(item, "reason"),
    )


def candidate_spec_from_dict(value: object) -> CandidateSpec:
    item = _parse_mapping(value, {field.name for field in fields(CandidateSpec)}, "CandidateSpec")
    return CandidateSpec(
        candidate_id=_require_str(item, "candidate_id"),
        experiment_id=_require_str(item, "experiment_id"),
        module_proposal_id=_require_str(item, "module_proposal_id"),
        title=_require_str(item, "title"),
        patch_id=_require_str(item, "patch_id"),
        command_plan_hash=_require_str(item, "command_plan_hash"),
        approval=approval_snapshot_from_dict(item["approval"]),
        created_at=_parse_datetime(item["created_at"], "created_at"),
    )


def experiment_spec_from_dict(value: object) -> ExperimentSpec:
    item = _parse_mapping(value, {field.name for field in fields(ExperimentSpec)}, "ExperimentSpec")
    candidates = item["candidates"]
    if not isinstance(candidates, list):
        _error(ExperimentContractErrorCode.INVALID_SCHEMA, "candidates must be a list")
    candidate_items = cast(list[object], candidates)
    return ExperimentSpec(
        experiment_id=_require_str(item, "experiment_id"),
        project_ref=_require_str(item, "project_ref"),
        source_revision=_require_str(item, "source_revision"),
        module_proposal=module_proposal_from_dict(item["module_proposal"]),
        candidates=tuple(candidate_spec_from_dict(candidate) for candidate in candidate_items),
        budget=experiment_budget_from_dict(item["budget"]),
        approval=approval_snapshot_from_dict(item["approval"]),
        created_at=_parse_datetime(item["created_at"], "created_at"),
    )


def _require_str(item: Mapping[str, object], name: str) -> str:
    value = item[name]
    if not isinstance(value, str):
        _error(ExperimentContractErrorCode.INVALID_SCHEMA, f"{name} must be a string")
    return cast(str, value)


def _require_int(item: Mapping[str, object], name: str) -> int:
    value = item[name]
    if not isinstance(value, int) or isinstance(value, bool):
        _error(ExperimentContractErrorCode.INVALID_SCHEMA, f"{name} must be an integer")
    return cast(int, value)


def _parse_string_tuple(value: object, name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        _error(ExperimentContractErrorCode.INVALID_SCHEMA, f"{name} must be a list of strings")
    return tuple(cast(list[str], value))
