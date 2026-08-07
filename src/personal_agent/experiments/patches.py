"""Preview, approved application, and verified rollback of structured patches."""

from __future__ import annotations

import difflib
import json
import os
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import cast
from uuid import uuid4

from .approval import (
    InMemoryPatchApproval,
    PatchApprovalAction,
    PatchApprovalRequest,
    patch_request,
)
from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import (
    ExperimentApprovalSnapshot,
    ExperimentWorkspace,
    PatchChangeKind,
    PatchFileChange,
    WorkspacePatch,
)
from .path_policy import ExperimentPathPolicy


class PatchApplyStatus(StrEnum):
    APPLIED = "applied"
    REJECTED = "rejected"
    PARTIAL = "partial"
    FAILED = "failed"


class PatchRollbackStatus(StrEnum):
    ROLLED_BACK = "rolled_back"
    REJECTED = "rejected"
    CONFLICT = "conflict"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True)
class PatchPreview:
    patch: WorkspacePatch
    diff: str
    preview_truncated: bool
    request: PatchApprovalRequest


@dataclass(frozen=True)
class PatchOperationResult:
    operation_id: str
    status: str
    observed_sha256: str | None = None
    reason_code: str | None = None


@dataclass(frozen=True)
class PatchApplyResult:
    status: PatchApplyStatus
    patch_id: str
    experiment_id: str
    candidate_id: str
    operations: tuple[PatchOperationResult, ...]
    rollback_reference: str | None = None
    recovery_request: PatchApprovalRequest | None = None
    reason_code: str | None = None


@dataclass(frozen=True)
class PatchRollbackResult:
    status: PatchRollbackStatus
    rollback_reference: str
    operations: tuple[PatchOperationResult, ...]
    reason_code: str | None = None


