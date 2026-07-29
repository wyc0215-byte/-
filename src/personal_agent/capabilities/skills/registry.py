"""Explicit-path loader for trusted standalone V2 static skills."""

from __future__ import annotations

import json
import math
import tomllib
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from typing import NoReturn

from .models import SkillCapabilityRef, SkillManifest, StaticSkillDefinition

_INSTRUCTIONS_MAX_BYTES = 64 * 1024
_SCALAR_FIELDS = frozenset(
    {
        "skill_id",
        "version",
        "description",
        "max_steps",
        "risk_level",
        "timeout_seconds",
        "result_budget_bytes",
    }
)
_TABLE_FIELDS = frozenset({"allowed_capabilities", "input_schema", "output_schema"})
_REQUIRED_FIELDS = _SCALAR_FIELDS | _TABLE_FIELDS


class UnknownSkillError(LookupError):
    """Raised when an exact skill ID/version is not registered."""


class StaticSkillRegistry:
    """Load only trusted, explicitly supplied static skill directories."""

    def __init__(self, skill_directories: tuple[Path, ...]) -> None:
        entries: dict[tuple[str, str], StaticSkillDefinition] = {}
        for directory in skill_directories:
            definition = self._load(directory)
            key = (definition.manifest.skill_id, definition.manifest.version)
            if key in entries:
                self._invalid(f"duplicate skill registration: {key[0]}@{key[1]}")
            entries[key] = definition
        self._entries = entries

    def resolve(self, skill_id: str, version: str) -> StaticSkillDefinition:
        try:
            return self._entries[(skill_id, version)]
        except KeyError as error:
            raise UnknownSkillError(f"unknown skill: {skill_id}@{version}") from error

    @classmethod
    def _load(cls, directory: Path) -> StaticSkillDefinition:
        cls._require_directory(directory)
        manifest_path = directory / "skill.toml"
        instructions_path = directory / "SKILL.md"
        cls._require_file(manifest_path)
        cls._require_file(instructions_path)

        try:
            manifest_bytes = manifest_path.read_bytes()
            instructions_bytes = instructions_path.read_bytes()
        except OSError as error:
            cls._invalid("unable to read required skill file", error)
        if len(instructions_bytes) > _INSTRUCTIONS_MAX_BYTES:
            cls._invalid("skill instructions exceed 64 KiB")

        try:
            manifest_data = tomllib.loads(manifest_bytes.decode("utf-8"))
            instructions = instructions_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            cls._invalid("skill files must be UTF-8", error)
        except tomllib.TOMLDecodeError as error:
            cls._invalid("invalid TOML manifest", error)

        manifest = cls._parse_manifest(manifest_data, instructions_bytes)
        return StaticSkillDefinition(
            manifest=manifest,
            instructions=instructions,
            source_directory=directory,
        )

    @classmethod
    def _parse_manifest(
        cls,
        manifest_data: object,
        instructions_bytes: bytes,
    ) -> SkillManifest:
        if not isinstance(manifest_data, dict):
            cls._invalid("invalid manifest mapping")
        if set(manifest_data) != _REQUIRED_FIELDS:
            cls._invalid("invalid manifest fields")

        skill_id = cls._string(manifest_data, "skill_id")
        version = cls._string(manifest_data, "version")
        description = cls._string(manifest_data, "description")
        risk_level = cls._string(manifest_data, "risk_level")
        max_steps = cls._integer(manifest_data, "max_steps")
        result_budget_bytes = cls._integer(manifest_data, "result_budget_bytes")
        timeout_seconds = cls._number(manifest_data, "timeout_seconds")
        allowed_capabilities = cls._capability_refs(manifest_data["allowed_capabilities"])
        input_schema = cls._schema(manifest_data["input_schema"], "input_schema")
        output_schema = cls._schema(manifest_data["output_schema"], "output_schema")
        instructions_hash = sha256(instructions_bytes).hexdigest()
        manifest_hash = cls._manifest_hash(
            skill_id=skill_id,
            version=version,
            description=description,
            allowed_capabilities=allowed_capabilities,
            max_steps=max_steps,
            risk_level=risk_level,
            timeout_seconds=timeout_seconds,
            result_budget_bytes=result_budget_bytes,
            input_schema=input_schema,
            output_schema=output_schema,
            instructions_hash=instructions_hash,
        )
        return SkillManifest(
            skill_id=skill_id,
            version=version,
            description=description,
            allowed_capabilities=allowed_capabilities,
            max_steps=max_steps,
            risk_level=risk_level,
            timeout_seconds=timeout_seconds,
            result_budget_bytes=result_budget_bytes,
            input_schema=input_schema,
            output_schema=output_schema,
            instructions_hash=instructions_hash,
            manifest_hash=manifest_hash,
        )

    @staticmethod
    def _require_directory(directory: Path) -> None:
        if directory.is_symlink():
            StaticSkillRegistry._invalid("skill directory must not be a symbolic link")
        if not directory.is_dir():
            StaticSkillRegistry._invalid("registered skill path must be a directory")

    @staticmethod
    def _require_file(path: Path) -> None:
        if path.is_symlink():
            StaticSkillRegistry._invalid("required skill file must not be a symbolic link")
        if not path.is_file():
            StaticSkillRegistry._invalid("missing required skill file")

    @staticmethod
    def _string(manifest: Mapping[str, object], field: str) -> str:
        value = manifest[field]
        if not isinstance(value, str):
            StaticSkillRegistry._invalid(f"invalid {field}")
        return value

    @staticmethod
    def _integer(manifest: Mapping[str, object], field: str) -> int:
        value = manifest[field]
        if isinstance(value, bool) or not isinstance(value, int):
            StaticSkillRegistry._invalid(f"invalid {field}")
        return value

    @staticmethod
    def _number(manifest: Mapping[str, object], field: str) -> float:
        value = manifest[field]
        if isinstance(value, bool) or not isinstance(value, int | float):
            StaticSkillRegistry._invalid(f"invalid {field}")
        return float(value)

    @classmethod
    def _capability_refs(cls, raw_capabilities: object) -> tuple[SkillCapabilityRef, ...]:
        if not isinstance(raw_capabilities, dict) or not all(
            isinstance(capability_id, str) and isinstance(version, str)
            for capability_id, version in raw_capabilities.items()
        ):
            cls._invalid("invalid allowed_capabilities")
        return tuple(
            SkillCapabilityRef(capability_id, version)
            for capability_id, version in sorted(raw_capabilities.items())
        )

    @classmethod
    def _schema(cls, value: object, field: str) -> Mapping[str, object]:
        if not isinstance(value, dict):
            cls._invalid(f"invalid {field}")
        return cls._json_mapping(value, field)

    @classmethod
    def _json_mapping(cls, value: Mapping[object, object], field: str) -> Mapping[str, object]:
        normalized: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                cls._invalid(f"invalid {field}")
            normalized[key] = cls._json_value(item, field)
        return normalized

    @classmethod
    def _json_value(cls, value: object, field: str) -> object:
        if value is None or isinstance(value, str | bool | int):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                cls._invalid(f"invalid {field}")
            return value
        if isinstance(value, list):
            return [cls._json_value(item, field) for item in value]
        if isinstance(value, dict):
            return cls._json_mapping(value, field)
        cls._invalid(f"invalid {field}")

    @staticmethod
    def _manifest_hash(
        *,
        skill_id: str,
        version: str,
        description: str,
        allowed_capabilities: tuple[SkillCapabilityRef, ...],
        max_steps: int,
        risk_level: str,
        timeout_seconds: float,
        result_budget_bytes: int,
        input_schema: Mapping[str, object],
        output_schema: Mapping[str, object],
        instructions_hash: str,
    ) -> str:
        manifest = {
            "allowed_capabilities": [
                {
                    "capability_id": item.capability_id,
                    "capability_version": item.capability_version,
                }
                for item in allowed_capabilities
            ],
            "description": description,
            "input_schema": input_schema,
            "max_steps": max_steps,
            "output_schema": output_schema,
            "result_budget_bytes": result_budget_bytes,
            "risk_level": risk_level,
            "skill_id": skill_id,
            "timeout_seconds": timeout_seconds,
            "version": version,
        }
        payload = {"instructions_hash": instructions_hash, "manifest": manifest}
        canonical = json.dumps(
            payload,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return sha256(canonical).hexdigest()

    @staticmethod
    def _invalid(message: str, cause: Exception | None = None) -> NoReturn:
        if cause is None:
            raise ValueError(message)
        raise ValueError(message) from cause
