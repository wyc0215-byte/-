"""V2 composition remains isolated from the V1 application graph."""

from pathlib import Path

import pytest

from personal_agent.bootstrap import build_application
from personal_agent.config import Settings
from personal_agent.domain.models import RuntimeResult
from personal_agent.runtime.fake_runtime import FakeAgentRuntime


def _settings(tmp_path: Path, *, enabled: bool) -> Settings:
    roots = {
        name: tmp_path.parent / name
        for name in (
            "workspaces",
            "artifacts",
            "rollback",
            "references",
            "temporary",
        )
    }
    return Settings(
        workspace_root=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'agent.db').as_posix()}",
        v2_governance_enabled=enabled,
        experiment_workspace_root=roots["workspaces"] if enabled else None,
        experiment_artifact_root=roots["artifacts"] if enabled else None,
        experiment_rollback_root=roots["rollback"] if enabled else None,
        experiment_reference_input_root=roots["references"] if enabled else None,
        experiment_temp_root=roots["temporary"] if enabled else None,
    )


@pytest.mark.asyncio
async def test_v2_is_disabled_by_default_and_does_not_replace_v1_skill_graph(
    tmp_path: Path,
) -> None:
    application = await build_application(
        _settings(tmp_path, enabled=False), runtime=FakeAgentRuntime(RuntimeResult("ok"))
    )

    assert application.governance.enabled is False
    assert application.governance.status == "disabled"
    assert (
        application.skills.resolve("workspace_summary", "summarize workspace").name
        == "workspace_summary"
    )

    await application.close()


@pytest.mark.asyncio
async def test_enabled_v2_blocks_before_migration_without_memory_fallback(tmp_path: Path) -> None:
    application = await build_application(
        _settings(tmp_path, enabled=True), runtime=FakeAgentRuntime(RuntimeResult("ok"))
    )

    assert application.governance.enabled is True
    assert application.governance.status == "blocked"
    assert application.governance.reason_code == "migration_required"
    assert application.governance.store is None
    assert application.governance.capability_executor is None
    assert (
        application.skills.resolve("workspace_summary", "summarize workspace").name
        == "workspace_summary"
    )

    await application.close()
