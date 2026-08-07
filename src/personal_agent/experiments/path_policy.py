"""Trusted filesystem policy for isolated experiment patches."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import (
    ExperimentWorkspace,
    PatchChangeKind,
    PatchFileChange,
    WorkspacePatch,
    canonical_hash,
    validate_relative_project_path,
)

_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


@dataclass(frozen=True)
class ExperimentPathPolicy:
    """Trusted, filesystem-aware authorization boundary for a candidate workspace."""

    experiment_root: Path
    main_worktree_root: Path
    scope_paths: tuple[str, ...]
    version: str
    max_file_bytes: int = 256 * 1024
    max_patch_bytes: int = 1024 * 1024
    max_preview_bytes: int = 1024 * 1024
    allow_delete: bool = False
    allow_rename: bool = False

    def __post_init__(self) -> None:
        root = self.experiment_root.resolve(strict=True)
        main = self.main_worktree_root.resolve(strict=True)
        if not root.is_dir() or not main.is_dir():
            _raise(
                ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_WORKSPACE,
                "roots must be directories",
            )
        if _overlaps(root, main):
            _raise(
                ExperimentContractErrorCode.PATCH_MAIN_WORKTREE_FORBIDDEN,
                "experiment root overlaps main worktree",
            )
        if not self.version:
            _raise(
                ExperimentContractErrorCode.INVALID_IDENTIFIER,
                "path policy version must be non-empty",
            )
        if min(self.max_file_bytes, self.max_patch_bytes, self.max_preview_bytes) <= 0:
            _raise(
                ExperimentContractErrorCode.INVALID_BUDGET, "path policy limits must be positive"
            )
        normalized = tuple(_validate_windows_path(path) for path in self.scope_paths)
        if len(set(normalized)) != len(normalized):
            _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "scope paths must be unique")
        object.__setattr__(self, "experiment_root", root)
        object.__setattr__(self, "main_worktree_root", main)
        object.__setattr__(self, "scope_paths", normalized)

    @property
    def scope_snapshot_hash(self) -> str:
        return canonical_hash(
            {
                "version": self.version,
                "scope_paths": list(self.scope_paths),
                "max_file_bytes": self.max_file_bytes,
                "max_patch_bytes": self.max_patch_bytes,
                "allow_delete": self.allow_delete,
                "allow_rename": self.allow_rename,
            }
        )

    @property
    def policy_snapshot_hash(self) -> str:
        return sha256(
            f"{self.experiment_root}\0{self.main_worktree_root}\0{self.scope_snapshot_hash}".encode()
        ).hexdigest()

    def validate_workspace(self, patch: WorkspacePatch, workspace: ExperimentWorkspace) -> Path:
        if (
            patch.experiment_id != workspace.experiment_id
            or patch.candidate_id != workspace.candidate_id
        ):
            _raise(
                ExperimentContractErrorCode.INVALID_CROSS_REFERENCE, "patch and workspace differ"
            )
        if patch.base_revision != workspace.source_revision:
            _raise(
                ExperimentContractErrorCode.INVALID_CROSS_REFERENCE, "patch base revision differs"
            )
        if patch.path_policy_version != self.version:
            _raise(
                ExperimentContractErrorCode.PATCH_APPROVAL_BINDING_MISMATCH, "path policy differs"
            )
        workspace_path = self._contained_workspace(workspace.relative_path)
        return workspace_path

    def resolve_command_cwd(self, workspace: ExperimentWorkspace, relative_path: str) -> Path:
        root = self._contained_workspace(workspace.relative_path)
        cwd = self._safe_path(root, relative_path, require_exists=True)
        if not cwd.is_dir():
            _raise(
                ExperimentContractErrorCode.COMMAND_CWD_INVALID, "command cwd must be a directory"
            )
        return cwd.resolve(strict=True)

    def validate_patch(self, patch: WorkspacePatch, workspace: ExperimentWorkspace) -> Path:
        root = self.validate_workspace(patch, workspace)
        total = 0
        for operation in patch.files:
            self.validate_operation(operation, root)
            if operation.after_content is not None:
                total += len(operation.after_content.encode("utf-8"))
        if total > self.max_patch_bytes:
            _raise(
                ExperimentContractErrorCode.PATCH_SIZE_LIMIT_EXCEEDED,
                "patch exceeds total size limit",
            )
        return root

    def validate_operation(self, operation: PatchFileChange, workspace_root: Path) -> None:
        if operation.change_kind is PatchChangeKind.DELETE and not self.allow_delete:
            _raise(
                ExperimentContractErrorCode.PATCH_DELETE_FORBIDDEN, "delete is disabled by policy"
            )
        if operation.change_kind is PatchChangeKind.RENAME and not self.allow_rename:
            _raise(
                ExperimentContractErrorCode.PATCH_RENAME_FORBIDDEN, "rename is disabled by policy"
            )
        for path in (operation.source_path, operation.target_path):
            if path is not None:
                self._validate_scope(path)
                self._inspect_parent_chain(workspace_root, path)
        if operation.after_content is not None:
            payload = operation.after_content.encode("utf-8")
            if len(payload) > self.max_file_bytes:
                _raise(
                    ExperimentContractErrorCode.PATCH_SIZE_LIMIT_EXCEEDED, "file exceeds size limit"
                )
        if operation.source_path is not None:
            self.read_text(workspace_root, operation.source_path)
        if operation.change_kind is PatchChangeKind.ADD:
            assert operation.target_path is not None
            if (workspace_root / operation.target_path).exists():
                _raise(
                    ExperimentContractErrorCode.PATCH_BASE_HASH_MISMATCH,
                    "add target already exists",
                )
        if operation.change_kind is PatchChangeKind.RENAME:
            assert operation.target_path is not None
            if (workspace_root / operation.target_path).exists():
                _raise(
                    ExperimentContractErrorCode.PATCH_BASE_HASH_MISMATCH,
                    "rename target already exists",
                )

    def read_text(self, workspace_root: Path, relative_path: str) -> bytes:
        target = self._safe_path(workspace_root, relative_path, require_exists=True)
        try:
            mode = os.lstat(target).st_mode
        except OSError as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_WORKSPACE, "unable to inspect target"
            ) from error
        if not stat.S_ISREG(mode):
            _raise(
                ExperimentContractErrorCode.PATCH_UNSUPPORTED_FILE_TYPE,
                "only regular files are allowed",
            )
        payload = target.read_bytes()
        if len(payload) > self.max_file_bytes:
            _raise(ExperimentContractErrorCode.PATCH_SIZE_LIMIT_EXCEEDED, "file exceeds size limit")
        if b"\x00" in payload:
            _raise(
                ExperimentContractErrorCode.PATCH_UNSUPPORTED_FILE_TYPE,
                "binary files are forbidden",
            )
        try:
            payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.PATCH_UNSUPPORTED_FILE_TYPE, "file is not UTF-8"
            ) from error
        return payload

    def _contained_workspace(self, relative_path: str) -> Path:
        candidate = self.experiment_root / _validate_windows_path(relative_path)
        self._inspect_parent_chain(self.experiment_root, relative_path)
        if not candidate.exists() or not candidate.is_dir():
            _raise(
                ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_WORKSPACE, "workspace is unavailable"
            )
        resolved = candidate.resolve(strict=True)
        _require_within(
            resolved, self.experiment_root, ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_WORKSPACE
        )
        if _overlaps(resolved, self.main_worktree_root):
            _raise(
                ExperimentContractErrorCode.PATCH_MAIN_WORKTREE_FORBIDDEN,
                "workspace overlaps main worktree",
            )
        return resolved

    def _validate_scope(self, relative_path: str) -> None:
        path = _validate_windows_path(relative_path)
        if not self.scope_paths:
            _raise(
                ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_SCOPE,
                "empty scope permits no writes",
            )
        if not any(path == scope or path.startswith(f"{scope}/") for scope in self.scope_paths):
            _raise(
                ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_SCOPE,
                "path is outside approved scope",
            )

    def _safe_path(self, workspace_root: Path, relative_path: str, *, require_exists: bool) -> Path:
        self._inspect_parent_chain(workspace_root, relative_path)
        target = workspace_root / _validate_windows_path(relative_path)
        if require_exists and not target.exists():
            _raise(
                ExperimentContractErrorCode.PATCH_BASE_HASH_MISMATCH,
                "expected source file is missing",
            )
        if target.exists() and _is_reparse_point(target):
            _raise(
                ExperimentContractErrorCode.PATCH_SYMLINK_FORBIDDEN, "reparse point is forbidden"
            )
        resolved = target.resolve(strict=False)
        _require_within(
            resolved, workspace_root, ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_WORKSPACE
        )
        return target

    def _inspect_parent_chain(self, root: Path, relative_path: str) -> None:
        current = root
        if _is_reparse_point(current):
            _raise(
                ExperimentContractErrorCode.PATCH_SYMLINK_FORBIDDEN,
                "workspace root is a reparse point",
            )
        for part in _validate_windows_path(relative_path).split("/")[:-1]:
            current = current / part
            if current.exists() and _is_reparse_point(current):
                _raise(
                    ExperimentContractErrorCode.PATCH_SYMLINK_FORBIDDEN,
                    "parent reparse point is forbidden",
                )
            if current.exists() and not current.is_dir():
                _raise(
                    ExperimentContractErrorCode.PATCH_UNSUPPORTED_FILE_TYPE,
                    "parent is not a directory",
                )


def _validate_windows_path(value: str) -> str:
    normalized = validate_relative_project_path(value)
    for part in normalized.split("/"):
        if (
            ":" in part
            or part.rstrip(". ") != part
            or part.split(".", 1)[0].upper() in _RESERVED_NAMES
        ):
            _raise(ExperimentContractErrorCode.INVALID_RELATIVE_PATH, "ambiguous Windows path")
    return normalized


def _is_reparse_point(path: Path) -> bool:
    is_junction = getattr(path, "is_junction", lambda: False)
    return path.is_symlink() or bool(is_junction())


def _require_within(path: Path, root: Path, code: ExperimentContractErrorCode) -> None:
    try:
        path.relative_to(root)
    except ValueError as error:
        raise ExperimentContractError(code, "path is outside controlled root") from error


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
