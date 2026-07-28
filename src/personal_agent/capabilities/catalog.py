"""Explicit, in-memory catalog for trusted Capability definitions."""

from __future__ import annotations

from .models import CapabilityDefinition, CapabilityDescriptor


class UnknownCapabilityError(LookupError):
    """Raised when an exact capability ID/version is not registered."""


class CapabilityCatalog:
    def __init__(self, definitions: tuple[CapabilityDefinition, ...]) -> None:
        entries: dict[tuple[str, str], CapabilityDefinition] = {}
        for definition in definitions:
            _validate_descriptor_budgets(definition.descriptor)
            key = (definition.descriptor.capability_id, definition.descriptor.version)
            if key in entries:
                raise ValueError(f"duplicate capability registration: {key[0]}@{key[1]}")
            entries[key] = definition
        self._entries = entries

    def resolve(self, capability_id: str, version: str) -> CapabilityDefinition:
        try:
            definition = self._entries[(capability_id, version)]
        except KeyError as error:
            raise UnknownCapabilityError(
                f"unknown capability: {capability_id}@{version}"
            ) from error
        if not definition.descriptor.enabled:
            raise UnknownCapabilityError(f"disabled capability: {capability_id}@{version}")
        return definition

    def registered(self) -> tuple[CapabilityDescriptor, ...]:
        return tuple(
            definition.descriptor
            for _, definition in sorted(self._entries.items())
            if definition.descriptor.enabled
        )


def _validate_descriptor_budgets(descriptor: CapabilityDescriptor) -> None:
    if descriptor.external_item_budget_bytes <= 0:
        raise ValueError("external item budget must be positive")
    if descriptor.external_aggregate_budget_bytes <= 0:
        raise ValueError("external aggregate budget must be positive")
    if descriptor.external_item_budget_bytes > descriptor.external_aggregate_budget_bytes:
        raise ValueError("external item budget cannot exceed aggregate budget")
    if descriptor.preview_budget_bytes > descriptor.result_budget_bytes:
        raise ValueError("preview budget cannot exceed result budget")
