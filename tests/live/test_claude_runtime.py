import os
from pathlib import Path

import pytest

from personal_agent.application.tool_policy import ToolPolicy
from personal_agent.config import claude_credentials_configured
from personal_agent.domain.enums import ExecutionMode
from personal_agent.domain.models import ContextBundle, RuntimeRequest
from personal_agent.tools.registry import build_default_registry


class StubMemoryService:
    async def remember_explicit(self, **kwargs: str) -> object:
        return object()

    async def request_forget(self, user_id: str, memory_id: str) -> str:
        return "generated-token"


@pytest.mark.live
@pytest.mark.asyncio
async def test_claude_runtime_live_smoke(tmp_path: Path) -> None:
    if not claude_credentials_configured():
        pytest.skip("Claude credentials are not configured")

    from personal_agent.runtime.claude_runtime import ClaudeAgentRuntime

    runtime = ClaudeAgentRuntime(
        tools=build_default_registry(tmp_path, StubMemoryService(), ToolPolicy()),
        model=os.environ.get("PERSONAL_AGENT_CLAUDE_MODEL", "claude-sonnet-4-5"),
        workspace_root=tmp_path,
    )
    result = await runtime.run(
        RuntimeRequest(
            run_id="live-run",
            message_id="live-message",
            user_id="live-user",
            session_id="live-session",
            mode=ExecutionMode.DIRECT,
            user_content="Reply with a short greeting.",
            context=ContextBundle((), "", (), 8),
        )
    )

    assert result.content.strip()