class WorkspacePatchEngine:
    """Applies only exact approved patches inside a checked candidate workspace."""

    def __init__(self, policy: ExperimentPathPolicy, rollback_root: Path) -> None:
        self._policy = policy
        self._rollback_root = rollback_root.resolve(strict=False)
        self._records: dict[str, dict[str, object]] = {}

    def preview(
        self,
        patch: WorkspacePatch,
        workspace: ExperimentWorkspace,
        *,
        proposal_id: str,
        proposal_hash: str,
        actor_id: str,
    ) -> PatchPreview:
        root = self._preflight(patch, workspace)
        diff = self._render_diff(patch, root)
        encoded = diff.encode("utf-8")
        truncated = len(encoded) > self._policy.max_preview_bytes
        if truncated:
            diff = encoded[: self._policy.max_preview_bytes].decode("utf-8", errors="ignore")
        request = patch_request(
            action=PatchApprovalAction.APPLY,
            actor_id=actor_id,
            proposal_id=proposal_id,
            proposal_hash=proposal_hash,
            patch=patch,
            workspace_id=workspace.workspace_id,
            scope_snapshot_hash=self._policy.scope_snapshot_hash,
            policy_snapshot_hash=self._policy.policy_snapshot_hash,
        )
        return PatchPreview(patch, diff, truncated, request)

    def apply(
        self,
        preview: PatchPreview,
        workspace: ExperimentWorkspace,
        *,
        approval: InMemoryPatchApproval,
        token: str | None,
        approval_snapshot: ExperimentApprovalSnapshot,
    ) -> PatchApplyResult:
        patch = preview.patch
        if (
            approval_snapshot.request_hash != preview.request.request_hash
            or approval_snapshot.actor_id != preview.request.actor_id
            or approval_snapshot.policy_snapshot_hash != self._policy.policy_snapshot_hash
            or approval_snapshot.scope_snapshot_hash != self._policy.scope_snapshot_hash
            or approval_snapshot.decision.value != "approved"
        ):
            return self._rejected(patch, "patch_approval_binding_mismatch")
        try:
            root = self._preflight(patch, workspace)
        except ExperimentContractError as error:
            return self._rejected(patch, error.reason_code.value)
        resolution = approval.authorize(preview.request, token)
        if not resolution.allowed:
            return self._rejected(patch, resolution.reason_code)
        record = self._capture_record(patch, workspace, root)
        reference = f"rollback:{uuid4().hex}"
        self._records[reference] = record
        try:
            outcomes: list[PatchOperationResult] = []
            for operation in patch.files:
                outcome = self._apply_operation(operation, root)
                outcomes.append(outcome)
                cast(list[PatchOperationResult], record["outcomes"]).append(outcome)
        except ExperimentContractError as error:
            completed = list(cast(list[PatchOperationResult], record["outcomes"]))
            return PatchApplyResult(
                PatchApplyStatus.PARTIAL,
                patch.patch_id,
                patch.experiment_id,
                patch.candidate_id,
                tuple(completed),
                reference,
                self._rollback_request(preview.request, reference),
                error.reason_code.value,
            )
        return PatchApplyResult(
            PatchApplyStatus.APPLIED,
            patch.patch_id,
            patch.experiment_id,
            patch.candidate_id,
            tuple(outcomes),
            reference,
        )

    def rollback(
        self,
        reference: str,
        workspace: ExperimentWorkspace,
        *,
        request: PatchApprovalRequest,
        approval: InMemoryPatchApproval,
        token: str | None,
    ) -> PatchRollbackResult:
        record = self._records.get(reference)
        if record is None:
            return PatchRollbackResult(
                PatchRollbackStatus.REJECTED, reference, (), "patch_recovery_unavailable"
            )
        patch = record["patch"]
        assert isinstance(patch, WorkspacePatch)
        if (
            request.action is not PatchApprovalAction.ROLLBACK
            or request.recovery_reference != reference
        ):
            return PatchRollbackResult(
                PatchRollbackStatus.REJECTED, reference, (), "patch_approval_binding_mismatch"
            )
        if (
            request.patch_hash != patch.content_hash
            or request.workspace_id != workspace.workspace_id
        ):
            return PatchRollbackResult(
                PatchRollbackStatus.REJECTED, reference, (), "patch_approval_binding_mismatch"
            )
        resolution = approval.authorize(request, token)
        if not resolution.allowed:
            return PatchRollbackResult(
                PatchRollbackStatus.REJECTED, reference, (), resolution.reason_code
            )
        try:
            root = self._policy.validate_workspace(patch, workspace)
            self._check_rollback_preconditions(record, root)
            entries = cast(list[object], record["entries"])
            outcomes = tuple(self._restore(entry, root) for entry in reversed(entries))
        except ExperimentContractError as error:
            status = (
                PatchRollbackStatus.CONFLICT
                if error.reason_code is ExperimentContractErrorCode.PATCH_ROLLBACK_CONFLICT
                else PatchRollbackStatus.PARTIAL
            )
            return PatchRollbackResult(status, reference, (), error.reason_code.value)
        del self._records[reference]
        return PatchRollbackResult(PatchRollbackStatus.ROLLED_BACK, reference, outcomes)

    def _preflight(self, patch: WorkspacePatch, workspace: ExperimentWorkspace) -> Path:
        root = self._policy.validate_patch(patch, workspace)
        for operation in patch.files:
            if operation.source_path is not None:
                actual = sha256(self._policy.read_text(root, operation.source_path)).hexdigest()
                if actual != operation.before_sha256:
                    _raise(
                        ExperimentContractErrorCode.PATCH_BASE_HASH_MISMATCH, "source hash changed"
                    )
        return root

    def _render_diff(self, patch: WorkspacePatch, root: Path) -> str:
        lines: list[str] = []
        for operation in patch.files:
            before = (
                b""
                if operation.source_path is None
                else self._policy.read_text(root, operation.source_path)
            )
            after = b"" if operation.after_content is None else operation.after_content.encode()
            old = "/dev/null" if operation.source_path is None else f"a/{operation.source_path}"
            new = "/dev/null" if operation.target_path is None else f"b/{operation.target_path}"
            lines.extend(
                difflib.unified_diff(
                    before.decode().splitlines(keepends=True),
                    after.decode().splitlines(keepends=True),
                    fromfile=old,
                    tofile=new,
                )
            )
        return "".join(lines)

    def _capture_record(
        self, patch: WorkspacePatch, workspace: ExperimentWorkspace, root: Path
    ) -> dict[str, object]:
        entries: list[dict[str, object]] = []
        for operation in patch.files:
            source_bytes = (
                None
                if operation.source_path is None
                else self._policy.read_text(root, operation.source_path)
            )
            entries.append({"operation": operation, "source_bytes": source_bytes})
        self._rollback_root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"patch_id": patch.patch_id, "entries": len(entries)}, sort_keys=True
        ).encode()
        (self._rollback_root / f"{patch.patch_id}-{uuid4().hex}.json").write_bytes(payload)
        return {
            "patch": patch,
            "workspace_id": workspace.workspace_id,
            "entries": entries,
            "outcomes": [],
        }

    def _apply_operation(self, operation: PatchFileChange, root: Path) -> PatchOperationResult:
        if operation.change_kind in {PatchChangeKind.ADD, PatchChangeKind.MODIFY}:
            assert operation.target_path is not None and operation.after_content is not None
            target = root / operation.target_path
            target.parent.mkdir(parents=True, exist_ok=True)
            self._write_atomic(target, operation.after_content.encode())
            observed = sha256(self._policy.read_text(root, operation.target_path)).hexdigest()
            if observed != operation.after_sha256:
                _raise(ExperimentContractErrorCode.PATCH_HASH_MISMATCH, "written hash mismatch")
        elif operation.change_kind is PatchChangeKind.DELETE:
            assert operation.source_path is not None
            (root / operation.source_path).unlink()
            observed = None
        else:
            assert operation.source_path is not None and operation.target_path is not None
            os.replace(root / operation.source_path, root / operation.target_path)
            observed = operation.after_sha256
        return PatchOperationResult(operation.operation_id, "applied", observed)

    def _check_rollback_preconditions(self, record: dict[str, object], root: Path) -> None:
        entries = record["entries"]
        assert isinstance(entries, list)
        for entry in entries:
            operation = entry["operation"]
            assert isinstance(operation, PatchFileChange)
            target = operation.target_path
            if operation.change_kind in {
                PatchChangeKind.ADD,
                PatchChangeKind.MODIFY,
                PatchChangeKind.RENAME,
            }:
                assert target is not None
                if not (root / target).exists():
                    _raise(
                        ExperimentContractErrorCode.PATCH_ROLLBACK_CONFLICT, "post-image missing"
                    )
                observed = sha256(self._policy.read_text(root, target)).hexdigest()
                if observed != operation.after_sha256:
                    _raise(
                        ExperimentContractErrorCode.PATCH_ROLLBACK_CONFLICT, "post-image changed"
                    )
            else:
                assert operation.source_path is not None
                if (root / operation.source_path).exists():
                    _raise(
                        ExperimentContractErrorCode.PATCH_ROLLBACK_CONFLICT,
                        "deleted path recreated",
                    )

    def _restore(self, entry: object, root: Path) -> PatchOperationResult:
        assert isinstance(entry, dict)
        operation = entry["operation"]
        source_bytes = entry["source_bytes"]
        assert isinstance(operation, PatchFileChange)
        if operation.change_kind is PatchChangeKind.ADD:
            assert operation.target_path is not None
            (root / operation.target_path).unlink()
        elif operation.change_kind is PatchChangeKind.MODIFY:
            assert operation.source_path is not None and isinstance(source_bytes, bytes)
            self._write_atomic(root / operation.source_path, source_bytes)
        elif operation.change_kind is PatchChangeKind.DELETE:
            assert operation.source_path is not None and isinstance(source_bytes, bytes)
            self._write_atomic(root / operation.source_path, source_bytes)
        else:
            assert operation.source_path is not None and operation.target_path is not None
            os.replace(root / operation.target_path, root / operation.source_path)
        return PatchOperationResult(operation.operation_id, "rolled_back")

    def _rollback_request(
        self, request: PatchApprovalRequest, reference: str
    ) -> PatchApprovalRequest:
        return PatchApprovalRequest(
            **{
                **request.__dict__,
                "action": PatchApprovalAction.ROLLBACK,
                "recovery_reference": reference,
            }
        )

    def _rejected(self, patch: WorkspacePatch, reason: str) -> PatchApplyResult:
        return PatchApplyResult(
            PatchApplyStatus.REJECTED,
            patch.patch_id,
            patch.experiment_id,
            patch.candidate_id,
            (),
            reason_code=reason,
        )

    @staticmethod
    def _write_atomic(target: Path, payload: bytes) -> None:
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_bytes(payload)
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()


def _raise(code: ExperimentContractErrorCode, message: str) -> None:
    raise ExperimentContractError(code, message)
