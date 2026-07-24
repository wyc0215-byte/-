"""Build the single application graph shared by API and CLI."""

from dataclasses import dataclass
from pathlib import Path

from personal_agent.application.assistant_service import AssistantService
from personal_agent.application.context import ContextAssembler
from personal_agent.application.memory_service import MemoryService
from personal_agent.application.rolling_summary import RollingSummary
from personal_agent.application.router import RequestRouter
from personal_agent.application.tool_policy import ToolPolicy
from personal_agent.config import Settings
from personal_agent.domain.ports import AgentRuntime
from personal_agent.persistence.database import Database
from personal_agent.persistence.repositories import (
    SqlMemoryRepository,
    SqlMessageRepository,
    SqlRunRepository,
    SqlSummaryRepository,
)
from personal_agent.runtime.claude_runtime import ClaudeAgentRuntime
from personal_agent.skills.registry import StaticSkillRegistry
from personal_agent.tools.registry import ToolRegistry, build_default_registry


@dataclass
class Application:
    settings: Settings
    database: Database
    service: AssistantService
    memory_service: MemoryService
    messages: SqlMessageRepository
    memories: SqlMemoryRepository
    summaries: SqlSummaryRepository
    runs: SqlRunRepository
    tools: ToolRegistry
    skills: StaticSkillRegistry

    async def close(self) -> None:
        await self.database.dispose()


def _ensure_sqlite_parent(database_url: str) -> None:
    prefix = "sqlite+aiosqlite:///"
    if not database_url.startswith(prefix):
        return
    database_path = database_url.removeprefix(prefix)
    if database_path and database_path != ":memory:":
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)


async def build_application(
    settings: Settings | None = None,
    *,
    runtime: AgentRuntime | None = None,
) -> Application:
    resolved_settings = settings or Settings()
    _ensure_sqlite_parent(resolved_settings.database_url)
    database = Database(resolved_settings.database_url)
    await database.create_schema()
    messages = SqlMessageRepository(database.session_factory)
    memories = SqlMemoryRepository(database.session_factory)
    summaries = SqlSummaryRepository(database.session_factory)
    runs = SqlRunRepository(database.session_factory)
    memory_service = MemoryService(memories)
    policy = ToolPolicy()
    tools = build_default_registry(
        resolved_settings.workspace_root,
        memory_service,
        policy,
    )
    project_root = Path(__file__).resolve().parents[2]
    skills = StaticSkillRegistry(
        (project_root / "skills" / "workspace_summary",),
        tools,
        policy,
    )
    context = ContextAssembler(
        messages=messages,
        memories=memories,
        summaries=summaries,
        rolling=RollingSummary(resolved_settings.recent_turns_min),
        rolling_trigger=resolved_settings.rolling_trigger,
        recent_turns_min=resolved_settings.recent_turns_min,
        memory_limit=resolved_settings.memory_limit,
    )
    selected_runtime = runtime or ClaudeAgentRuntime(
        tools=tools,
        model=resolved_settings.claude_model,
        workspace_root=resolved_settings.workspace_root,
    )
    service = AssistantService(
        runtime=selected_runtime,
        messages=messages,
        runs=runs,
        context=context,
        router=RequestRouter(),
        skills=skills,
        memory_service=memory_service,
    )
    return Application(
        settings=resolved_settings,
        database=database,
        service=service,
        memory_service=memory_service,
        messages=messages,
        memories=memories,
        summaries=summaries,
        runs=runs,
        tools=tools,
        skills=skills,
    )
