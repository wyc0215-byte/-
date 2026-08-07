from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest

from personal_agent.experiments.errors import ExperimentContractError, ExperimentContractErrorCode
from personal_agent.experiments.models import (
    ExperimentWorkspace,
    ExperimentWorkspaceStatus,
    PatchApprovalStatus,
    PatchChangeKind,
    PatchFileChange,
    WorkspacePatch,
    canonical_hash,
)
from personal_agent.experiments.path_policy import ExperimentPathPolicy

_HASH = "a" * 64
_NOW = datetime(2026, 8, 5, tzinfo=UTC)


def workspace() -> ExperimentWorkspace:
    return ExperimentWorkspace(
        workspace_id="workspace-1",
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        source_revision="revision-1",
        relative_path="candidate-1",
        backend="directory",
        owner="user-1",
        lifecycle_status=ExperimentWorkspaceStatus.ACTIVE,
        cleanup_policy="remove",
        created_at=_NOW,
    )


def patch(operation: PatchFileChange) -> WorkspacePatch:
    return WorkspacePatch(
        patch_id="patch-1",
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        base_revision="revision-1",
        files=(operation,),
        diff_reference="diff-1",
        content_hash=canonical_hash(
            {
                "patch_id": "patch-1",
                "experiment_id": "experiment-1",
                "candidate_id": "candidate-1",
                "base_revision": "revision-1",
                "files": [
                    {
                        "operation_id": operation.operation_id,
                        "change_kind": operation.change_kind.value,
                        "source_path": operation.source_path,
                        "target_path": operation.target_path,
                        "before_sha256": operation.before_sha256,
                        "after_sha256": operation.after_sha256,
                        "after_content": operation.after_content,
                    }
                ],
                "diff_reference": "diff-1",
                "path_policy_version": "policy-1",
            }
        ),
        preview="preview",
        approval_status=PatchApprovalStatus.PENDING,
        path_policy_version="policy-1",
        rollback_reference="rollback-pending",
    )


def modify() -> PatchFileChange:
    before = sha256(b"old\n").hexdigest()
    after = sha256(b"new\n").hexdigest()
    return PatchFileChange(
        operation_id="operation-1",
        change_kind=PatchChangeKind.MODIFY,
        source_path="src/file.txt",
        target_path="src/file.txt",
        before_sha256=before,
        after_sha256=after,
        after_content="new\n",
        in_requested_scope=True,
    )


def policy(tmp_path: Path, **changes: object) -> ExperimentPathPolicy:
    experiments = tmp_path / "experiments"
    main = tmp_path / "main"
    experiments.mkdir()
    main.mkdir()
    (experiments / "candidate-1" / "src").mkdir(parents=True)
    (experiments / "candidate-1" / "src" / "file.txt").write_bytes(b"old\n")
    options: dict[str, object] = {"scope_paths": ("src",), "version": "policy-1"}
    options.update(changes)
    return ExperimentPathPolicy(experiment_root=experiments, main_worktree_root=main, **options)  # type: ignore[arg-type]


def test_policy_accepts_contained_scoped_workspace(tmp_path: Path) -> None:
    item = policy(tmp_path)
    assert item.validate_patch(patch(modify()), workspace()).name == "candidate-1"


def test_empty_scope_and_main_workspace_are_rejected(tmp_path: Path) -> None:
    item = policy(tmp_path, scope_paths=())
    with pytest.raises(ExperimentContractError) as scope_error:
        item.validate_patch(patch(modify()), workspace())
    assert scope_error.value.reason_code is ExperimentContractErrorCode.PATCH_PATH_OUTSIDE_SCOPE


@pytest.mark.parametrize("path", ["src/../x", "src/name:stream", "src/CON", "src/x. "])
def test_windows_ambiguous_paths_are_rejected(tmp_path: Path, path: str) -> None:
    item = policy(tmp_path)
    with pytest.raises(ExperimentContractError):
        operation = PatchFileChange(
            operation_id="operation-1",
            change_kind=PatchChangeKind.ADD,
            source_path=None,
            target_path=path,
            before_sha256=None,
            after_sha256=sha256(b"new").hexdigest(),
            after_content="new",
            in_requested_scope=True,
        )
        item.validate_patch(patch(operation), workspace())


def test_delete_and_rename_are_default_denied(tmp_path: Path) -> None:
    item = policy(tmp_path)
    before = sha256(b"old\n").hexdigest()
    deletion = PatchFileChange(
        "operation-1", PatchChangeKind.DELETE, "src/file.txt", None, before, None, None, True
    )
    with pytest.raises(ExperimentContractError) as delete_error:
        item.validate_patch(patch(deletion), workspace())
    assert delete_error.value.reason_code is ExperimentContractErrorCode.PATCH_DELETE_FORBIDDEN

    rename = PatchFileChange(
        "operation-1",
        PatchChangeKind.RENAME,
        "src/file.txt",
        "src/renamed.txt",
        before,
        before,
        None,
        True,
    )
    with pytest.raises(ExperimentContractError) as rename_error:
        item.validate_patch(patch(rename), workspace())
    assert rename_error.value.reason_code is ExperimentContractErrorCode.PATCH_RENAME_FORBIDDEN
