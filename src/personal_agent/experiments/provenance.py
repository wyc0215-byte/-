"""Immutable provenance records for isolated coding experiment evidence."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from enum import StrEnum
from typing import Never, cast

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import (
    CommandCategory,
    canonical_hash,
    to_dict,
    validate_identifier,
    validate_relative_project_path,
    validate_sha256,
)


class SourceTrustLevel(StrEnum):
    LOCAL_PROJECT = "local_project"
    UNTRUSTED_REFERENCE = "untrusted_reference"


class LicenseStatus(StrEnum):
    CONFIRMED = "confirmed"
    UNKNOWN = "license_unknown"
    RESTRICTED = "restricted"


@dataclass(frozen=True)
class UserInputProvenance:
    input_id: str
    proposal_id: str
    actor_id: str
    normalized_input_hash: str
    recorded_at: datetime

    def __post_init__(self) -> None:
        for name in ("input_id", "proposal_id", "actor_id"):
            validate_identifier(getattr(self, name), name)
        validate_sha256(self.normalized_input_hash, "normalized_input_hash")
        _validate_timestamp(self.recorded_at, "recorded_at")


@dataclass(frozen=True)
class SourceSnapshot:
    source_snapshot_id: str
    source_kind: str
    source_uri: str
    revision: str
    relative_path: str
    content_sha256: str
    trust_level: SourceTrustLevel
    license_status: LicenseStatus
    captured_at: datetime

    def __post_init__(self) -> None:
        for name in ("source_snapshot_id", "source_kind", "source_uri", "revision"):
            validate_identifier(getattr(self, name), name)
        object.__setattr__(
            self,
            "relative_path",
            validate_relative_project_path(self.relative_path, "relative_path"),
        )
        validate_sha256(self.content_sha256, "content_sha256")
        _validate_timestamp(self.captured_at, "captured_at")


@dataclass(frozen=True)
class PatchProvenance:
    patch_id: str
    experiment_id: str
    candidate_id: str
    base_revision: str
    content_hash: str

    def __post_init__(self) -> None:
        for name in ("patch_id", "experiment_id", "candidate_id", "base_revision"):
            validate_identifier(getattr(self, name), name)
        validate_sha256(self.content_hash, "content_hash")


@dataclass(frozen=True)
class CommandProvenance:
    command_id: str
    command_plan_hash: str
    argv_hash: str
    cwd_relative_path: str
    category: CommandCategory

    def __post_init__(self) -> None:
        for name in ("command_id",):
            validate_identifier(getattr(self, name), name)
        for name in ("command_plan_hash", "argv_hash"):
            validate_sha256(getattr(self, name), name)
        object.__setattr__(
            self,
            "cwd_relative_path",
            validate_relative_project_path(self.cwd_relative_path, "cwd_relative_path"),
        )


@dataclass(frozen=True)
class ExperimentProvenance:
    proposal_id: str
    experiment_id: str
    candidate_id: str
    user_input: UserInputProvenance
    source_snapshots: tuple[SourceSnapshot, ...]
    patch: PatchProvenance
    commands: tuple[CommandProvenance, ...]
    created_at: datetime

    def __post_init__(self) -> None:
        for name in ("proposal_id", "experiment_id", "candidate_id"):
            validate_identifier(getattr(self, name), name)
        if self.user_input.proposal_id != self.proposal_id:
            _cross_reference("user input does not belong to proposal")
        if not self.source_snapshots:
            _invalid("provenance requires a source snapshot")
        if len({item.source_snapshot_id for item in self.source_snapshots}) != len(
            self.source_snapshots
        ):
            _invalid("source snapshot identifiers must be unique")
        if (
            self.patch.experiment_id != self.experiment_id
            or self.patch.candidate_id != self.candidate_id
        ):
            _cross_reference("patch does not belong to experiment candidate")
        if not self.commands:
            _invalid("provenance requires command evidence")
        _validate_timestamp(self.created_at, "created_at")


def provenance_hash(value: ExperimentProvenance) -> str:
    """Return a deterministic hash of the safe, metadata-only provenance payload."""
    serialized = provenance_to_dict(value)
    return canonical_hash(serialized)


def provenance_to_dict(value: ExperimentProvenance) -> dict[str, object]:
    serialized = to_dict(value)
    if not isinstance(serialized, dict):
        _invalid("provenance serialization must be an object")
    return cast(dict[str, object], serialized)


def provenance_from_dict(value: object) -> ExperimentProvenance:
    item = _mapping(
        value, {field.name for field in fields(ExperimentProvenance)}, "ExperimentProvenance"
    )
    snapshots = item["source_snapshots"]
    commands = item["commands"]
    if not isinstance(snapshots, list) or not isinstance(commands, list):
        _invalid("source_snapshots and commands must be lists")
    snapshot_items = cast(list[object], snapshots)
    command_items = cast(list[object], commands)
    return ExperimentProvenance(
        proposal_id=_string(item, "proposal_id"),
        experiment_id=_string(item, "experiment_id"),
        candidate_id=_string(item, "candidate_id"),
        user_input=_user_input_from_dict(item["user_input"]),
        source_snapshots=tuple(_source_snapshot_from_dict(entry) for entry in snapshot_items),
        patch=_patch_from_dict(item["patch"]),
        commands=tuple(_command_from_dict(entry) for entry in command_items),
        created_at=_timestamp(item["created_at"], "created_at"),
    )


def _user_input_from_dict(value: object) -> UserInputProvenance:
    item = _mapping(
        value, {field.name for field in fields(UserInputProvenance)}, "UserInputProvenance"
    )
    return UserInputProvenance(
        input_id=_string(item, "input_id"),
        proposal_id=_string(item, "proposal_id"),
        actor_id=_string(item, "actor_id"),
        normalized_input_hash=_string(item, "normalized_input_hash"),
        recorded_at=_timestamp(item["recorded_at"], "recorded_at"),
    )


def _source_snapshot_from_dict(value: object) -> SourceSnapshot:
    item = _mapping(value, {field.name for field in fields(SourceSnapshot)}, "SourceSnapshot")
    return SourceSnapshot(
        source_snapshot_id=_string(item, "source_snapshot_id"),
        source_kind=_string(item, "source_kind"),
        source_uri=_string(item, "source_uri"),
        revision=_string(item, "revision"),
        relative_path=_string(item, "relative_path"),
        content_sha256=_string(item, "content_sha256"),
        trust_level=_enum(SourceTrustLevel, item["trust_level"], "trust_level"),
        license_status=_enum(LicenseStatus, item["license_status"], "license_status"),
        captured_at=_timestamp(item["captured_at"], "captured_at"),
    )


def _patch_from_dict(value: object) -> PatchProvenance:
    item = _mapping(value, {field.name for field in fields(PatchProvenance)}, "PatchProvenance")
    return PatchProvenance(
        patch_id=_string(item, "patch_id"),
        experiment_id=_string(item, "experiment_id"),
        candidate_id=_string(item, "candidate_id"),
        base_revision=_string(item, "base_revision"),
        content_hash=_string(item, "content_hash"),
    )


def _command_from_dict(value: object) -> CommandProvenance:
    item = _mapping(value, {field.name for field in fields(CommandProvenance)}, "CommandProvenance")
    return CommandProvenance(
        command_id=_string(item, "command_id"),
        command_plan_hash=_string(item, "command_plan_hash"),
        argv_hash=_string(item, "argv_hash"),
        cwd_relative_path=_string(item, "cwd_relative_path"),
        category=_enum(CommandCategory, item["category"], "category"),
    )


def _mapping(value: object, expected: set[str], name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        _invalid(f"{name} must be an object")
    item = cast(Mapping[str, object], value)
    actual = set(item)
    if missing := expected - actual:
        raise ExperimentContractError(
            ExperimentContractErrorCode.MISSING_REQUIRED_FIELD,
            f"{name} missing {sorted(missing)!r}",
        )
    if extra := actual - expected:
        raise ExperimentContractError(
            ExperimentContractErrorCode.UNKNOWN_FIELD,
            f"{name} has unknown fields {sorted(extra)!r}",
        )
    return item


def _string(item: Mapping[str, object], name: str) -> str:
    value = item[name]
    if not isinstance(value, str):
        _invalid(f"{name} must be a string")
    return cast(str, value)


def _timestamp(value: object, name: str) -> datetime:
    if not isinstance(value, str):
        _invalid(f"{name} must be a timestamp")
    timestamp = cast(str, value)
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_TIMESTAMP, f"invalid {name}"
        ) from error
    _validate_timestamp(parsed, name)
    return parsed


def _enum[Enum: StrEnum](enum_type: type[Enum], value: object, name: str) -> Enum:
    if not isinstance(value, str):
        _invalid(f"{name} must be a string")
    try:
        return enum_type(cast(str, value))
    except ValueError as error:
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_ENUM_VALUE, f"invalid {name}"
        ) from error


def _validate_timestamp(value: datetime, name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_PROVENANCE, f"{name} must be timezone-aware"
        )


def _cross_reference(message: str) -> Never:
    raise ExperimentContractError(ExperimentContractErrorCode.INVALID_CROSS_REFERENCE, message)


def _invalid(message: str) -> Never:
    raise ExperimentContractError(ExperimentContractErrorCode.INVALID_PROVENANCE, message)
