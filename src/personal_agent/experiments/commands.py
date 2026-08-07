"""Immutable, allowlisted validation-command definitions and resolution."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import Never

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import (
    CommandCategory,
    CommandEvidence,
    ExperimentBudget,
    canonical_hash,
    validate_identifier,
    validate_relative_project_path,
)

_FORBIDDEN_EXECUTABLE_SUFFIXES = {".bat", ".cmd", ".ps1", ".vbs", ".js"}
_FORBIDDEN_EXECUTABLE_NAMES = {
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "wscript.exe",
    "cscript.exe",
    "mshta.exe",
    "pip.exe",
    "npm.exe",
    "pnpm.exe",
    "yarn.exe",
    "winget.exe",
    "choco.exe",
    "msiexec.exe",
}
_ALLOWED_PYTHON_MODULES = {"pytest", "ruff", "mypy", "build"}


class PlaceholderKind(StrEnum):
    RELATIVE_PATH = "relative_path"


@dataclass(frozen=True)
class PlaceholderSpec:
    name: str
    kind: PlaceholderKind
    max_length: int = 240

    def __post_init__(self) -> None:
        validate_identifier(self.name, "placeholder name")
        if self.max_length <= 0:
            _raise(
                ExperimentContractErrorCode.INVALID_BUDGET,
                "placeholder max length must be positive",
            )


@dataclass(frozen=True)
class CommandSpec:
    command_id: str
    version: str
    category: CommandCategory
    executable: Path
    argv_template: tuple[str, ...]
    placeholders: tuple[PlaceholderSpec, ...]
    cwd_relative_path: str
    timeout_ms: int
    max_output_bytes: int
    interpreter_exception: bool = False
    enabled: bool = True

    def __post_init__(self) -> None:
        validate_identifier(self.command_id, "command_id")
        validate_identifier(self.version, "version")
        if not self.argv_template:
            _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "argv template must not be empty")
        if self.timeout_ms <= 0 or self.max_output_bytes <= 0:
            _raise(ExperimentContractErrorCode.INVALID_BUDGET, "command limits must be positive")
        object.__setattr__(
            self,
            "cwd_relative_path",
            validate_relative_project_path(self.cwd_relative_path, "cwd_relative_path"),
        )
        if len({item.name for item in self.placeholders}) != len(self.placeholders):
            _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "placeholder names must be unique")
        executable = self.executable.resolve(strict=True)
        if not executable.is_file() or executable.is_symlink():
            _raise(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "executable must be a regular trusted file",
            )
        name = executable.name.casefold()
        if (
            executable.suffix.casefold() in _FORBIDDEN_EXECUTABLE_SUFFIXES
            or name in _FORBIDDEN_EXECUTABLE_NAMES
        ):
            _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "executable is forbidden")
        if self.interpreter_exception:
            self._validate_python_exception(executable)
        elif name.startswith(("python", "node", "ruby", "perl", "java")):
            _raise(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "interpreter requires explicit exception",
            )
        object.__setattr__(self, "executable", executable)
        self._validate_template()

    def _validate_python_exception(self, executable: Path) -> None:
        if not executable.name.casefold().startswith("python"):
            _raise(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "only trusted Python can use interpreter exception",
            )
        if len(self.argv_template) < 2 or self.argv_template[0] != "-m":
            _raise(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "Python exception requires fixed -m module",
            )
        if self.argv_template[1] not in _ALLOWED_PYTHON_MODULES:
            _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "Python module is not allowlisted")

    def _validate_template(self) -> None:
        expected = {item.name for item in self.placeholders}
        referenced: set[str] = set()
        for token in self.argv_template:
            if "{" in token or "}" in token:
                if not (token.startswith("{") and token.endswith("}") and token.count("{") == 1):
                    _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "invalid placeholder token")
                referenced.add(token[1:-1])
        if referenced != expected:
            _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "template and placeholders differ")


@dataclass(frozen=True)
class ResolvedCommand:
    spec: CommandSpec
    argv: tuple[str, ...]
    cwd_relative_path: str
    timeout_ms: int
    max_output_bytes: int
    registry_snapshot_hash: str
    command_plan_hash: str
    argv_hash: str

    @property
    def evidence(self) -> CommandEvidence:
        return CommandEvidence(
            self.spec.command_id,
            self.command_plan_hash,
            self.argv_hash,
            self.cwd_relative_path,
            self.spec.category,
        )


class CommandRegistry:
    """A trusted, process-local registry; no project or model input can extend it."""

    def __init__(self, specs: tuple[CommandSpec, ...]) -> None:
        if not specs or len({(item.command_id, item.version) for item in specs}) != len(specs):
            _raise(ExperimentContractErrorCode.INVALID_SCHEMA, "registry entries must be unique")
        self._specs = {(item.command_id, item.version): item for item in specs}
        self._snapshot_hash = canonical_hash(
            {
                "commands": [
                    {
                        "id": item.command_id,
                        "version": item.version,
                        "category": item.category.value,
                        "executable": str(item.executable),
                        "executable_sha256": _file_hash(item.executable),
                        "argv": list(item.argv_template),
                        "cwd": item.cwd_relative_path,
                        "timeout_ms": item.timeout_ms,
                        "max_output_bytes": item.max_output_bytes,
                    }
                    for item in sorted(specs, key=lambda value: (value.command_id, value.version))
                ]
            }
        )

    @property
    def snapshot_hash(self) -> str:
        return self._snapshot_hash

    def resolve(
        self,
        command_id: str,
        version: str,
        arguments: Mapping[str, str],
        budget: ExperimentBudget,
    ) -> ResolvedCommand:
        spec = self._specs.get((command_id, version))
        if spec is None:
            _raise(ExperimentContractErrorCode.COMMAND_UNREGISTERED, "command is not registered")
        if not spec.enabled:
            _raise(ExperimentContractErrorCode.COMMAND_UNREGISTERED, "command is disabled")
        values = self._validate_arguments(spec, arguments)
        argv = tuple(
            values.get(token[1:-1], token) if token.startswith("{") else token
            for token in spec.argv_template
        )
        timeout_ms = min(spec.timeout_ms, budget.command_timeout_ms, budget.total_timeout_ms)
        output_limit = min(spec.max_output_bytes, budget.max_output_bytes)
        plan_hash = canonical_hash(
            {
                "registry": self.snapshot_hash,
                "command_id": spec.command_id,
                "version": spec.version,
                "argv": list(argv),
                "cwd": spec.cwd_relative_path,
                "timeout_ms": timeout_ms,
                "max_output_bytes": output_limit,
            }
        )
        argv_hash = sha256("\0".join(argv).encode()).hexdigest()
        return ResolvedCommand(
            spec,
            argv,
            spec.cwd_relative_path,
            timeout_ms,
            output_limit,
            self.snapshot_hash,
            plan_hash,
            argv_hash,
        )

    @staticmethod
    def _validate_arguments(spec: CommandSpec, arguments: Mapping[str, str]) -> dict[str, str]:
        allowed = {item.name: item for item in spec.placeholders}
        if set(arguments) != set(allowed):
            _raise(ExperimentContractErrorCode.COMMAND_ARGUMENT_INVALID, "command arguments differ")
        resolved: dict[str, str] = {}
        for name, value in arguments.items():
            rule = allowed[name]
            if (
                not isinstance(value, str)
                or len(value) > rule.max_length
                or value.startswith("-")
                or "{" in value
                or "}" in value
            ):
                _raise(
                    ExperimentContractErrorCode.COMMAND_ARGUMENT_INVALID, "invalid command argument"
                )
            if rule.kind is PlaceholderKind.RELATIVE_PATH:
                resolved[name] = validate_relative_project_path(value, name)
        return resolved


def _file_hash(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _raise(code: ExperimentContractErrorCode, message: str) -> Never:
    raise ExperimentContractError(code, message)
