"""Canonical idempotency fingerprints for frozen experiment material."""

from __future__ import annotations

from collections.abc import Mapping

from .models import canonical_hash


def experiment_fingerprint(material: Mapping[str, object]) -> str:
    """Hash the immutable inputs that define one logical experiment evaluation."""
    required = {
        "project_revision",
        "module_proposal_hash",
        "candidate_patch_hashes",
        "approved_source_snapshot_hash",
        "evaluation_plan_hash",
        "command_registry_snapshot_hash",
        "policy_snapshot_hash",
        "scope_snapshot_hash",
        "execution_approval_request_hash",
    }
    if set(material) != required:
        raise ValueError("experiment idempotency material differs")
    return canonical_hash(material)
