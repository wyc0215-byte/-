"""Permission intersection for discovery within validated static Skills."""

from __future__ import annotations

from ..executor import CapabilityExecutor
from ..models import CapabilityDescriptor, DiscoveryRequest
from .models import ValidatedSkill


async def discover_skill_capabilities(
    *,
    skill: ValidatedSkill,
    invocation_allowed: tuple[str, ...],
    executor: CapabilityExecutor,
    request: DiscoveryRequest,
) -> tuple[CapabilityDescriptor, ...]:
    """Discover only exact Skill capabilities allowed for this invocation."""
    allowed_by_skill = {item.capability_id for item in skill.manifest.allowed_capabilities}
    effective_allowlist = tuple(sorted(allowed_by_skill & set(invocation_allowed)))
    if not effective_allowlist:
        return ()

    visible = await executor.discover(
        DiscoveryRequest(
            request_id=request.request_id,
            run_id=request.run_id,
            user_id=request.user_id,
            allowed_capability_ids=effective_allowlist,
            environment=request.environment,
        )
    )
    visible_by_key = {
        (item.capability_id, item.version): item
        for item in visible
        if isinstance(item, CapabilityDescriptor)
    }
    return tuple(
        visible_by_key[(item.capability_id, item.version)]
        for item in skill.resolved_capabilities
        if (item.capability_id, item.version) in visible_by_key
    )
