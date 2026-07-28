"""Statically registered trusted hooks with restrictive semantics."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from .models import CapabilityInvocation, CapabilityResult, PostHook, PreHook


@dataclass(frozen=True)
class TrustedPreHookDefinition:
    hook_id: str
    version: str
    timeout_seconds: float
    handler: PreHook

    def __post_init__(self) -> None:
        _validate(self.hook_id, self.version, self.timeout_seconds)


@dataclass(frozen=True)
class TrustedPostHookDefinition:
    hook_id: str
    version: str
    timeout_seconds: float
    handler: PostHook

    def __post_init__(self) -> None:
        _validate(self.hook_id, self.version, self.timeout_seconds)


class TrustedHookRegistry:
    def __init__(
        self,
        *,
        pre_hooks: tuple[TrustedPreHookDefinition, ...] = (),
        post_hooks: tuple[TrustedPostHookDefinition, ...] = (),
    ) -> None:
        identifiers = [f"pre:{item.hook_id}@{item.version}" for item in pre_hooks]
        identifiers.extend(f"post:{item.hook_id}@{item.version}" for item in post_hooks)
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("duplicate trusted hook ID/version")
        self._pre_hooks = pre_hooks
        self._post_hooks = post_hooks

    @property
    def versions(self) -> tuple[str, ...]:
        pre_versions = tuple(f"{item.hook_id}@{item.version}" for item in self._pre_hooks)
        post_versions = tuple(f"{item.hook_id}@{item.version}" for item in self._post_hooks)
        return pre_versions + post_versions

    async def run_pre(self, invocation: CapabilityInvocation) -> CapabilityInvocation | None:
        current = invocation
        for definition in self._pre_hooks:
            candidate = await asyncio.wait_for(
                definition.handler(current), timeout=definition.timeout_seconds
            )
            if candidate is None:
                return None
            if (
                candidate.capability_id != current.capability_id
                or candidate.capability_version != current.capability_version
                or not set(candidate.allowed_capability_ids).issubset(
                    current.allowed_capability_ids
                )
            ):
                raise ValueError("trusted pre-hook attempted to expand authority")
            current = candidate
        return current

    async def run_post(self, result: CapabilityResult) -> None:
        for definition in self._post_hooks:
            await asyncio.wait_for(definition.handler(result), timeout=definition.timeout_seconds)


def _validate(hook_id: str, version: str, timeout_seconds: float) -> None:
    if not hook_id or not version:
        raise ValueError("trusted hook ID and version must be non-empty")
    if timeout_seconds <= 0:
        raise ValueError("trusted hook timeout must be positive")
