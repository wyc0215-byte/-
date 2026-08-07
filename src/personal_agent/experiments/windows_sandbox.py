"""Fail-closed client boundary for a verified native Windows sandbox broker."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .sandbox_preflight import WindowsSandboxCapabilities, WindowsSandboxPreflight
from .sandbox_protocol import (
    PROTOCOL_VERSION,
    SandboxEvidence,
    SandboxLaunchRequest,
    SandboxPreflightEvidence,
)


class SandboxBroker(Protocol):
    """Minimal broker transport; production transport must use authenticated IPC."""

    def preflight(self) -> SandboxPreflightEvidence: ...

    def launch(self, request: SandboxLaunchRequest) -> SandboxEvidence: ...


@dataclass(frozen=True)
class BrokerConfiguration:
    endpoint: str
    protocol_version: str
    binary_sha256: str
    policy_version: str
    require_signed: bool = True

    def __post_init__(self) -> None:
        if self.protocol_version != PROTOCOL_VERSION:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "unsupported broker protocol",
            )
        if len(self.binary_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in self.binary_sha256
        ):
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_HASH,
                "broker binary hash is invalid",
            )
        if not self.endpoint or not self.policy_version:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "broker endpoint and policy version are required",
            )


class UnavailableSandboxBroker:
    """Explicit disabled transport; it can never launch a child process."""

    def preflight(self) -> SandboxPreflightEvidence:
        return SandboxPreflightEvidence(
            PROTOCOL_VERSION,
            "disabled",
            "0" * 64,
            "0" * 64,
            False,
            False,
            False,
            False,
            False,
        )

    def launch(self, request: SandboxLaunchRequest) -> SandboxEvidence:
        del request
        raise ExperimentContractError(
            ExperimentContractErrorCode.WINDOWS_SANDBOX_UNAVAILABLE,
            "native Windows sandbox broker is unavailable",
        )


class WindowsSandbox:
    """Broker-backed launcher; no direct process fallback is provided."""

    def __init__(
        self,
        roots: tuple[Path, ...],
        *,
        broker: SandboxBroker | None = None,
        configuration: BrokerConfiguration | None = None,
    ) -> None:
        self._preflight = WindowsSandboxPreflight(roots)
        self._broker = broker or UnavailableSandboxBroker()
        self._configuration = configuration

    def check(self) -> WindowsSandboxCapabilities:
        local = self._preflight.check()
        if not local.supported:
            return local
        if self._configuration is None:
            return WindowsSandboxCapabilities(
                False, False, False, False, "sandbox_broker_not_configured"
            )
        try:
            evidence = self._broker.preflight()
        except (OSError, ExperimentContractError):
            return WindowsSandboxCapabilities(
                False, False, False, False, "sandbox_broker_unreachable"
            )
        if not evidence.supported:
            return WindowsSandboxCapabilities(
                False,
                evidence.job_verified,
                evidence.identity_verified,
                evidence.acl_verified,
                "sandbox_broker_preflight_failed",
            )
        return WindowsSandboxCapabilities(True, True, True, True, None)

    def require_ready(self) -> WindowsSandboxCapabilities:
        capabilities = self.check()
        if not capabilities.supported:
            raise ExperimentContractError(
                ExperimentContractErrorCode.WINDOWS_SANDBOX_UNAVAILABLE,
                capabilities.reason_code or "Windows sandbox is unavailable",
            )
        return capabilities

    def launch(self, request: SandboxLaunchRequest) -> SandboxEvidence:
        self.require_ready()
        evidence = self._broker.launch(request)
        if evidence.request_hash != request.request_hash:
            raise ExperimentContractError(
                ExperimentContractErrorCode.PROCESS_CONTAINMENT_UNVERIFIED,
                "sandbox evidence request binding mismatch",
            )
        if evidence.policy_snapshot_hash != request.policy_snapshot_hash:
            raise ExperimentContractError(
                ExperimentContractErrorCode.PROCESS_CONTAINMENT_UNVERIFIED,
                "sandbox evidence policy binding mismatch",
            )
        return evidence

    def launch_forbidden_without_verified_backend(self) -> None:
        """Compatibility guard for callers that do not yet have a launch request."""
        raise ExperimentContractError(
            ExperimentContractErrorCode.WINDOWS_SANDBOX_UNAVAILABLE,
            "launch requires a verified native broker request",
        )


def broker_binary_hash(path: Path) -> str:
    """Return a content hash for configuration-time broker pinning."""
    if sys.platform != "win32":
        raise ExperimentContractError(
            ExperimentContractErrorCode.WINDOWS_SANDBOX_UNAVAILABLE,
            "native broker is Windows-only",
        )
    if path.is_symlink() or not path.is_file():
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_SCHEMA,
            "broker binary must be a regular file",
        )
    return sha256(path.read_bytes()).hexdigest()


def serialize_preflight(evidence: SandboxPreflightEvidence) -> str:
    """Serialize only bounded, non-secret preflight evidence."""
    return json.dumps(
        {
            "protocol_version": evidence.protocol_version,
            "broker_version": evidence.broker_version,
            "broker_binary_hash": evidence.broker_binary_hash,
            "policy_snapshot_hash": evidence.policy_snapshot_hash,
            "identity_verified": evidence.identity_verified,
            "job_verified": evidence.job_verified,
            "acl_verified": evidence.acl_verified,
            "network_verified": evidence.network_verified,
            "roots_verified": evidence.roots_verified,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
