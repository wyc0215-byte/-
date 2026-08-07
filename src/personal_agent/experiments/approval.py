"""One-time approvals bound to a precise experiment patch action."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from hashlib import sha256
from secrets import token_urlsafe

from .models import ExperimentApprovalSnapshot, WorkspacePatch, canonical_hash


class PatchApprovalAction(StrEnum):
    APPLY = "apply"
    ROLLBACK = "rollback"


class ReferenceApprovalAction(StrEnum):
    RESOLVE_REVISION = "resolve_revision"
    FETCH_EXACT_PATHS = "fetch_exact_paths"


@dataclass(frozen=True)
class PatchApprovalRequest:
    action: PatchApprovalAction
    actor_id: str
    proposal_id: str
    proposal_hash: str
    patch_id: str
    patch_hash: str
    base_revision: str
    experiment_id: str
    candidate_id: str
    workspace_id: str
    scope_snapshot_hash: str
    policy_snapshot_hash: str
    path_policy_version: str
    recovery_reference: str | None = None

    @property
    def request_hash(self) -> str:
        return canonical_hash(
            {
                "action": self.action.value,
                "actor_id": self.actor_id,
                "proposal_id": self.proposal_id,
                "proposal_hash": self.proposal_hash,
                "patch_id": self.patch_id,
                "patch_hash": self.patch_hash,
                "base_revision": self.base_revision,
                "experiment_id": self.experiment_id,
                "candidate_id": self.candidate_id,
                "workspace_id": self.workspace_id,
                "scope_snapshot_hash": self.scope_snapshot_hash,
                "policy_snapshot_hash": self.policy_snapshot_hash,
                "path_policy_version": self.path_policy_version,
                "recovery_reference": self.recovery_reference,
            }
        )


@dataclass(frozen=True)
class PatchApprovalGrant:
    approval_id: str
    token: str

    def __repr__(self) -> str:
        return f"PatchApprovalGrant(approval_id={self.approval_id!r})"


@dataclass(frozen=True)
class PatchApprovalResolution:
    allowed: bool
    approval_id: str | None
    reason_code: str


@dataclass
class _Binding:
    approval_id: str
    token_hash: str
    request_hash: str
    actor_id: str
    expires_at: datetime
    approved: bool = False
    consumed: bool = False


class InMemoryPatchApproval:
    """Process-local approval authority; only token hashes are retained."""

    def __init__(self, *, now: Callable[[], datetime] | None = None) -> None:
        self._bindings: dict[str, _Binding] = {}
        self._now = now or (lambda: datetime.now(UTC))

    def create(
        self, request: PatchApprovalRequest, *, expires_after: timedelta
    ) -> PatchApprovalGrant:
        token = token_urlsafe(32)
        approval_id = token_urlsafe(12)
        self._bindings[approval_id] = _Binding(
            approval_id=approval_id,
            token_hash=sha256(token.encode()).hexdigest(),
            request_hash=request.request_hash,
            actor_id=request.actor_id,
            expires_at=self._now() + expires_after,
        )
        return PatchApprovalGrant(approval_id=approval_id, token=token)

    def approve(self, approval_id: str) -> bool:
        binding = self._bindings.get(approval_id)
        if binding is None or binding.expires_at <= self._now() or binding.consumed:
            return False
        binding.approved = True
        return True

    def authorize(
        self, request: PatchApprovalRequest, token: str | None
    ) -> PatchApprovalResolution:
        if token is None:
            return PatchApprovalResolution(False, None, "approval_token_missing")
        token_hash = sha256(token.encode()).hexdigest()
        for binding in self._bindings.values():
            if binding.token_hash != token_hash:
                continue
            if binding.consumed:
                return PatchApprovalResolution(
                    False, binding.approval_id, "patch_approval_consumed"
                )
            if binding.expires_at <= self._now():
                return PatchApprovalResolution(False, binding.approval_id, "patch_approval_expired")
            if not binding.approved:
                return PatchApprovalResolution(False, binding.approval_id, "patch_unapproved")
            if binding.actor_id != request.actor_id or binding.request_hash != request.request_hash:
                return PatchApprovalResolution(
                    False, binding.approval_id, "patch_approval_binding_mismatch"
                )
            binding.consumed = True
            return PatchApprovalResolution(True, binding.approval_id, "patch_approval_granted")
        return PatchApprovalResolution(False, None, "approval_token_invalid")


def approval_snapshot_matches(
    snapshot: ExperimentApprovalSnapshot, request: PatchApprovalRequest
) -> bool:
    """Check serializable audit evidence without treating it as authorization."""
    return snapshot.request_hash == request.request_hash


def patch_request(
    *,
    action: PatchApprovalAction,
    actor_id: str,
    proposal_id: str,
    proposal_hash: str,
    patch: WorkspacePatch,
    workspace_id: str,
    scope_snapshot_hash: str,
    policy_snapshot_hash: str,
    recovery_reference: str | None = None,
) -> PatchApprovalRequest:
    return PatchApprovalRequest(
        action=action,
        actor_id=actor_id,
        proposal_id=proposal_id,
        proposal_hash=proposal_hash,
        patch_id=patch.patch_id,
        patch_hash=patch.content_hash,
        base_revision=patch.base_revision,
        experiment_id=patch.experiment_id,
        candidate_id=patch.candidate_id,
        workspace_id=workspace_id,
        scope_snapshot_hash=scope_snapshot_hash,
        policy_snapshot_hash=policy_snapshot_hash,
        path_policy_version=patch.path_policy_version,
        recovery_reference=recovery_reference,
    )
