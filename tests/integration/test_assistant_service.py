import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from personal_agent.domain.enums import RunStatus
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import (
    InboundMessage,
    ProgressEvent,
    RuntimeRequest,
    RuntimeResult,
)
from personal_agent.domain.ports import ProgressReporter
from personal_agent.runtime.fake_runtime import FakeAgentRuntime


async def _build_harness(tmp_path: Path, runtime: object) -> dict[str, Any]:
    from personal_agent.application.assistant_service import AssistantService
    from personal_agent.application.context import ContextAssembler
    from personal_agent.application.memory_service import MemoryService
    from personal_agent.application.rolling_summary import RollingSummary
    from personal_agent.application.router import RequestRouter
    from personal_agent.application.tool_policy import ToolPolicy
    from personal_agent.persistence.database import Database
    from personal_agent.persistence.repositories import (
        SqlMemoryRepository,
        SqlMessageRepository,
        SqlRunRepository,
        SqlSummaryRepository,
    )
    from personal_agent.skills.registry import StaticSkillRegistry
    from personal_agent.tools.registry import build_default_registry

    database_path = (tmp_path / "service.db").as_posix()
    database = Database(f"sqlite+aiosqlite:///{database_path}")
    await database.create_schema()
    messages = SqlMessageRepository(database.session_factory)
    memories_repository = SqlMemoryRepository(database.session_factory)
    summaries = SqlSummaryRepository(database.session_factory)
    runs = SqlRunRepository(database.session_factory)
    memory_service = MemoryService(memories_repository)
    policy = ToolPolicy()
    tools = build_default_registry(tmp_path, memory_service, policy)
    project_root = Path(__file__).resolve().parents[2]
    skills = StaticSkillRegistry(
        (project_root / "skills" / "workspace_summary",),
        tools,
        policy,
    )
    context = ContextAssembler(
        messages=messages,
        memories=memories_repository,
        summaries=summaries,
        rolling=RollingSummary(),
    )
    service = AssistantService(
        runtime=runtime,  # type: ignore[arg-type]
        messages=messages,
        runs=runs,
        context=context,
        router=RequestRouter(),
        skills=skills,
        memory_service=memory_service,
    )
    return {
        "database": database,
        "service": service,
        "messages": messages,
        "memories": memories_repository,
        "runs": runs,
    }


