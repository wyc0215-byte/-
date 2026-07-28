"""The single local-only Phase A diagnosis Capability."""

from __future__ import annotations

from ..models import CapabilityDescriptor, CapabilityInvocation, RawCapabilityResult
from .evidence import TrustedLocalEvidenceRegistry


def validate_diagnosis(invocation: CapabilityInvocation) -> None:
    evidence_ids = invocation.arguments.get("evidence_ids")
    if (
        not isinstance(evidence_ids, tuple)
        or not evidence_ids
        or not all(isinstance(item, str) for item in evidence_ids)
    ):
        raise ValueError("evidence_ids must be a non-empty tuple of registered IDs")


def diagnosis_handler(
    registry: TrustedLocalEvidenceRegistry,
    descriptor: CapabilityDescriptor,
):
    if not descriptor.produces_external_content:
        raise ValueError("diagnosis descriptor must declare external content")

    async def handle(invocation: CapabilityInvocation) -> RawCapabilityResult:
        evidence_ids = invocation.arguments["evidence_ids"]
        if not isinstance(evidence_ids, tuple):
            raise ValueError("invalid evidence IDs")
        items = registry.read_many(
            evidence_ids,
            item_budget_bytes=descriptor.external_item_budget_bytes,
            aggregate_budget_bytes=descriptor.external_aggregate_budget_bytes,
        )
        return RawCapabilityResult(
            content={
                "diagnosis": "local evidence reviewed",
                "evidence_ids": tuple(item.source_id for item in items),
            },
            external_content=items,
        )

    return handle
