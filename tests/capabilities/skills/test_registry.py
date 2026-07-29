import json
import os
from hashlib import sha256
from pathlib import Path

import pytest

from personal_agent.capabilities.skills import (
    SkillCapabilityRef,
    StaticSkillRegistry,
    UnknownSkillError,
)


def manifest_text(
    *,
    skill_id: str = "skill.example",
    version: str = "1.0.0",
    capability_lines: tuple[str, ...] = ('"local.example" = "1.0.0"',),
    extra: str = "",
) -> str:
    return "\n".join(
        (
            f'skill_id = "{skill_id}"',
            f'version = "{version}"',
            'description = "Run a bounded local capability."',
            "max_steps = 1",
            'risk_level = "read_only"',
            "timeout_seconds = 15.0",
            "result_budget_bytes = 1024",
            extra,
            "[allowed_capabilities]",
            *capability_lines,
            "[input_schema]",
            'type = "object"',
            "[output_schema]",
            'type = "object"',
        )
    )


def write_skill(
    directory: Path,
    *,
    manifest: bytes | None = None,
    instructions: bytes = b"Use the governed capability only.\n",
    skill_id: str = "skill.example",
    version: str = "1.0.0",
    capability_lines: tuple[str, ...] = ('"local.example" = "1.0.0"',),
) -> Path:
    directory.mkdir(parents=True)
    (directory / "skill.toml").write_bytes(
        manifest
        if manifest is not None
        else manifest_text(
            skill_id=skill_id,
            version=version,
            capability_lines=capability_lines,
        ).encode()
    )
    (directory / "SKILL.md").write_bytes(instructions)
    return directory


