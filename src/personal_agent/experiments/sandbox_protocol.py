"""Versioned, non-secret contracts for a native Windows sandbox broker."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import canonical_hash, validate_identifier, validate_relative_project_path

PROTOCOL_VERSION = "1.0.0"


@dataclass(frozen=True)
class SandboxLimits:
    timeout_ms: int
    max_output_bytes: int
    max_disk_bytes: int
    max_processes: int
    max_memory_bytes: int

    def __post_init__(self) -> None:
        for name in (
            "timeout_ms",
            "max_output_bytes",
            "max_disk_bytes",
            "max_processes",
            "max_memory_bytes",
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or value <= 0:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.INVALID_BUDGET,
                    f"{name} must be positive",
                )


@dataclass(frozen=True)
class SandboxLaunchRequest:
    protocol_version: str
    run_id: str
    experiment_id: str
    candidate_id: str
    executable: str
    argv: tuple[str, ...]
    cwd_relative_path: str
    workspace_relative_path: str
    temp_relative_path: str
    artifact_label: str
    command_plan_hash: str
    registry_snapshot_hash: str
    policy_snapshot_hash: str
    launch_nonce_hash: str
    limits: SandboxLimits
    environment: Mapping[str, str]

    def __post_init__(self) -> None:
        if self.protocol_version != PROTOCOL_VERSION:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "unsupported sandbox protocol",
            )
        for name in (
            "run_id",
            "experiment_id",
            "candidate_id",
            "executable",
            "artifact_label",
        ):
            validate_identifier(getattr(self, name), name)
        for name in (
            "cwd_relative_path",
            "workspace_relative_path",
            "temp_relative_path",
        ):
            validate_relative_project_path(getattr(self, name), name)
        for name in (
            "command_plan_hash",
            "registry_snapshot_hash",
            "policy_snapshot_hash",
            "launch_nonce_hash",
        ):
            value = getattr(self, name)
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ExperimentContractError(
                    ExperimentContractErrorCode.INVALID_HASH,
                    f"{name} must be a lowercase SHA-256 hash",
                )
        if not self.argv:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "argv must not be empty",
            )
        if any("\x00" in value for value in (*self.argv, *self.environment.values())):
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "sandbox request contains NUL",
            )
        if any(key.casefold() in _FORBIDDEN_ENVIRONMENT for key in self.environment):
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "sandbox environment contains a forbidden variable",
            )

    @property
    def request_hash(self) -> str:
        return canonical_hash(
            {
                "protocol_version": self.protocol_version,
                "run_id": self.run_id,
                "experiment_id": self.experiment_id,
                "candidate_id": self.candidate_id,
                "executable": self.executable,
                "argv": list(self.argv),
                "cwd_relative_path": self.cwd_relative_path,
                "workspace_relative_path": self.workspace_relative_path,
                "temp_relative_path": self.temp_relative_path,
                "artifact_label": self.artifact_label,
                "command_plan_hash": self.command_plan_hash,
                "registry_snapshot_hash": self.registry_snapshot_hash,
                "policy_snapshot_hash": self.policy_snapshot_hash,
                "launch_nonce_hash": self.launch_nonce_hash,
                "limits": self.limits.__dict__,
                "environment": dict(sorted(self.environment.items())),
            }
        )


@dataclass(frozen=True)
class SandboxEvidence:
    broker_version: str
    protocol_version: str
    request_hash: str
    policy_snapshot_hash: str
    identity_evidence_hash: str
    job_evidence_hash: str
    acl_evidence_hash: str
    network_evidence_hash: str
    cleanup_evidence_hash: str | None
    enforced: bool
    active_processes: int

    def __post_init__(self) -> None:
        for name in ("broker_version", "protocol_version"):
            validate_identifier(getattr(self, name), name)
        for name in (
            "request_hash",
            "policy_snapshot_hash",
            "identity_evidence_hash",
            "job_evidence_hash",
            "acl_evidence_hash",
            "network_evidence_hash",
        ):
            _validate_hash(getattr(self, name), name)
        if self.cleanup_evidence_hash is not None:
            _validate_hash(self.cleanup_evidence_hash, "cleanup_evidence_hash")
        if self.active_processes < 0:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "active_processes must be non-negative",
            )
        if self.protocol_version != PROTOCOL_VERSION or not self.enforced:
            raise ExperimentContractError(
                ExperimentContractErrorCode.PROCESS_CONTAINMENT_UNVERIFIED,
                "sandbox enforcement evidence is incomplete",
            )


@dataclass(frozen=True)
class SandboxPreflightEvidence:
    protocol_version: str
    broker_version: str
    broker_binary_hash: str
    policy_snapshot_hash: str
    identity_verified: bool
    job_verified: bool
    acl_verified: bool
    network_verified: bool
    roots_verified: bool

    @property
    def supported(self) -> bool:
        return all(
            (
                self.protocol_version == PROTOCOL_VERSION,
                bool(self.broker_version),
                _is_hash(self.broker_binary_hash),
                _is_hash(self.policy_snapshot_hash),
                self.identity_verified,
                self.job_verified,
                self.acl_verified,
                self.network_verified,
                self.roots_verified,
            )
        )


_FORBIDDEN_ENVIRONMENT = frozenset(
    {
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
        "pip_index_url",
        "pip_extra_index_url",
        "npm_config_registry",
        "git_askpass",
        "ssh_auth_sock",
    }
)


def _is_hash(value: str) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        char in "0123456789abcdef" for char in value
    )


def _validate_hash(value: str, name: str) -> None:
    if not _is_hash(value):
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_HASH,
            f"{name} must be a lowercase SHA-256 hash",
        )


def launch_nonce_hash(nonce: str) -> str:
    if not nonce or "\x00" in nonce:
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_SCHEMA,
            "launch nonce is invalid",
        )
    return sha256(nonce.encode()).hexdigest()
