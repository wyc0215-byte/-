from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.models import (
    CapabilityDefinition,
    CapabilityDescriptor,
    RawCapabilityResult,
    RiskLevel,
)
from personal_agent.capabilities.skills.models import (
    SkillCapabilityRef,
    SkillManifest,
    StaticSkillDefinition,
)
from personal_agent.capabilities.skills.registry import canonical_manifest_hash
from personal_agent.capabilities.skills.validator import InvalidSkillError, validate_skill


def descriptor(
    capability_id: str = "local.example",
    version: str = "1.0.0",
    risk_level: RiskLevel = RiskLevel.READ_ONLY,
    *,
    enabled: bool = True,
) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id=capability_id,
        version=version,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        risk_level=risk_level,
        policy_scope="local:example:read",
        timeout_seconds=1.0,
        result_budget_bytes=1024,
        preview_budget_bytes=128,
        external_item_budget_bytes=256,
        external_aggregate_budget_bytes=512,
        enabled=enabled,
    )


async def handle(_: object) -> RawCapabilityResult:
    return RawCapabilityResult(content={})


def catalog(*descriptors: CapabilityDescriptor) -> CapabilityCatalog:
    return CapabilityCatalog(
        tuple(CapabilityDefinition(item, handle) for item in descriptors)
    )


def definition(
    *,
    refs: tuple[SkillCapabilityRef, ...] = (SkillCapabilityRef("local.example", "1.0.0"),),
    risk_level: str = "read_only",
    max_steps: int = 1,
    timeout_seconds: float = 15.0,
    result_budget_bytes: int = 1024,
    instructions: str = "Use the governed capability only.\n",
) -> StaticSkillDefinition:
    instructions_hash = sha256(instructions.encode("utf-8")).hexdigest()
    manifest = SkillManifest(
        skill_id="skill.example",
        version="1.0.0",
        description="Run a bounded local capability.",
        allowed_capabilities=refs,
        max_steps=max_steps,
        risk_level=risk_level,
        timeout_seconds=timeout_seconds,
        result_budget_bytes=result_budget_bytes,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        instructions_hash=instructions_hash,
        manifest_hash=canonical_manifest_hash(
            skill_id="skill.example",
            version="1.0.0",
            description="Run a bounded local capability.",
            allowed_capabilities=refs,
            max_steps=max_steps,
            risk_level=risk_level,
            timeout_seconds=timeout_seconds,
            result_budget_bytes=result_budget_bytes,
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            instructions_hash=instructions_hash,
        ),
    )
    return StaticSkillDefinition(manifest, instructions, Path("v2_skills/example"))


def resign(definition: StaticSkillDefinition, **changes: object) -> StaticSkillDefinition:
    manifest = replace(definition.manifest, **changes)
    instructions_hash = sha256(definition.instructions.encode("utf-8")).hexdigest()
    try:
        manifest_hash = canonical_manifest_hash(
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
        )
    except ValueError:
        manifest_hash = manifest.manifest_hash
    manifest = replace(
        manifest,
        instructions_hash=instructions_hash,
        manifest_hash=manifest_hash,
    )
    return replace(definition, manifest=manifest)


def assert_reason(error: pytest.ExceptionInfo[InvalidSkillError], reason: str) -> None:
    assert error.value.reason_code == reason
    assert str(error.value) == reason


def test_validate_skill_returns_exact_resolved_descriptors() -> None:
    first = descriptor("local.first")
    second = descriptor("local.second")
    skill = definition(
        refs=(
            SkillCapabilityRef("local.first", "1.0.0"),
            SkillCapabilityRef("local.second", "1.0.0"),
        )
    )

    validated = validate_skill(skill, catalog(first, second))

    assert validated.definition is skill
    assert validated.manifest is skill.manifest
    assert validated.resolved_capabilities == (first, second)


