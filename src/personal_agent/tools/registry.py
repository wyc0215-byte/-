"""Static registry for the five V1 tools."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from personal_agent.application.tool_policy import ToolPolicy
from personal_agent.domain.enums import ExecutionMode, PolicyDecision, RiskLevel
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.tools.clock import current_time
from personal_agent.tools.memory_tools import MemoryTools, MemoryToolService
from personal_agent.tools.safe_files import SafeFileTools

ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    risk_level: RiskLevel
    timeout_seconds: int
    idempotent: bool
    required_permissions: tuple[str, ...]
    audit_policy: str
    handler: ToolHandler


def _required_text(arguments: Mapping[str, Any], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise DomainError(ErrorCode.INVALID_INPUT, f"{key} is required")
    return value


class ToolRegistry:
    def __init__(
        self,
        definitions: Sequence[ToolDefinition],
        policy: ToolPolicy,
    ) -> None:
        self._definitions = {definition.name: definition for definition in definitions}
        if len(self._definitions) != len(definitions):
            raise ValueError("duplicate tool name")
        self._policy = policy

    def has(self, name: str) -> bool:
        return name in self._definitions

    def get(self, name: str) -> ToolDefinition:
        definition = self._definitions.get(name)
        if definition is None:
            raise DomainError(ErrorCode.TOOL_DENIED, "unknown tool")
        return definition

    def for_request(
        self,
        mode: ExecutionMode,
        user_content: str,
        *,
        requested_names: Sequence[str] | None = None,
    ) -> tuple[ToolDefinition, ...]:
        if mode is ExecutionMode.DIRECT:
            return ()
        names = (
            tuple(requested_names)
            if requested_names is not None
            else self._policy.relevant_tools(user_content)
        )
        selected: list[ToolDefinition] = []
        for name in names:
            definition = self.get(name)
            if self._policy.decide(name, user_content) is not PolicyDecision.ALLOW:
                raise DomainError(ErrorCode.TOOL_DENIED, "tool is not allowed")
            selected.append(definition)
        return tuple(selected)

    async def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.get(name).handler(arguments)


def build_default_registry(
    workspace_root: Path,
    memory_service: MemoryToolService,
    policy: ToolPolicy,
) -> ToolRegistry:
    files = SafeFileTools(workspace_root)
    memories = MemoryTools(memory_service)

    async def run_current_time(arguments: dict[str, Any]) -> dict[str, Any]:
        timezone = arguments.get("timezone", "UTC")
        if not isinstance(timezone, str):
            raise DomainError(ErrorCode.INVALID_INPUT, "timezone must be text")
        return await current_time(timezone)

    async def run_list_directory(arguments: dict[str, Any]) -> dict[str, Any]:
        path = arguments.get("path", ".")
        if not isinstance(path, str):
            raise DomainError(ErrorCode.INVALID_INPUT, "path must be text")
        return await files.list_directory(path)

    async def run_read_text_file(arguments: dict[str, Any]) -> dict[str, Any]:
        return await files.read_text_file(_required_text(arguments, "path"))

    async def run_remember_fact(arguments: dict[str, Any]) -> dict[str, Any]:
        return await memories.remember_fact(
            user_id=_required_text(arguments, "user_id"),
            key=_required_text(arguments, "key"),
            value=_required_text(arguments, "value"),
            source_message_id=_required_text(arguments, "source_message_id"),
            user_content=_required_text(arguments, "user_content"),
        )

    async def run_request_forget(arguments: dict[str, Any]) -> dict[str, Any]:
        return await memories.request_forget_fact(
            user_id=_required_text(arguments, "user_id"),
            memory_id=_required_text(arguments, "memory_id"),
        )

    object_schema = {"type": "object"}
    definitions = (
        ToolDefinition(
            name="current_time",
            description="Return the current time in an IANA timezone.",
            input_schema={
                "type": "object",
                "properties": {"timezone": {"type": "string"}},
                "additionalProperties": False,
            },
            output_schema=object_schema,
            risk_level=RiskLevel.READ_ONLY,
            timeout_seconds=5,
            idempotent=True,
            required_permissions=(),
            audit_policy="metadata_only",
            handler=run_current_time,
        ),
        ToolDefinition(
            name="list_directory",
            description="List one directory under the configured workspace.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "additionalProperties": False,
            },
            output_schema=object_schema,
            risk_level=RiskLevel.READ_ONLY,
            timeout_seconds=5,
            idempotent=True,
            required_permissions=("workspace_read",),
            audit_policy="relative_path_only",
            handler=run_list_directory,
        ),
        ToolDefinition(
            name="read_text_file",
            description="Read one UTF-8 text file under the configured workspace.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
            output_schema=object_schema,
            risk_level=RiskLevel.READ_ONLY,
            timeout_seconds=5,
            idempotent=True,
            required_permissions=("workspace_read",),
            audit_policy="relative_path_only",
            handler=run_read_text_file,
        ),
        ToolDefinition(
            name="remember_fact",
            description="Store one explicit, non-sensitive user fact.",
            input_schema={
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                    "source_message_id": {"type": "string"},
                    "user_content": {"type": "string"},
                },
                "required": [
                    "user_id",
                    "key",
                    "value",
                    "source_message_id",
                    "user_content",
                ],
                "additionalProperties": False,
            },
            output_schema=object_schema,
            risk_level=RiskLevel.REVERSIBLE_WRITE,
            timeout_seconds=5,
            idempotent=True,
            required_permissions=("explicit_memory_write",),
            audit_policy="metadata_only",
            handler=run_remember_fact,
        ),
        ToolDefinition(
            name="request_forget_fact",
            description="Create a one-time confirmation request without deleting memory.",
            input_schema={
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "memory_id": {"type": "string"},
                },
                "required": ["user_id", "memory_id"],
                "additionalProperties": False,
            },
            output_schema=object_schema,
            risk_level=RiskLevel.DESTRUCTIVE,
            timeout_seconds=5,
            idempotent=False,
            required_permissions=("memory_delete_request",),
            audit_policy="metadata_only",
            handler=run_request_forget,
        ),
    )
    return ToolRegistry(definitions, policy)
