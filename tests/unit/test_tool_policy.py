from pathlib import Path

import pytest

from personal_agent.domain.enums import ExecutionMode, PolicyDecision


class StubMemoryService:
    async def remember_explicit(self, **kwargs: str) -> object:
        return object()

    async def request_forget(self, user_id: str, memory_id: str) -> str:
        return "generated-token"


def test_unknown_tool_is_denied() -> None:
    from personal_agent.application.tool_policy import ToolPolicy

    assert ToolPolicy().decide("unknown_tool", "anything") is PolicyDecision.DENY


def test_remember_fact_requires_explicit_intent() -> None:
    from personal_agent.application.tool_policy import ToolPolicy

    policy = ToolPolicy()

    assert policy.decide("remember_fact", "I like tea") is PolicyDecision.DENY
    assert policy.decide("remember_fact", "请记住 drink=tea") is PolicyDecision.ALLOW


def test_direct_exposes_no_tools_and_react_exposes_only_relevant_tool(tmp_path: Path) -> None:
    from personal_agent.application.tool_policy import ToolPolicy
    from personal_agent.tools.registry import build_default_registry

    registry = build_default_registry(tmp_path, StubMemoryService(), ToolPolicy())

    direct = registry.for_request(ExecutionMode.DIRECT, "现在几点？")
    react = registry.for_request(ExecutionMode.REACT, "现在几点？")

    assert direct == ()
    assert [definition.name for definition in react] == ["current_time"]


def test_requested_unknown_tool_fails_closed(tmp_path: Path) -> None:
    from personal_agent.application.tool_policy import ToolPolicy
    from personal_agent.domain.errors import DomainError, ErrorCode
    from personal_agent.tools.registry import build_default_registry

    registry = build_default_registry(tmp_path, StubMemoryService(), ToolPolicy())

    with pytest.raises(DomainError) as raised:
        registry.for_request(
            ExecutionMode.REACT,
            "read",
            requested_names=("unknown_tool",),
        )

    assert raised.value.code is ErrorCode.TOOL_DENIED
