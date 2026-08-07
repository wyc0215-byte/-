"""Bounded execution of resolved registry commands in isolated workspaces."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from .commands import ResolvedCommand
from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import (
    ArtifactKind,
    ArtifactReference,
    ExperimentRun,
    ExperimentRunStatus,
    ExperimentWorkspace,
)
from .path_policy import ExperimentPathPolicy
from .resource_limits import NetworkIsolationBackend, ProcessIsolationBackend


@dataclass
class CancellationToken:
    """A narrow cancellation boundary shared with the executor."""

    _cancelled: bool = False

    def cancel(self) -> None:
        self._cancelled = True

    @property
    def cancelled(self) -> bool:
        return self._cancelled


@dataclass
class _CapturedStream:
    observed_bytes: int = 0
    stored: bytearray = dataclass_field(default_factory=bytearray)
    truncated: bool = False

    def add(self, payload: bytes, *, stream_limit: int, aggregate: _OutputBudget) -> None:
        self.observed_bytes += len(payload)
        available = min(stream_limit - len(self.stored), aggregate.remaining)
        if available > 0:
            self.stored.extend(payload[:available])
            aggregate.remaining -= available
        if len(payload) > max(available, 0):
            self.truncated = True


@dataclass
class _OutputBudget:
    remaining: int


class CommandExecutor:
    """Runs only resolved commands after a hard network-isolation preflight."""

    def __init__(
        self,
        path_policy: ExperimentPathPolicy,
        artifact_root: Path,
        network_isolation: NetworkIsolationBackend,
        process_isolation: ProcessIsolationBackend,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._policy = path_policy
        self._artifact_root = artifact_root.resolve(strict=False)
        if _overlaps(self._artifact_root, path_policy.experiment_root) or _overlaps(
            self._artifact_root, path_policy.main_worktree_root
        ):
            _raise(
                ExperimentContractErrorCode.COMMAND_ARTIFACT_FAILED, "artifact root overlaps source"
            )
        self._network = network_isolation
        self._process = process_isolation
        self._clock = clock or (lambda: datetime.now(UTC))

    def execute(
        self,
        resolved: ResolvedCommand,
        workspace: ExperimentWorkspace,
        cancellation: CancellationToken,
    ) -> tuple[ExperimentRun, tuple[ArtifactReference, ...]]:
        started = self._clock()
        run_id = uuid4().hex
        try:
            cwd = self._policy.resolve_command_cwd(workspace, resolved.cwd_relative_path)
            lease = self._network.prepare(
                experiment_id=workspace.experiment_id,
                candidate_id=workspace.candidate_id,
            )
            if not lease.enforced:
                _raise(
                    ExperimentContractErrorCode.COMMAND_NETWORK_ISOLATION_UNAVAILABLE,
                    "network isolation is not enforced",
                )
        except ExperimentContractError as error:
            return self._failed_before_start(
                run_id, workspace, resolved, started, error.reason_code.value
            )
        if cancellation.cancelled:
            return self._cancelled_before_start(
                run_id, workspace, resolved, started, lease.evidence_id
            )

        try:
            process = subprocess.Popen(
                [str(resolved.spec.executable), *resolved.argv],
                cwd=cwd,
                env=self._environment(run_id),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
            )
            self._process.attach(process.pid)
        except (OSError, ExperimentContractError) as error:
            return self._failed_before_start(
                run_id,
                workspace,
                resolved,
                started,
                _reason(error, ExperimentContractErrorCode.COMMAND_START_FAILED),
            )

        stdout = _CapturedStream()
        stderr = _CapturedStream()
        budget = _OutputBudget(resolved.max_output_bytes)
        readers = self._start_readers(process, stdout, stderr, budget, resolved.max_output_bytes)
        status = ExperimentRunStatus.FAILED
        cancel_requested = False
        deadline = time.monotonic() + resolved.timeout_ms / 1000
        try:
            while process.poll() is None:
                if cancellation.cancelled:
                    cancel_requested = True
                    status = ExperimentRunStatus.CANCELLED
                    self._terminate(process)
                    break
                if time.monotonic() >= deadline:
                    status = ExperimentRunStatus.TIMED_OUT
                    self._terminate(process)
                    break
                time.sleep(0.01)
            process.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            status = ExperimentRunStatus.FAILED
        finally:
            for reader in readers:
                reader.join(timeout=5)
        if process.returncode == 0 and status is ExperimentRunStatus.FAILED:
            status = ExperimentRunStatus.PASSED
        if stdout.truncated or stderr.truncated:
            if status is ExperimentRunStatus.PASSED:
                status = ExperimentRunStatus.FAILED
        artifacts = self._write_artifacts(run_id, workspace, stdout, stderr)
        finished = self._clock()
        run = ExperimentRun(
            run_id=run_id,
            experiment_id=workspace.experiment_id,
            candidate_id=workspace.candidate_id,
            command=resolved.evidence,
            started_at=started,
            finished_at=finished,
            timeout_ms=resolved.timeout_ms,
            cancel_requested=cancel_requested,
            exit_code=process.returncode,
            stdout_artifact_id=artifacts[0].artifact_id,
            stderr_artifact_id=artifacts[1].artifact_id,
            output_truncated=stdout.truncated or stderr.truncated,
            resource_usage={
                "network_isolation_evidence": lease.evidence_id,
                "network_profile_hash": lease.profile_hash,
                "stdout_observed_bytes": stdout.observed_bytes,
                "stderr_observed_bytes": stderr.observed_bytes,
                "stdout_stored_bytes": len(stdout.stored),
                "stderr_stored_bytes": len(stderr.stored),
            },
            status=status,
        )
        return run, artifacts

    def _failed_before_start(
        self,
        run_id: str,
        workspace: ExperimentWorkspace,
        resolved: ResolvedCommand,
        started: datetime,
        reason_code: str,
    ) -> tuple[ExperimentRun, tuple[ArtifactReference, ...]]:
        return (
            ExperimentRun(
                run_id,
                workspace.experiment_id,
                workspace.candidate_id,
                resolved.evidence,
                started,
                self._clock(),
                resolved.timeout_ms,
                False,
                None,
                None,
                None,
                False,
                {"reason_code": reason_code, "process_started": False},
                ExperimentRunStatus.FAILED,
            ),
            (),
        )

    def _cancelled_before_start(
        self,
        run_id: str,
        workspace: ExperimentWorkspace,
        resolved: ResolvedCommand,
        started: datetime,
        evidence_id: str,
    ) -> tuple[ExperimentRun, tuple[ArtifactReference, ...]]:
        return (
            ExperimentRun(
                run_id,
                workspace.experiment_id,
                workspace.candidate_id,
                resolved.evidence,
                started,
                self._clock(),
                resolved.timeout_ms,
                True,
                None,
                None,
                None,
                False,
                {"network_isolation_evidence": evidence_id, "process_started": False},
                ExperimentRunStatus.CANCELLED,
            ),
            (),
        )

    def _start_readers(
        self,
        process: subprocess.Popen[bytes],
        stdout: _CapturedStream,
        stderr: _CapturedStream,
        budget: _OutputBudget,
        stream_limit: int,
    ) -> tuple[threading.Thread, threading.Thread]:
        assert process.stdout is not None and process.stderr is not None
        lock = threading.Lock()

        def drain(pipe: BinaryIO, stream: _CapturedStream) -> None:
            while chunk := pipe.read(8192):
                with lock:
                    stream.add(chunk, stream_limit=stream_limit, aggregate=budget)

        threads = (
            threading.Thread(target=drain, args=(process.stdout, stdout), daemon=True),  # type: ignore[arg-type]
            threading.Thread(target=drain, args=(process.stderr, stderr), daemon=True),  # type: ignore[arg-type]
        )
        for thread in threads:
            thread.start()
        return threads

    def _terminate(self, process: subprocess.Popen[bytes]) -> None:
        if not self._process.terminate_tree(process.pid):
            _raise(
                ExperimentContractErrorCode.COMMAND_TERMINATION_FAILED,
                "process tree termination failed",
            )

    def _write_artifacts(
        self,
        run_id: str,
        workspace: ExperimentWorkspace,
        stdout: _CapturedStream,
        stderr: _CapturedStream,
    ) -> tuple[ArtifactReference, ArtifactReference]:
        self._artifact_root.mkdir(parents=True, exist_ok=True)
        run_root = self._artifact_root / run_id
        run_root.mkdir()
        return (
            self._write_artifact(
                run_root, "stdout", ArtifactKind.STDOUT, stdout.stored, workspace, run_id
            ),
            self._write_artifact(
                run_root, "stderr", ArtifactKind.STDERR, stderr.stored, workspace, run_id
            ),
        )

    def _write_artifact(
        self,
        run_root: Path,
        name: str,
        kind: ArtifactKind,
        payload: bytearray,
        workspace: ExperimentWorkspace,
        run_id: str,
    ) -> ArtifactReference:
        path = run_root / f"{name}.log"
        path.write_bytes(payload)
        raw = bytes(payload)
        return ArtifactReference(
            artifact_id=f"{run_id}-{name}",
            kind=kind,
            uri=path.relative_to(self._artifact_root).as_posix(),
            media_type="text/plain",
            size_bytes=len(raw),
            sha256=sha256(raw).hexdigest(),
            producer="command_executor",
            experiment_id=workspace.experiment_id,
            candidate_id=workspace.candidate_id,
            retention="experiment",
            created_at=self._clock(),
        )

    @staticmethod
    def _environment(run_id: str) -> dict[str, str]:
        environment: dict[str, str] = {"LC_ALL": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
        for name in ("SystemRoot", "WINDIR"):
            if value := os.environ.get(name):
                environment[name] = value
        temporary = str(Path(os.environ.get("TEMP", os.getcwd())) / f"experiment-{run_id}")
        environment.update(
            {"TEMP": temporary, "TMP": temporary, "HOME": temporary, "USERPROFILE": temporary}
        )
        return environment


def _reason(error: OSError | ExperimentContractError, fallback: ExperimentContractErrorCode) -> str:
    if isinstance(error, ExperimentContractError):
        return error.reason_code.value
    return fallback.value


def _overlaps(left: Path, right: Path) -> bool:
    try:
        left.relative_to(right)
        return True
    except ValueError:
        try:
            right.relative_to(left)
            return True
        except ValueError:
            return False


def _raise(code: ExperimentContractErrorCode, message: str) -> None:
    raise ExperimentContractError(code, message)
