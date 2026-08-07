"""Exclusive, manager-owned locks for workspace lifecycle operations."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
from uuid import uuid4

from .errors import ExperimentContractError, ExperimentContractErrorCode


@dataclass(frozen=True)
class WorkspaceLockLease:
    key: str
    token: str


class InMemoryWorkspaceLocks:
    """Deterministic process-local locking; production persistence remains a future adapter."""

    def __init__(self) -> None:
        self._guard = Lock()
        self._held: dict[str, str] = {}

    def acquire(self, key: str) -> WorkspaceLockLease:
        with self._guard:
            if key in self._held:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.WORKSPACE_LOCK_CONTENDED, "workspace lock is held"
                )
            token = uuid4().hex
            self._held[key] = token
            return WorkspaceLockLease(key, token)

    def release(self, lease: WorkspaceLockLease) -> None:
        with self._guard:
            if self._held.get(lease.key) != lease.token:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.WORKSPACE_LEASE_INVALID, "lock lease is invalid"
                )
            del self._held[lease.key]
