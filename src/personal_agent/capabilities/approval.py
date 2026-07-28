"""One-time in-memory approvals bound to a specific Capability invocation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_bytes, token_urlsafe

from .models import ApprovalGrant, ApprovalResolution, CapabilityInvocation


@dataclass
class _ApprovalBinding:
    approval_id: str
    token_salt: bytes
    token_hash: str
    user_id: str
    run_id: str
    invocation_id: str
    capability_id: str
    capability_version: str
    normalized_scope: str
    normalized_input_hash: str
    expires_at: datetime
    status: str = "pending"
    consumed_at: datetime | None = None


class InMemoryCapabilityApproval:
    def __init__(self) -> None:
        self._bindings: dict[str, _ApprovalBinding] = {}

    def create(
        self,
        invocation: CapabilityInvocation,
        *,
        normalized_scope: str,
        normalized_input_hash: str,
        expires_after: timedelta,
    ) -> ApprovalGrant:
        token = token_urlsafe(32)
        approval_id = token_urlsafe(12)
        token_salt = token_bytes(32)
        self._bindings[approval_id] = _ApprovalBinding(
            approval_id=approval_id,
            token_salt=token_salt,
            token_hash=_token_hash(token_salt, token),
            user_id=invocation.user_id,
            run_id=invocation.run_id,
            invocation_id=invocation.invocation_id,
            capability_id=invocation.capability_id,
            capability_version=invocation.capability_version,
            normalized_scope=normalized_scope,
            normalized_input_hash=normalized_input_hash,
            expires_at=datetime.now(UTC) + expires_after,
        )
        return ApprovalGrant(approval_id=approval_id, token=token)

    def authorize(
        self,
        invocation: CapabilityInvocation,
        *,
        normalized_scope: str,
        normalized_input_hash: str,
        presented_token: str | None,
    ) -> ApprovalResolution:
        if presented_token is None:
            return ApprovalResolution(False, None, "approval_token_missing")
        for binding in self._bindings.values():
            candidate_hash = _token_hash(binding.token_salt, presented_token)
            if not compare_digest(binding.token_hash, candidate_hash):
                continue
            if binding.status == "approved":
                return ApprovalResolution(False, binding.approval_id, "approval_consumed")
            if binding.status == "expired":
                return ApprovalResolution(False, binding.approval_id, "approval_expired")
            if binding.expires_at <= datetime.now(UTC):
                binding.status = "expired"
                return ApprovalResolution(False, binding.approval_id, "approval_expired")
            if not self._matches(binding, invocation, normalized_scope, normalized_input_hash):
                return ApprovalResolution(False, binding.approval_id, "approval_binding_mismatch")
            binding.status = "approved"
            binding.consumed_at = datetime.now(UTC)
            return ApprovalResolution(True, binding.approval_id, "approval_granted")
        return ApprovalResolution(False, None, "approval_token_invalid")

    @staticmethod
    def _matches(
        binding: _ApprovalBinding,
        invocation: CapabilityInvocation,
        normalized_scope: str,
        normalized_input_hash: str,
    ) -> bool:
        return (
            binding.user_id == invocation.user_id
            and binding.run_id == invocation.run_id
            and binding.invocation_id == invocation.invocation_id
            and binding.capability_id == invocation.capability_id
            and binding.capability_version == invocation.capability_version
            and binding.normalized_scope == normalized_scope
            and binding.normalized_input_hash == normalized_input_hash
        )


def _token_hash(token_salt: bytes, token: str) -> str:
    return sha256(token_salt + token.encode()).hexdigest()