@pytest.mark.parametrize(
    ("skill", "catalog_items", "reason"),
    [
        (
            definition(refs=(SkillCapabilityRef("local.missing", "1.0.0"),)),
            (descriptor(),),
            "unknown_allowed_capability",
        ),
        (definition(max_steps=0), (descriptor(),), "invalid_max_steps"),
        (definition(max_steps=9), (descriptor(),), "invalid_max_steps"),
        (
            definition(risk_level="read_only"),
            (descriptor(risk_level=RiskLevel.EXTERNAL_EFFECT),),
            "skill_risk_too_low",
        ),
        (definition(timeout_seconds=0), (descriptor(),), "invalid_timeout"),
        (definition(result_budget_bytes=0), (descriptor(),), "invalid_result_budget"),
    ],
)
def test_invalid_skill_fails_closed(
    skill: StaticSkillDefinition,
    catalog_items: tuple[CapabilityDescriptor, ...],
    reason: str,
) -> None:
    with pytest.raises(InvalidSkillError) as error:
        validate_skill(skill, catalog(*catalog_items))

    assert_reason(error, reason)


def test_validator_rejects_changed_instructions_or_manifest_with_stale_hashes() -> None:
    valid = definition()
    changed_instructions = replace(valid, instructions="changed instructions")
    changed_manifest = replace(valid, manifest=replace(valid.manifest, description="changed"))

    with pytest.raises(InvalidSkillError) as instructions_error:
        validate_skill(changed_instructions, catalog(descriptor()))
    with pytest.raises(InvalidSkillError) as manifest_error:
        validate_skill(changed_manifest, catalog(descriptor()))

    assert_reason(instructions_error, "instructions_hash_mismatch")
    assert_reason(manifest_error, "manifest_hash_mismatch")


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"timeout_seconds": float("nan")}, "invalid_timeout"),
        ({"timeout_seconds": float("inf")}, "invalid_timeout"),
        ({"timeout_seconds": True}, "invalid_timeout"),
        ({"result_budget_bytes": True}, "invalid_result_budget"),
        ({"result_budget_bytes": 4 * 1024 * 1024 + 1}, "invalid_result_budget"),
        ({"risk_level": "invalid"}, "invalid_risk_level"),
        ({"allowed_capabilities": ()}, "invalid_allowed_capabilities"),
        (
            {"allowed_capabilities": (SkillCapabilityRef("", "1.0.0"),)},
            "invalid_allowed_capabilities",
        ),
        (
            {
                "allowed_capabilities": (
                    SkillCapabilityRef("local.z", "1.0.0"),
                    SkillCapabilityRef("local.a", "1.0.0"),
                )
            },
            "invalid_allowed_capabilities",
        ),
        (
            {
                "allowed_capabilities": (
                    SkillCapabilityRef("local.example", "1.0.0"),
                    SkillCapabilityRef("local.example", "2.0.0"),
                )
            },
            "invalid_allowed_capabilities",
        ),
    ],
)
def test_validator_rejects_invalid_signed_boundaries(
    changes: dict[str, object], reason: str
) -> None:
    skill = resign(definition(), **changes)

    with pytest.raises(InvalidSkillError) as error:
        validate_skill(skill, catalog(descriptor()))

    assert_reason(error, reason)


def test_validator_rejects_disabled_or_version_mismatched_capability() -> None:
    disabled = descriptor(enabled=False)
    wrong_version = definition(refs=(SkillCapabilityRef("local.example", "2.0.0"),))

    with pytest.raises(InvalidSkillError) as disabled_error:
        validate_skill(definition(), catalog(disabled))
    with pytest.raises(InvalidSkillError) as version_error:
        validate_skill(wrong_version, catalog(descriptor()))

    assert_reason(disabled_error, "unknown_allowed_capability")
    assert_reason(version_error, "unknown_allowed_capability")


def test_higher_skill_risk_is_valid_and_schema_tampering_is_detected() -> None:
    higher_risk = definition(risk_level="destructive")
    assert validate_skill(higher_risk, catalog(descriptor())).manifest is higher_risk.manifest

    tampered = definition()
    assert isinstance(tampered.manifest.input_schema, dict)
    tampered.manifest.input_schema["type"] = "array"
    with pytest.raises(InvalidSkillError) as error:
        validate_skill(tampered, catalog(descriptor()))

    assert_reason(error, "manifest_hash_mismatch")
