"""Explicit-path loader for the single static V1 skill."""

import re
import tomllib
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import NoReturn

from personal_agent.application.tool_policy import ToolPolicy
from personal_agent.domain.enums import PolicyDecision, RiskLevel
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.tools.registry import ToolRegistry

_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
_RISK_ORDER = {
    RiskLevel.READ_ONLY: 0,
    RiskLevel.REVERSIBLE_WRITE: 1,
    RiskLevel.EXTERNAL_EFFECT: 2,
    RiskLevel.DESTRUCTIVE: 3,
}


@dataclass(frozen=True)
class StaticSkill:
    name: str
    version: str
    description: str
    allowed_tools: tuple[str, ...]
    max_steps: int
    risk_level: RiskLevel
    instructions: str
    content_hash: str


class StaticSkillRegistry:
    """Load only caller-supplied version-controlled Skill directories."""

    def __init__(
        self,
        skill_directories: tuple[Path, ...],
        tools: ToolRegistry,
        policy: ToolPolicy,
    ) -> None:
        self._tools = tools
        self._policy = policy
        loaded = [self._load(path) for path in skill_directories]
        self._skills = {skill.name: skill for skill in loaded}
        if len(self._skills) != len(loaded):
            raise DomainError(ErrorCode.TOOL_DENIED, "duplicate skill name")

    def _load(self, directory: Path) -> StaticSkill:
        try:
            manifest_bytes = (directory / "skill.toml").read_bytes()
            manifest = tomllib.loads(manifest_bytes.decode("utf-8"))
            instructions = (directory / "SKILL.md").read_text(encoding="utf-8")
            name = manifest["name"]
            version = manifest["version"]
            description = manifest["description"]
            raw_tools = manifest["allowed_tools"]
            max_steps = manifest["max_steps"]
            risk_level = RiskLevel(manifest["risk_level"])
        except (
            OSError,
            UnicodeDecodeError,
            KeyError,
            TypeError,
            ValueError,
            tomllib.TOMLDecodeError,
        ):
            self._deny("invalid skill manifest")
        if name != "workspace_summary":
            self._deny("V1 only allows workspace_summary")
        if not isinstance(version, str) or _VERSION_PATTERN.fullmatch(version) is None:
            self._deny("invalid skill version")
        if not isinstance(description, str) or not description.strip():
            self._deny("invalid skill description")
        if (
            not isinstance(raw_tools, list)
            or not raw_tools
            or not all(isinstance(item, str) for item in raw_tools)
            or len(set(raw_tools)) != len(raw_tools)
        ):
            self._deny("invalid skill tool list")
        if not isinstance(max_steps, int) or not 1 <= max_steps <= 8:
            self._deny("invalid skill max_steps")
        allowed_tools = tuple(raw_tools)
        definitions = []
        for tool_name in allowed_tools:
            try:
                definition = self._tools.get(tool_name)
            except DomainError:
                self._deny("skill references unknown tool")
            if (
                self._policy.decide(tool_name, "总结工作目录")
                is not PolicyDecision.ALLOW
            ):
                self._deny("skill references disallowed tool")
            definitions.append(definition)
        highest_risk = max(
            (definition.risk_level for definition in definitions),
            key=_RISK_ORDER.__getitem__,
        )
        if risk_level is not highest_risk:
            self._deny("skill risk does not match tool risk")
        content_hash = sha256(manifest_bytes + b"\0" + instructions.encode("utf-8")).hexdigest()
        return StaticSkill(
            name=name,
            version=version,
            description=description,
            allowed_tools=allowed_tools,
            max_steps=max_steps,
            risk_level=risk_level,
            instructions=instructions,
            content_hash=content_hash,
        )

    def resolve(self, name: str, user_content: str) -> StaticSkill:
        skill = self._skills.get(name)
        if skill is None:
            self._deny("unknown skill")
        for tool_name in skill.allowed_tools:
            if self._policy.decide(tool_name, user_content) is not PolicyDecision.ALLOW:
                self._deny("skill tool denied for request")
        return skill

    @staticmethod
    def _deny(message: str) -> NoReturn:
        raise DomainError(ErrorCode.TOOL_DENIED, message)
