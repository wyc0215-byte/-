from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from personal_agent.experiments.approval import InMemoryPatchApproval
from personal_agent.experiments.models import (
    ApprovalDecision,
    ExperimentApprovalSnapshot,
    ExperimentWorkspace,
    ExperimentWorkspaceStatus,
    PatchApprovalStatus,
    PatchChangeKind,
    PatchFileChange,
    WorkspacePatch,
    canonical_hash,
)
from personal_agent.experiments.patches import (
    PatchApplyStatus,
    PatchRollbackStatus,
    WorkspacePatchEngine,
)
from personal_agent.experiments.path_policy import ExperimentPathPolicy

_NOW = datetime(2026, 8, 5, tzinfo=UTC)


def configured_engine(tmp_path: Path) -> tuple[WorkspacePatchEngine, ExperimentWorkspace, Path]:
    experiments = tmp_path / "experiments"
    workspace_path = experiments / "candidate-1"
    (workspace_path / "src").mkdir(parents=True)
    (workspace_path / "src" / "file.txt").write_bytes(b"old\n")
    main = tmp_path / "main"
    main.mkdir()
    policy = ExperimentPathPolicy(experiments, main, ("src",), "policy-1")
    workspace = ExperimentWorkspace(
        "workspace-1",
        "experiment-1",
        "candidate-1",
        "revision-1",
        "candidate-1",
        "directory",
        "user-1",
        ExperimentWorkspaceStatus.ACTIVE,
        "remove",
        _NOW,
    )
    return WorkspacePatchEngine(policy, tmp_path / "rollbacks"), workspace, workspace_path


def patch() -> WorkspacePatch:
    before = sha256(b"old\n").hexdigest()
    after_content = "new\n"
    operation = PatchFileChange(
        "operation-1",
        PatchChangeKind.MODIFY,
        "src/file.txt",
        "src/file.txt",
        before,
        sha256(after_content.encode()).hexdigest(),
        after_content,
        True,
    )
    return WorkspacePatch(
        "patch-1",
        "experiment-1",
        "candidate-1",
        "revision-1",
        (operation,),
        "diff-1",
        canonical_hash(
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
        "preview",
        PatchApprovalStatus.PENDING,
        "policy-1",
        "pending",
    )


def snapshot(request_hash: str, engine: WorkspacePatchEngine) -> ExperimentApprovalSnapshot:
    policy = engine._policy
    return ExperimentApprovalSnapshot(
        "approval-1",
        "user-1",
        request_hash,
        policy.policy_snapshot_hash,
        policy.scope_snapshot_hash,
        _NOW + timedelta(hours=1),
        ApprovalDecision.APPROVED,
        "approved",
    )


def test_preview_is_read_only_apply_and_rollback_are_verified(tmp_path: Path) -> None:
    engine, workspace, workspace_path = configured_engine(tmp_path)
    item = patch()
    preview = engine.preview(
        item, workspace, proposal_id="proposal-1", proposal_hash="d" * 64, actor_id="user-1"
    )
    assert workspace_path.joinpath("src/file.txt").read_text(encoding="utf-8") == "old\n"

    approval = InMemoryPatchApproval()
    grant = approval.create(preview.request, expires_after=timedelta(minutes=1))
    assert approval.approve(grant.approval_id)
    applied = engine.apply(
        preview,
        workspace,
        approval=approval,
        token=grant.token,
        approval_snapshot=snapshot(preview.request.request_hash, engine),
    )
    assert applied.status is PatchApplyStatus.APPLIED
    assert workspace_path.joinpath("src/file.txt").read_text(encoding="utf-8") == "new\n"

    assert applied.rollback_reference is not None
    rollback_request = engine._rollback_request(preview.request, applied.rollback_reference)
    rollback_grant = approval.create(rollback_request, expires_after=timedelta(minutes=1))
    assert approval.approve(rollback_grant.approval_id)
    rolled_back = engine.rollback(
        applied.rollback_reference,
        workspace,
        request=rollback_request,
        approval=approval,
        token=rollback_grant.token,
    )
    assert rolled_back.status is PatchRollbackStatus.ROLLED_BACK
    assert workspace_path.joinpath("src/file.txt").read_text(encoding="utf-8") == "old\n"


def test_changed_post_image_causes_non_destructive_rollback_conflict(tmp_path: Path) -> None:
    engine, workspace, workspace_path = configured_engine(tmp_path)
    preview = engine.preview(
        patch(), workspace, proposal_id="proposal-1", proposal_hash="d" * 64, actor_id="user-1"
    )
    approval = InMemoryPatchApproval()
    grant = approval.create(preview.request, expires_after=timedelta(minutes=1))
    assert approval.approve(grant.approval_id)
    applied = engine.apply(
        preview,
        workspace,
        approval=approval,
        token=grant.token,
        approval_snapshot=snapshot(preview.request.request_hash, engine),
    )
    assert applied.rollback_reference is not None
    workspace_path.joinpath("src/file.txt").write_text("changed\n", encoding="utf-8")
    rollback_request = engine._rollback_request(preview.request, applied.rollback_reference)
    rollback_grant = approval.create(rollback_request, expires_after=timedelta(minutes=1))
    assert approval.approve(rollback_grant.approval_id)
    result = engine.rollback(
        applied.rollback_reference,
        workspace,
        request=rollback_request,
        approval=approval,
        token=rollback_grant.token,
    )
    assert result.status is PatchRollbackStatus.CONFLICT
    assert workspace_path.joinpath("src/file.txt").read_text(encoding="utf-8") == "changed\n"
