"""Fail-closed prerequisite checks for the dedicated Windows sandbox runner."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import ExperimentContractError, ExperimentContractErrorCode


@dataclass(frozen=True)
class WindowsSandboxCapabilities:
    supported: bool
    job_object_available: bool
    appcontainer_available: bool
    acl_enforcement_available: bool
    reason_code: str | None = None


class WindowsSandboxPreflight:
    """Refuses launch until a runner has a verifiable sandbox implementation."""

    def __init__(self, roots: tuple[Path, ...]) -> None:
        self._roots = tuple(root.resolve(strict=False) for root in roots)

    def check(self) -> WindowsSandboxCapabilities:
        if sys.platform != "win32":
            return WindowsSandboxCapabilities(
                False, False, False, False, "windows_sandbox_unsupported"
            )
        # The dedicated runner must supply a production AppContainer/Job Object adapter.
        return WindowsSandboxCapabilities(
            False,
            False,
            False,
            False,
            "windows_sandbox_principal_unavailable",
        )

    def require(self) -> WindowsSandboxCapabilities:
        capabilities = self.check()
        if not capabilities.supported:
            raise ExperimentContractError(
                ExperimentContractErrorCode.WINDOWS_SANDBOX_UNAVAILABLE,
                capabilities.reason_code or "Windows sandbox is unavailable",
            )
        return capabilities
