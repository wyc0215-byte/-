"""Validation for static V2 Skill manifests and capability boundaries."""

from __future__ import annotations

import math
from hashlib import sha256
from typing import NoReturn, cast

from ..catalog import CapabilityCatalog, UnknownCapabilityError
from ..models import CapabilityDescriptor, RiskLevel
from .models import SkillCapabilityRef, StaticSkillDefinition, ValidatedSkill
from .registry import canonical_manifest_hash

_MAX_STEPS = 8
_MAX_TIMEOUT_SECONDS = 120
_MAX_RESULT_BUDGET_BYTES = 4 * 1024 * 1024
_RISK_ORDER = {
    RiskLevel.READ_ONLY: 0,
    RiskLevel.REVERSIBLE_WRITE: 1,
    RiskLevel.EXTERNAL_EFFECT: 2,
    RiskLevel.DESTRUCTIVE: 3,
}


class InvalidSkillError(ValueError):
    """Raised when a static Skill definition fails closed validation."""

    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


def validate_skill(
    definition: StaticSkillDefinition,
    catalog: CapabilityCatalog,
) -> ValidatedSkill:
    """Validate a static Skill against immutable content and exact capabilities."""
    manifest = definition.manifest
    instructions_hash = sha256(definition.instructions.encode("utf-8")).hexdigest()
    if instructions_hash != manifest.instructions_hash:
        _invalid("instructions_hash_mismatch")
    _validate_limits(manifest.max_steps, manifest.timeout_seconds, manifest.result_budget_bytes)
    skill_risk = _skill_risk(manifest.risk_level)
    _validate_refs(manifest.allowed_capabilities)
    descriptors = _resolve_descriptors(manifest.allowed_capabilities, catalog)
    if _RISK_ORDER[skill_risk] < max(_RISK_ORDER[item.risk_level] for item in descriptors):
        _invalid("skill_risk_too_low")
    if canonical_manifest_hash(
        skill_id=manifest.skill_id,
        version=manifest.version,
        description=manifest.description,
        allowed_capabilities=manifest.allowed_capabilities,
        max_steps=manifest.max_steps,
        risk_level=manifest.risk_level,
        timeout_seconds=manifest.timeout_seconds,
        result_budget_bytes=manifest.result_budget_bytes,
        input_schema=manifest.input_schema,
        output_schema=manifest.output_schema,
        instructions_hash=instructions_hash,
    ) != manifest.manifest_hash:
        _invalid("manifest_hash_mismatch")
    return ValidatedSkill(definition=definition, resolved_capabilities=descriptors)


def _validate_limits(
    max_steps: object,
    timeout_seconds: object,
    result_budget_bytes: object,
) -> None:
    if (
        isinstance(max_steps, bool)
        or not isinstance(max_steps, int)
        or not 1 <= max_steps <= _MAX_STEPS
    ):
        _invalid("invalid_max_steps")
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, int | float)
        or not math.isfinite(timeout_seconds)
        or not 0 < timeout_seconds <= _MAX_TIMEOUT_SECONDS
    ):
        _invalid("invalid_timeout")
    if (
        isinstance(result_budget_bytes, bool)
        or not isinstance(result_budget_bytes, int)
        or not 0 < result_budget_bytes <= _MAX_RESULT_BUDGET_BYTES
    ):
        _invalid("invalid_result_budget")


def _skill_risk(value: object) -> RiskLevel:
    if isinstance(value, str):
        try:
            return RiskLevel(value)
        except ValueError:
            pass
    _invalid("invalid_risk_level")


def _validate_refs(refs: object) -> None:
    if not isinstance(refs, tuple) or not refs:
        _invalid("invalid_allowed_capabilities")
    raw_refs = cast(tuple[object, ...], refs)
    typed_refs = tuple(item for item in raw_refs if isinstance(item, SkillCapabilityRef))
    if len(typed_refs) != len(refs):
        _invalid("invalid_allowed_capabilities")
    if not all(
        isinstance(item.capability_id, str)
        and item.capability_id
        and isinstance(item.capability_version, str)
        and item.capability_version
        for item in typed_refs
    ):
        _invalid("invalid_allowed_capabilities")
    keys = tuple((item.capability_id, item.capability_version) for item in typed_refs)
    if keys != tuple(sorted(keys)) or len(set(keys)) != len(keys):
        _invalid("invalid_allowed_capabilities")
    if len({item.capability_id for item in typed_refs}) != len(typed_refs):
        _invalid("invalid_allowed_capabilities")


def _resolve_descriptors(
    refs: tuple[SkillCapabilityRef, ...],
    catalog: CapabilityCatalog,
) -> tuple[CapabilityDescriptor, ...]:
    descriptors: list[CapabilityDescriptor] = []
    for reference in refs:
        try:
            definition = catalog.resolve(reference.capability_id, reference.capability_version)
        except UnknownCapabilityError:
            _invalid("unknown_allowed_capability")
        descriptors.append(definition.descriptor)
    return tuple(descriptors)


def _invalid(reason_code: str) -> NoReturn:
    raise InvalidSkillError(reason_code)