def expected_manifest_hash(
    *,
    instructions_hash: str,
    capability_refs: tuple[SkillCapabilityRef, ...],
) -> str:
    manifest = {
        "allowed_capabilities": [
            {
                "capability_id": item.capability_id,
                "capability_version": item.capability_version,
            }
            for item in capability_refs
        ],
        "description": "Run a bounded local capability.",
        "input_schema": {"type": "object"},
        "max_steps": 1,
        "output_schema": {"type": "object"},
        "result_budget_bytes": 1024,
        "risk_level": "read_only",
        "skill_id": "skill.example",
        "timeout_seconds": 15.0,
        "version": "1.0.0",
    }
    payload = {"instructions_hash": instructions_hash, "manifest": manifest}
    return sha256(
        json.dumps(
            payload,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()


def test_registry_loads_only_explicit_directories(tmp_path: Path) -> None:
    registered = write_skill(tmp_path / "registered", skill_id="skill.registered")
    write_skill(tmp_path / "unlisted", skill_id="skill.unlisted")
    registry = StaticSkillRegistry((registered,))

    assert registry.resolve("skill.registered", "1.0.0").manifest.skill_id == "skill.registered"
    with pytest.raises(UnknownSkillError):
        registry.resolve("skill.unlisted", "1.0.0")


def test_registry_requires_exact_skill_version(tmp_path: Path) -> None:
    registry = StaticSkillRegistry((write_skill(tmp_path / "registered"),))

    with pytest.raises(UnknownSkillError):
        registry.resolve("skill.example", "2.0.0")


def test_registry_constructs_definition_with_reproducible_hashes(tmp_path: Path) -> None:
    instructions = b"Use the governed capability only.\r\n"
    skill_dir = write_skill(
        tmp_path / "registered",
        instructions=instructions,
        capability_lines=(
            '"local.second" = "2.0.0"',
            '"local.first" = "1.0.0"',
        ),
    )
    definition = StaticSkillRegistry((skill_dir,)).resolve("skill.example", "1.0.0")
    refs = (
        SkillCapabilityRef("local.first", "1.0.0"),
        SkillCapabilityRef("local.second", "2.0.0"),
    )

    assert definition.source_directory == skill_dir
    assert definition.instructions == instructions.decode("utf-8")
    assert definition.manifest.allowed_capabilities == refs
    assert definition.manifest.instructions_hash == sha256(instructions).hexdigest()
    assert definition.manifest.manifest_hash == expected_manifest_hash(
        instructions_hash=definition.manifest.instructions_hash,
        capability_refs=refs,
    )


def test_registry_normalizes_capability_order(tmp_path: Path) -> None:
    first = write_skill(
        tmp_path / "first",
        capability_lines=(
            '"local.second" = "2.0.0"',
            '"local.first" = "1.0.0"',
        ),
    )
    second = write_skill(
        tmp_path / "second",
        capability_lines=(
            '"local.first" = "1.0.0"',
            '"local.second" = "2.0.0"',
        ),
    )

    first_definition = StaticSkillRegistry((first,)).resolve("skill.example", "1.0.0")
    second_definition = StaticSkillRegistry((second,)).resolve("skill.example", "1.0.0")

    assert first_definition.manifest.manifest_hash == second_definition.manifest.manifest_hash


def test_registry_hashes_exact_instruction_bytes(tmp_path: Path) -> None:
    first = write_skill(tmp_path / "first", instructions=b"Use the governed capability only.\n")
    second = write_skill(tmp_path / "second", instructions=b"Use the governed capability only.")

    first_definition = StaticSkillRegistry((first,)).resolve("skill.example", "1.0.0")
    second_definition = StaticSkillRegistry((second,)).resolve("skill.example", "1.0.0")

    assert (
        first_definition.manifest.instructions_hash
        != second_definition.manifest.instructions_hash
    )
    assert first_definition.manifest.manifest_hash != second_definition.manifest.manifest_hash


def test_registry_rejects_duplicate_identity(tmp_path: Path) -> None:
    first = write_skill(tmp_path / "first")
    second = write_skill(tmp_path / "second")

    with pytest.raises(ValueError, match="duplicate skill registration"):
        StaticSkillRegistry((first, second))


@pytest.mark.parametrize(
    ("manifest", "reason"),
    [
        (
            manifest_text().replace('description = "Run a bounded local capability."\n', ""),
            "fields",
        ),
        (manifest_text(extra='unexpected = "field"'), "fields"),
        (b"not = [valid", "invalid TOML"),
        (manifest_text().replace("max_steps = 1", "max_steps = true"), "max_steps"),
        (
            manifest_text().replace('"local.example" = "1.0.0"', '"local.example" = 1'),
            "allowed_capabilities",
        ),
        (
            manifest_text()
            .replace("\n[allowed_capabilities]", '\ninput_schema = "bad"\n[allowed_capabilities]')
            .replace('[input_schema]\ntype = "object"\n', ""),
            "input_schema",
        ),
    ],
)
def test_registry_rejects_invalid_manifest_shape(
    tmp_path: Path,
    manifest: str | bytes,
    reason: str,
) -> None:
    raw_manifest = manifest.encode("utf-8") if isinstance(manifest, str) else manifest

    with pytest.raises(ValueError, match=reason):
        StaticSkillRegistry((write_skill(tmp_path / "invalid", manifest=raw_manifest),))


def test_registry_rejects_invalid_utf8_and_oversized_instructions(tmp_path: Path) -> None:
    invalid_manifest = write_skill(tmp_path / "invalid-manifest", manifest=b"\xff")
    invalid_instructions = write_skill(tmp_path / "invalid-instructions", instructions=b"\xff")
    oversized = write_skill(tmp_path / "oversized", instructions=b"a" * (64 * 1024 + 1))

    with pytest.raises(ValueError, match="UTF-8"):
        StaticSkillRegistry((invalid_manifest,))
    with pytest.raises(ValueError, match="UTF-8"):
        StaticSkillRegistry((invalid_instructions,))
    with pytest.raises(ValueError, match="64 KiB"):
        StaticSkillRegistry((oversized,))


@pytest.mark.parametrize("missing", ("skill.toml", "SKILL.md"))
def test_registry_rejects_missing_required_files(tmp_path: Path, missing: str) -> None:
    skill_dir = write_skill(tmp_path / "missing")
    (skill_dir / missing).unlink()

    with pytest.raises(ValueError, match="required skill file"):
        StaticSkillRegistry((skill_dir,))


def test_registry_rejects_symlinked_directory_and_files(tmp_path: Path) -> None:
    target = write_skill(tmp_path / "target")
    linked_directory = tmp_path / "linked-directory"
    linked_file = write_skill(tmp_path / "linked-file")
    (linked_file / "SKILL.md").unlink()

    try:
        os.symlink(target, linked_directory, target_is_directory=True)
        os.symlink(target / "SKILL.md", linked_file / "SKILL.md")
    except OSError:
        pytest.skip("symbolic links are unavailable in this environment")

    with pytest.raises(ValueError, match="symbolic link"):
        StaticSkillRegistry((linked_directory,))
    with pytest.raises(ValueError, match="symbolic link"):
        StaticSkillRegistry((linked_file,))
