"""Clean-commit directory snapshots and lease-backed workspace lifecycle."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .locks import InMemoryWorkspaceLocks, WorkspaceLockLease
from .models import (
    ArtifactKind,
    ArtifactReference,
    ExperimentBudget,
    ExperimentWorkspace,
    ExperimentWorkspaceStatus,
    WorkspaceBackend,
    WorkspaceCleanupPolicy,
    validate_relative_project_path,
)


@dataclass
class _Record:
    workspace: ExperimentWorkspace
    source_root: Path
    lease: WorkspaceLockLease | None
    active: bool
    retention_until: datetime | None = None


class WorkspaceLease:
    """Non-serializable exclusive authority for an active workspace."""

    def __init__(
        self, manager: WorkspaceManager, workspace_id: str, lock: WorkspaceLockLease
    ) -> None:
        self._manager = manager
        self._workspace_id = workspace_id
        self._lock = lock
        self._released = False

    @property
    def workspace(self) -> ExperimentWorkspace:
        return self._manager._record(self._workspace_id).workspace

    @property
    def temp_root(self) -> Path:
        return self._manager._temp_root / self._workspace_id

    def assert_held(self) -> None:
        if self._released or not self._manager._record(self._workspace_id).active:
            raise ExperimentContractError(
                ExperimentContractErrorCode.WORKSPACE_LEASE_INVALID, "workspace lease is inactive"
            )

    def release(self) -> None:
        if not self._released:
            self._manager._release(self._workspace_id, self._lock)
            self._released = True

    def __enter__(self) -> WorkspaceLease:
        self.assert_held()
        return self

    def __exit__(self, *_: object) -> None:
        self.release()


class WorkspaceManager:
    """Creates directory snapshots only from a clean, immutable Git commit."""

    def __init__(
        self,
        *,
        main_worktree_root: Path,
        experiment_root: Path,
        artifact_root: Path,
        temp_root: Path,
        locks: InMemoryWorkspaceLocks | None = None,
    ) -> None:
        self._main_root = main_worktree_root.resolve(strict=True)
        self._experiment_root = experiment_root.resolve(strict=True)
        self._artifact_root = artifact_root.resolve(strict=False)
        self._temp_root = temp_root.resolve(strict=False)
        if any(
            _overlaps(self._main_root, root)
            for root in (self._experiment_root, self._artifact_root, self._temp_root)
        ):
            _raise(
                ExperimentContractErrorCode.WORKSPACE_ROOT_INVALID, "managed roots overlap source"
            )
        self._locks = locks or InMemoryWorkspaceLocks()
        self._records: dict[str, _Record] = {}

    def create(
        self,
        *,
        experiment_id: str,
        candidate_id: str,
        owner: str,
        requested_revision: str,
        cleanup_policy: WorkspaceCleanupPolicy,
        budget: ExperimentBudget,
        backend: WorkspaceBackend = WorkspaceBackend.DIRECTORY_SNAPSHOT,
    ) -> WorkspaceLease:
        if backend is not WorkspaceBackend.DIRECTORY_SNAPSHOT:
            _raise(ExperimentContractErrorCode.WORKSPACE_BACKEND_DISABLED, "backend is disabled")
        source_lock = self._locks.acquire(
            f"source:{sha256(str(self._main_root).encode()).hexdigest()}"
        )
        staging: Path | None = None
        try:
            commit, head, status = self._verify_source(requested_revision)
            workspace_id = uuid4().hex
            allocation = f"w-{workspace_id[:16]}"
            active_path = self._experiment_root / allocation
            staging = self._experiment_root / f".{allocation}.{uuid4().hex}.staging"
            if active_path.exists() or staging.exists():
                _raise(
                    ExperimentContractErrorCode.WORKSPACE_PATH_COLLISION, "workspace path exists"
                )
            self._materialize_archive(commit, staging, budget.max_disk_bytes)
            if self._source_changed(head, status):
                self._safe_remove(staging)
                _raise(
                    ExperimentContractErrorCode.WORKSPACE_SOURCE_CHANGED,
                    "source changed during materialization",
                )
            os.replace(staging, active_path)
            workspace = ExperimentWorkspace(
                workspace_id=workspace_id,
                experiment_id=experiment_id,
                candidate_id=candidate_id,
                source_revision=commit,
                relative_path=allocation,
                backend=backend,
                owner=owner,
                lifecycle_status=ExperimentWorkspaceStatus.ACTIVE,
                cleanup_policy=cleanup_policy,
                created_at=datetime.now(UTC),
            )
            lease_lock = self._locks.acquire(f"workspace:{workspace_id}")
            self._records[workspace_id] = _Record(workspace, self._main_root, lease_lock, True)
            self._temp_root.joinpath(workspace_id).mkdir(parents=True, exist_ok=False)
            return WorkspaceLease(self, workspace_id, lease_lock)
        except Exception:
            if staging is not None and staging.exists():
                self._safe_remove(staging)
            raise
        finally:
            self._locks.release(source_lock)

    def acquire(self, workspace_id: str, *, allow_retained: bool = False) -> WorkspaceLease:
        record = self._record(workspace_id)
        allowed_statuses = {ExperimentWorkspaceStatus.ACTIVE}
        if allow_retained:
            allowed_statuses.add(ExperimentWorkspaceStatus.RETAINED)
        if record.workspace.lifecycle_status not in allowed_statuses or record.lease is not None:
            _raise(ExperimentContractErrorCode.WORKSPACE_LOCK_CONTENDED, "workspace is unavailable")
        lease = self._locks.acquire(f"workspace:{workspace_id}")
        record.lease = lease
        record.active = True
        return WorkspaceLease(self, workspace_id, lease)

    def retain(self, lease: WorkspaceLease, *, until: datetime) -> ArtifactReference:
        lease.assert_held()
        record = self._record(lease.workspace.workspace_id)
        if until <= datetime.now(UTC):
            _raise(
                ExperimentContractErrorCode.WORKSPACE_RETENTION_FAILED, "retention must be future"
            )
        manifest = {
            "workspace_id": record.workspace.workspace_id,
            "experiment_id": record.workspace.experiment_id,
            "candidate_id": record.workspace.candidate_id,
            "backend": record.workspace.backend.value,
            "source_revision": record.workspace.source_revision,
            "relative_path": record.workspace.relative_path,
            "retained_until": until.isoformat(),
        }
        payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        destination = (
            self._artifact_root
            / record.workspace.workspace_id
            / "workspace-retention-manifest.json"
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
        record.workspace = ExperimentWorkspace(
            **{
                **record.workspace.__dict__,
                "lifecycle_status": ExperimentWorkspaceStatus.RETAINED,
                "retained_at": datetime.now(UTC),
            }
        )
        record.retention_until = until
        record.active = False
        lease.release()
        return ArtifactReference(
            artifact_id=f"{record.workspace.workspace_id}-retention",
            kind=ArtifactKind.WORKSPACE_SNAPSHOT,
            uri=destination.relative_to(self._artifact_root).as_posix(),
            media_type="application/json",
            size_bytes=len(payload),
            sha256=sha256(payload).hexdigest(),
            producer="workspace_manager",
            experiment_id=record.workspace.experiment_id,
            candidate_id=record.workspace.candidate_id,
            retention="until_expiry",
            created_at=datetime.now(UTC),
        )

    def cleanup(self, lease: WorkspaceLease) -> ExperimentWorkspace:
        lease.assert_held()
        record = self._record(lease.workspace.workspace_id)
        path = self._workspace_path(record.workspace)
        try:
            self._safe_remove(path)
            temp = self._temp_root / record.workspace.workspace_id
            if temp.exists():
                self._safe_remove(temp, root=self._temp_root)
            record.workspace = ExperimentWorkspace(
                **{
                    **record.workspace.__dict__,
                    "lifecycle_status": ExperimentWorkspaceStatus.CLEANED,
                }
            )
            record.active = False
            lease.release()
            return record.workspace
        except OSError as error:
            record.workspace = ExperimentWorkspace(
                **{
                    **record.workspace.__dict__,
                    "lifecycle_status": ExperimentWorkspaceStatus.CLEANUP_FAILED,
                }
            )
            raise ExperimentContractError(
                ExperimentContractErrorCode.WORKSPACE_CLEANUP_FAILED, "workspace cleanup failed"
            ) from error

    def reclaim_expired(self, *, now: datetime) -> tuple[str, ...]:
        reclaimed: list[str] = []
        for workspace_id, record in tuple(self._records.items()):
            if record.workspace.lifecycle_status is not ExperimentWorkspaceStatus.RETAINED:
                continue
            if record.retention_until is None or record.retention_until > now:
                continue
            lease = self.acquire(workspace_id, allow_retained=True)
            self.cleanup(lease)
            reclaimed.append(workspace_id)
        return tuple(reclaimed)

    def _record(self, workspace_id: str) -> _Record:
        try:
            return self._records[workspace_id]
        except KeyError as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.WORKSPACE_LEASE_INVALID, "workspace is not registered"
            ) from error

    def _release(self, workspace_id: str, lease: WorkspaceLockLease) -> None:
        record = self._record(workspace_id)
        if record.lease != lease:
            _raise(
                ExperimentContractErrorCode.WORKSPACE_LEASE_INVALID,
                "workspace lease does not match",
            )
        self._locks.release(lease)
        record.lease = None

    def _verify_source(self, revision: str) -> tuple[str, str, str]:
        root = self._git("rev-parse", "--show-toplevel").strip()
        if Path(root).resolve() != self._main_root:
            _raise(
                ExperimentContractErrorCode.WORKSPACE_SOURCE_ROOT_MISMATCH, "source root differs"
            )
        status = self._git("status", "--porcelain=v1", "--untracked-files=all")
        if status:
            _raise(ExperimentContractErrorCode.WORKSPACE_SOURCE_DIRTY, "source must be clean")
        try:
            commit = self._git("rev-parse", "--verify", f"{revision}^{{commit}}").strip()
        except ExperimentContractError as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.WORKSPACE_REVISION_INVALID, "revision is not a commit"
            ) from error
        return commit, self._git("rev-parse", "HEAD").strip(), status

    def _source_changed(self, head: str, status: str) -> bool:
        return (
            self._git("rev-parse", "HEAD").strip() != head
            or self._git("status", "--porcelain=v1", "--untracked-files=all") != status
        )

    def _git(self, *arguments: str) -> str:
        try:
            result = subprocess.run(
                ["git", "-C", str(self._main_root), *arguments],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "SystemRoot": os.environ.get("SystemRoot", ""),
                },
                text=True,
            )
        except (OSError, subprocess.CalledProcessError) as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.WORKSPACE_SOURCE_NOT_GIT, "source Git query failed"
            ) from error
        return result.stdout

    def _materialize_archive(self, commit: str, staging: Path, max_bytes: int) -> None:
        try:
            result = subprocess.run(
                ["git", "-C", str(self._main_root), "archive", "--format=tar", commit],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "SystemRoot": os.environ.get("SystemRoot", ""),
                },
            )
        except (OSError, subprocess.CalledProcessError) as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.WORKSPACE_ARCHIVE_INVALID, "archive creation failed"
            ) from error
        staging.mkdir()
        total = 0
        seen: set[str] = set()
        with tarfile.open(fileobj=io.BytesIO(result.stdout), mode="r:") as archive:
            for member in archive:
                path = validate_relative_project_path(member.name, "archive path")
                if path in seen or path == ".git" or path.startswith(".git/"):
                    _raise(
                        ExperimentContractErrorCode.WORKSPACE_GIT_METADATA_FORBIDDEN,
                        "unsafe archive entry",
                    )
                seen.add(path)
                target = staging / path
                _require_within(target.resolve(strict=False), staging)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=False)
                    continue
                if not member.isreg() or member.size < 0:
                    _raise(
                        ExperimentContractErrorCode.WORKSPACE_ARCHIVE_INVALID,
                        "archive entry type forbidden",
                    )
                total += member.size
                if total > max_bytes:
                    _raise(
                        ExperimentContractErrorCode.WORKSPACE_ARCHIVE_LIMIT_EXCEEDED,
                        "snapshot exceeds disk budget",
                    )
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    _raise(
                        ExperimentContractErrorCode.WORKSPACE_ARCHIVE_INVALID,
                        "archive file missing",
                    )
                assert source is not None
                temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
                with temporary.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
                os.replace(temporary, target)

    def _workspace_path(self, workspace: ExperimentWorkspace) -> Path:
        path = self._experiment_root / workspace.relative_path
        _require_within(path.resolve(strict=False), self._experiment_root)
        return path

    def _safe_remove(self, path: Path, *, root: Path | None = None) -> None:
        controlled_root = root or self._experiment_root
        _require_within(path.resolve(strict=False), controlled_root)
        if path == controlled_root or path.is_symlink():
            _raise(ExperimentContractErrorCode.WORKSPACE_CLEANUP_FORBIDDEN, "unsafe cleanup target")
        shutil.rmtree(path)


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


def _require_within(path: Path, root: Path) -> None:
    try:
        path.relative_to(root)
    except ValueError as error:
        raise ExperimentContractError(
            ExperimentContractErrorCode.WORKSPACE_ROOT_INVALID, "path is outside managed root"
        ) from error


def _raise(code: ExperimentContractErrorCode, message: str) -> None:
    raise ExperimentContractError(code, message)
