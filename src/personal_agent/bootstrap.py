"""Build the application graphs shared by API and CLI."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import inspect

from personal_agent.application.assistant_service import AssistantService
from personal_agent.application.context import ContextAssembler
from personal_agent.application.memory_service import MemoryService
from personal_agent.application.rolling_summary import RollingSummary
from personal_agent.application.router import RequestRouter
from personal_agent.application.tool_policy import ToolPolicy
from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.executor import CapabilityExecutor
from personal_agent.capabilities.hooks import TrustedHookRegistry
from personal_agent.capabilities.policy import CapabilityPolicy
from personal_agent.capabilities.result_governance import ResultGovernor
from personal_agent.capabilities.skills.discovery import discover_skill_capabilities
from personal_agent.capabilities.skills.executor import StaticSkillExecutor
from personal_agent.capabilities.skills.registry import StaticSkillRegistry as V2StaticSkillRegistry
from personal_agent.capabilities.skills.validator import validate_skill
from personal_agent.config import Settings
from personal_agent.domain.ports import AgentRuntime
from personal_agent.persistence.database import Database
from personal_agent.persistence.governance_repositories import SqlGovernanceStore, SqlSkillJournal
from personal_agent.persistence.repositories import (
    SqlMemoryRepository,
    SqlMessageRepository,
    SqlRunRepository,
    SqlSummaryRepository,
)
from personal_agent.runtime.claude_runtime import ClaudeAgentRuntime
from personal_agent.skills.registry import StaticSkillRegistry as V1StaticSkillRegistry
from personal_agent.tools.registry import ToolRegistry, build_default_registry


@dataclass
class V2GovernanceServices:
    """A separate V2 governance graph that is never a V1 chat execution path."""

    enabled: bool
    status: str
    reason_code: str | None
    catalog: CapabilityCatalog | None = None
    policy: CapabilityPolicy | None = None
    registry: V2StaticSkillRegistry | None = None
    validator: Callable[..., object] | None = None
    discovery: Callable[..., Awaitable[tuple[object, ...]]] | None = None
    capability_executor: CapabilityExecutor | None = None
    skill_executor: StaticSkillExecutor | None = None
    store: SqlGovernanceStore | None = None

    def close(self) -> None:
        if self.store is not None:
            self.store.dispose()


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
    skills: V1StaticSkillRegistry
    governance: V2GovernanceServices

    async def close(self) -> None:
        self.governance.close()
        await self.database.dispose()


def _ensure_sqlite_parent(database_url: str) -> None:
    prefix = "sqlite+aiosqlite:///"
    if not database_url.startswith(prefix):
        return
    database_path = database_url.removeprefix(prefix)
    if database_path and database_path != ":memory:":
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)


async def _governance_schema_ready(database: Database) -> bool:
    required = (
        "governance_capability_invocations",
        "governance_capability_authorizations",
        "governance_capability_audit_events",
        "governance_capability_approvals",
        "governance_reconciliation_records",
        "governance_stable_references",
        "governance_skill_runs",
        "governance_skill_audit_events",
    )
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda sync_connection: all(
                inspect(sync_connection).has_table(table) for table in required
            )
        )


def _build_governance(settings: Settings) -> V2GovernanceServices:
    if not settings.v2_governance_enabled:
        return V2GovernanceServices(False, "disabled", "feature_disabled")
    if not settings.database_url.startswith("sqlite+aiosqlite:///"):
        return V2GovernanceServices(True, "blocked", "sqlite_required")
    roots = (
        settings.experiment_workspace_root,
        settings.experiment_artifact_root,
        settings.experiment_rollback_root,
        settings.experiment_reference_input_root,
        settings.experiment_temp_root,
    )
    if any(path is None for path in roots):
        return V2GovernanceServices(True, "blocked", "controlled_roots_unavailable")
    for root in roots:
        assert root is not None
        root.mkdir(parents=True, exist_ok=True)
    store = SqlGovernanceStore(settings.database_url)
    catalog = CapabilityCatalog(())
    policy = CapabilityPolicy()
    registry = V2StaticSkillRegistry(())
    capability_executor = CapabilityExecutor(
        catalog=catalog,
        policy=policy,
        journal=store,
        governor=ResultGovernor(store),
        approvals=store,
        hooks=TrustedHookRegistry(),
    )
    return V2GovernanceServices(
        True,
        "ready",
        None,
        catalog=catalog,
        policy=policy,
        registry=registry,
        validator=validate_skill,
        discovery=discover_skill_capabilities,
        capability_executor=capability_executor,
        skill_executor=StaticSkillExecutor(capability_executor, SqlSkillJournal(store)),
        store=store,
    )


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
    skills = V1StaticSkillRegistry(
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
    governance = V2GovernanceServices(False, "disabled", "feature_disabled")
    if resolved_settings.v2_governance_enabled:
        if await _governance_schema_ready(database):
            governance = _build_governance(resolved_settings)
        else:
            governance = V2GovernanceServices(True, "blocked", "migration_required")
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
        governance=governance,
    )
