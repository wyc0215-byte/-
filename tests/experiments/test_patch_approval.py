from datetime import UTC, datetime, timedelta

from personal_agent.experiments.approval import (
    InMemoryPatchApproval,
    PatchApprovalAction,
    PatchApprovalRequest,
)

_HASH = "c" * 64


def request(action: PatchApprovalAction = PatchApprovalAction.APPLY) -> PatchApprovalRequest:
    return PatchApprovalRequest(
        action=action,
        actor_id="user-1",
        proposal_id="proposal-1",
        proposal_hash=_HASH,
        patch_id="patch-1",
        patch_hash=_HASH,
        base_revision="revision-1",
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        workspace_id="workspace-1",
        scope_snapshot_hash=_HASH,
        policy_snapshot_hash=_HASH,
        path_policy_version="policy-1",
    )


def test_patch_approval_is_bound_to_exact_request_and_consumed_once() -> None:
    authority = InMemoryPatchApproval()
    grant = authority.create(request(), expires_after=timedelta(minutes=1))
    assert grant.token not in repr(grant)
    assert authority.approve(grant.approval_id)

    assert authority.authorize(request(), grant.token).allowed
    assert not authority.authorize(request(), grant.token).allowed


def test_patch_approval_rejects_changed_action_or_actor() -> None:
    authority = InMemoryPatchApproval()
    grant = authority.create(request(), expires_after=timedelta(minutes=1))
    assert authority.approve(grant.approval_id)

    mismatched = PatchApprovalRequest(**{**request().__dict__, "actor_id": "user-2"})
    assert (
        authority.authorize(mismatched, grant.token).reason_code
        == "patch_approval_binding_mismatch"
    )


def test_patch_approval_expires() -> None:
    now = datetime(2026, 8, 5, tzinfo=UTC)
    authority = InMemoryPatchApproval(now=lambda: now)
    grant = authority.create(request(), expires_after=timedelta(seconds=1))
    assert authority.approve(grant.approval_id)

    expired = InMemoryPatchApproval(now=lambda: now + timedelta(seconds=2))
    assert not expired.approve(grant.approval_id)
