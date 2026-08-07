"""Interfaces for verifiable network and process isolation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .errors import ExperimentContractError, ExperimentContractErrorCode


@dataclass(frozen=True)
class NetworkIsolationLease:
    evidence_id: str
    profile_hash: str
    enforced: bool


class NetworkIsolationBackend(Protocol):
    def prepare(self, *, experiment_id: str, candidate_id: str) -> NetworkIsolationLease: ...


class ProcessIsolationBackend(Protocol):
    def attach(self, pid: int) -> None: ...

    def terminate_tree(self, pid: int) -> bool: ...


class FailClosedNetworkIsolation:
    """Default production backend: commands never run without real OS enforcement."""

    def prepare(self, *, experiment_id: str, candidate_id: str) -> NetworkIsolationLease:
        raise ExperimentContractError(
            ExperimentContractErrorCode.COMMAND_NETWORK_ISOLATION_UNAVAILABLE,
            "no verified network isolation backend is configured",
        )


class FakeNetworkIsolation:
    """Test-only backend representing a verified external network sandbox."""

    def __init__(self, evidence_id: str = "test-network-isolation") -> None:
        self._evidence_id = evidence_id

    def prepare(self, *, experiment_id: str, candidate_id: str) -> NetworkIsolationLease:
        return NetworkIsolationLease(self._evidence_id, "0" * 64, True)


class DirectProcessIsolation:
    """Test-only process isolation; production must inject a Job Object equivalent."""

    def attach(self, pid: int) -> None:
        return None

    def terminate_tree(self, pid: int) -> bool:
        return False
