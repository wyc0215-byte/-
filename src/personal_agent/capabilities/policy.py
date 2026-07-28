"""Independent default-deny policy for V2 Capabilities."""

from __future__ import annotations

from collections.abc import Callable

from .models import CapabilityInvocation, DiscoveryRequest, PolicyDecision, PolicyResolution

PolicyRule = Callable[[str, str, str, bool], PolicyResolution]


class CapabilityPolicy:
    def __init__(self, rule: PolicyRule | None = None) -> None:
        self._rule = rule or self._default_rule

    def for_invocation(self, invocation: CapabilityInvocation) -> PolicyResolution:
        return self._rule(
            invocation.user_id,
            invocation.capability_id,
            invocation.capability_version,
            invocation.interactive,
        )

    def for_discovery(
        self, request: DiscoveryRequest, capability_id: str, version: str
    ) -> PolicyResolution:
        return self._rule(
            request.user_id,
            capability_id,
            version,
            request.environment.value == "interactive",
        )

    @staticmethod
    def _default_rule(
        user_id: str, capability_id: str, version: str, interactive: bool
    ) -> PolicyResolution:
        del user_id, version, interactive
        return PolicyResolution(
            decision=PolicyDecision.DENY,
            normalized_scope=f"capability:{capability_id}",
            reason_code="default_deny",
            rule_source="capability_policy",
        )
