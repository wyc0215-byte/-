from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from personal_agent.application.tool_policy import ToolPolicy
from personal_agent.domain.enums import ExecutionMode
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import ContextBundle, RuntimeRequest, RuntimeResult
from personal_agent.tools.registry import build_default_registry


class StubMemoryService:
    async def remember_explicit(self, **kwargs: str) -> object:
        return object()

    async def request_forget(self, user_id: str, memory_id: str) -> str:
        return "generated-token"


@dataclass
class FakeTextBlock:
    text: str


@dataclass
class FakeToolBlock:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class FakeAssistantMessage:
    content: list[object]


@dataclass
class FakeResultMessage:
    result: str | None
    session_id: str
    is_error: bool = False


def _request(
    mode: ExecutionMode,
    content: str,
    *,
    skill_name: str | None = None,
    skill_version: str | None = None,
    skill_instructions: str | None = None,
) -> RuntimeRequest:
    return RuntimeRequest(
        run_id="run-a",
        message_id="message-a",
        user_id="user-a",
        session_id="session-a",
        mode=mode,
        user_content=content,
        context=ContextBundle(
            user_profile=(),
            session_summary="",
            recent_messages=(),
            estimated_tokens=8,
        ),
        skill_name=skill_name,
        skill_version=skill_version,
        skill_instructions=skill_instructions,
    )


def _runtime(tmp_path: Path, query_function: object | None = None) -> object:
    from personal_agent.runtime.claude_runtime import ClaudeAgentRuntime

    registry = build_default_registry(tmp_path, StubMemoryService(), ToolPolicy())
    return ClaudeAgentRuntime(
        tools=registry,
        model="claude-test-model",
        workspace_root=tmp_path,
        query_function=query_function,
    )


def test_direct_registers_no_tool_or_skill_and_disables_builtins(tmp_path: Path) -> None:
    from personal_agent.runtime.claude_runtime import ClaudeAgentRuntime

    runtime = _runtime(tmp_path)
    assert isinstance(runtime, ClaudeAgentRuntime)

    options = runtime.build_options(_request(ExecutionMode.DIRECT, "hello"))

    assert options.tools == []
    assert options.allowed_tools == []
    assert options.mcp_servers == {}
    assert options.skills == []
    assert options.setting_sources == []
    assert options.max_turns == 8
    assert {
        "Bash",
        "Read",
        "Write",
        "Edit",
        "Glob",
        "Grep",
        "WebFetch",
        "WebSearch",
    }.issubset(options.disallowed_tools)


def test_react_registers_only_tools_allowed_for_request(tmp_path: Path) -> None:
    from personal_agent.runtime.claude_runtime import ClaudeAgentRuntime

    runtime = _runtime(tmp_path)
    assert isinstance(runtime, ClaudeAgentRuntime)

    options = runtime.build_options(_request(ExecutionMode.REACT, "现在几点？"))

    assert options.allowed_tools == ["mcp__personal_agent__current_time"]
    assert set(options.mcp_servers) == {"personal_agent"}


def test_workspace_summary_injects_fixed_skill_and_two_read_tools(tmp_path: Path) -> None:
    from personal_agent.runtime.claude_runtime import ClaudeAgentRuntime

    runtime = _runtime(tmp_path)
    assert isinstance(runtime, ClaudeAgentRuntime)
    request = _request(
        ExecutionMode.REACT,
        "总结工作目录",
        skill_name="workspace_summary",
        skill_version="1.0.0",
        skill_instructions="fixed instructions",
    )

    options = runtime.build_options(request)

    assert options.allowed_tools == [
        "mcp__personal_agent__list_directory",
        "mcp__personal_agent__read_text_file",
    ]
    assert "workspace_summary@1.0.0" in str(options.system_prompt)
    assert "fixed instructions" in str(options.system_prompt)


@pytest.mark.asyncio
async def test_sdk_messages_are_converted_without_real_model(tmp_path: Path) -> None:
    async def fake_query(
        *,
        prompt: str,
        options: object,
    ) -> AsyncIterator[object]:
        assert prompt == "现在几点？"
        assert options is not None
        yield FakeAssistantMessage(
            [
                FakeTextBlock("It is noon."),
                FakeToolBlock("tool-1", "mcp__personal_agent__current_time", {}),
            ]
        )
        yield FakeResultMessage(result="done", session_id="provider-session")

    runtime = _runtime(tmp_path, fake_query)

    result = await runtime.run(_request(ExecutionMode.REACT, "现在几点？"))  # type: ignore[attr-defined]

    assert result.content == "It is noon."
    assert result.provider_session_id == "provider-session"
    assert result.tool_events == (
        {
            "tool_use_id": "tool-1",
            "name": "mcp__personal_agent__current_time",
            "input": {},
        },
    )


@pytest.mark.asyncio
async def test_runtime_reports_only_registered_tool_metadata(tmp_path: Path) -> None:
    from personal_agent.domain.enums import ProgressStage, RiskLevel
    from personal_agent.domain.models import ProgressEvent

    async def fake_query(
        *,
        prompt: str,
        options: object,
    ) -> AsyncIterator[object]:
        del prompt, options
        yield FakeAssistantMessage(
            [
                FakeToolBlock(
                    "tool-1",
                    "mcp__personal_agent__current_time",
                    {"timezone": "Asia/Shanghai", "secret": "must-not-escape"},
                )
            ]
        )
        yield FakeAssistantMessage([FakeTextBlock("done")])
        yield FakeResultMessage(result="done", session_id="provider-session")

    runtime = _runtime(tmp_path, fake_query)
    events: list[ProgressEvent] = []

    await runtime.run(  # type: ignore[attr-defined]
        _request(ExecutionMode.REACT, "现在几点？"),
        progress=events.append,
    )

    assert [(event.stage, event.tool_name, event.tool_risk) for event in events] == [
        (
            ProgressStage.EXECUTING_TOOL,
            "current_time",
            RiskLevel.READ_ONLY,
        ),
        (ProgressStage.CALLING_MODEL, None, None),
    ]
    assert "Asia/Shanghai" not in repr(events)
    assert "must-not-escape" not in repr(events)


@pytest.mark.asyncio
async def test_sdk_exception_becomes_domain_error(tmp_path: Path) -> None:
    async def failing_query(
        *,
        prompt: str,
        options: object,
    ) -> AsyncIterator[object]:
        if prompt and options:
            raise RuntimeError("transport failed")
        yield

    runtime = _runtime(tmp_path, failing_query)

    with pytest.raises(DomainError) as raised:
        await runtime.run(_request(ExecutionMode.DIRECT, "hello"))  # type: ignore[attr-defined]

    assert raised.value.code is ErrorCode.RUNTIME_UNAVAILABLE


@pytest.mark.asyncio
async def test_fake_runtime_is_deterministic_and_network_free() -> None:
    from personal_agent.runtime.fake_runtime import FakeAgentRuntime

    runtime = FakeAgentRuntime(RuntimeResult(content="fixed"))
    request = _request(ExecutionMode.DIRECT, "hello")

    result = await runtime.run(request)

    assert result.content == "fixed"
    assert runtime.requests == [request]