def _message(
    content: str,
    *,
    message_id: str = "message-a",
    user_id: str = "user-a",
) -> InboundMessage:
    return InboundMessage(
        user_id=user_id,
        session_id="session-a",
        content=content,
        message_id=message_id,
        created_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_skill_snapshot_and_messages_are_persisted(tmp_path: Path) -> None:
    runtime = FakeAgentRuntime(RuntimeResult(content="summary with [notes.md]"))
    harness = await _build_harness(tmp_path, runtime)

    output = await harness["service"].handle(_message("请总结工作目录"))

    run = await harness["runs"].find_by_input_message("user-a", "message-a")
    messages = await harness["messages"].recent("user-a", "session-a", 10)
    assert output.content == "summary with [notes.md]"
    assert run is not None
    assert run.status is RunStatus.COMPLETED
    assert run.skill_name == "workspace_summary"
    assert run.skill_version == "1.0.0"
    assert len(run.skill_hash or "") == 64
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert runtime.requests[0].skill_instructions
    await harness["database"].dispose()


@pytest.mark.asyncio
async def test_service_emits_deterministic_progress_stages(tmp_path: Path) -> None:
    from personal_agent.domain.enums import ProgressStage

    runtime = FakeAgentRuntime(RuntimeResult(content="ok"))
    harness = await _build_harness(tmp_path, runtime)
    events: list[ProgressEvent] = []

    output = await harness["service"].handle(_message("hello"), progress=events.append)

    assert output.content == "ok"
    assert [event.stage for event in events] == [
        ProgressStage.PREPARING_CONTEXT,
        ProgressStage.CALLING_MODEL,
        ProgressStage.SAVING_RESULT,
        ProgressStage.COMPLETED,
    ]
    assert len({event.run_id for event in events}) == 1
    assert all(event.tool_name is None for event in events)
    await harness["database"].dispose()


@pytest.mark.asyncio
async def test_user_message_is_saved_before_runtime_call(tmp_path: Path) -> None:
    class ObservingRuntime:
        def __init__(self) -> None:
            self.messages: object | None = None
            self.observed = False

        async def run(
            self,
            request: RuntimeRequest,
            progress: ProgressReporter | None = None,
        ) -> RuntimeResult:
            del progress
            assert self.messages is not None
            stored = await self.messages.recent(  # type: ignore[attr-defined]
                request.user_id,
                request.session_id,
                10,
            )
            self.observed = any(item["message_id"] == request.message_id for item in stored)
            return RuntimeResult(content="ok")

    runtime = ObservingRuntime()
    harness = await _build_harness(tmp_path, runtime)
    runtime.messages = harness["messages"]

    await harness["service"].handle(_message("hello"))

    assert runtime.observed is True
    await harness["database"].dispose()


@pytest.mark.asyncio
async def test_runtime_failure_marks_run_failed(tmp_path: Path) -> None:
    class FailingRuntime:
        async def run(
            self,
            request: RuntimeRequest,
            progress: ProgressReporter | None = None,
        ) -> RuntimeResult:
            del request, progress
            raise DomainError(ErrorCode.RUNTIME_UNAVAILABLE, "offline")

    harness = await _build_harness(tmp_path, FailingRuntime())

    with pytest.raises(DomainError):
        await harness["service"].handle(_message("hello"))

    run = await harness["runs"].find_by_input_message("user-a", "message-a")
    assert run is not None
    assert run.status is RunStatus.FAILED
    assert run.error_code == ErrorCode.RUNTIME_UNAVAILABLE.value
    await harness["database"].dispose()


@pytest.mark.asyncio
async def test_cancelled_request_marks_run_failed(tmp_path: Path) -> None:
    class CancellingRuntime:
        async def run(
            self,
            request: RuntimeRequest,
            progress: ProgressReporter | None = None,
        ) -> RuntimeResult:
            del request, progress
            raise asyncio.CancelledError

    harness = await _build_harness(tmp_path, CancellingRuntime())

    with pytest.raises(asyncio.CancelledError):
        await harness["service"].handle(_message("hello"))

    run = await harness["runs"].find_by_input_message("user-a", "message-a")
    assert run is not None
    assert run.status is RunStatus.FAILED
    assert run.error_code == ErrorCode.RUNTIME_CANCELLED.value
    await harness["database"].dispose()


@pytest.mark.asyncio
async def test_same_message_id_replay_does_not_execute_again(tmp_path: Path) -> None:
    runtime = FakeAgentRuntime(RuntimeResult(content="once"))
    harness = await _build_harness(tmp_path, runtime)
    inbound = _message("hello")

    first = await harness["service"].handle(inbound)
    second = await harness["service"].handle(inbound)

    assert second.message_id == first.message_id
    assert second.content == first.content
    assert len(runtime.requests) == 1
    messages = await harness["messages"].recent("user-a", "session-a", 10)
    assert [item["role"] for item in messages] == ["user", "assistant"]
    await harness["database"].dispose()


@pytest.mark.asyncio
async def test_explicit_memory_is_written_once_when_fake_runtime_uses_no_tool(
    tmp_path: Path,
) -> None:
    runtime = FakeAgentRuntime(RuntimeResult(content="remembered"))
    harness = await _build_harness(tmp_path, runtime)
    inbound = _message("记住：称呼=小郑")

    await harness["service"].handle(inbound)
    await harness["service"].handle(inbound)

    memories = await harness["memories"].list_active("user-a")
    assert [(item.key, item.value) for item in memories] == [("称呼", "小郑")]
    assert len(runtime.requests) == 1
    await harness["database"].dispose()
