"""Migration coverage for V2 governance tables and legacy V1 databases."""

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from personal_agent.persistence.database import Database


def _url(tmp_path: Path, name: str) -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"


def _upgrade(url: str) -> None:
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")


def _table_names(url: str) -> set[str]:
    sync_url = "sqlite:///" + url.removeprefix("sqlite+aiosqlite:///")
    engine = create_engine(sync_url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_head_creates_v1_and_v2_tables_on_empty_database(tmp_path: Path) -> None:
    url = _url(tmp_path, "empty.db")

    _upgrade(url)

    tables = _table_names(url)
    assert {"messages", "runs", "approval_requests"} <= tables
    assert {
        "governance_capability_invocations",
        "governance_capability_approvals",
        "governance_skill_runs",
        "governance_skill_audit_events",
        "experiment_proposals",
        "experiment_plans",
        "experiment_runs",
        "experiment_audit_events",
        "experiment_evidence",
        "experiment_candidates",
        "experiment_approvals",
        "experiment_workspaces",
        "experiment_artifacts",
        "experiment_reconciliation",
    } <= tables


def test_upgrade_head_adds_only_v2_tables_to_existing_v1_database(tmp_path: Path) -> None:
    url = _url(tmp_path, "legacy-v1.db")

    database = Database(url)
    asyncio.run(database.create_schema())
    asyncio.run(database.dispose())
    before = _table_names(url)
    assert "messages" in before
    assert "governance_capability_invocations" not in before

    _upgrade(url)

    after = _table_names(url)
    assert before < after
    assert "governance_capability_invocations" in after
    assert "governance_skill_runs" in after
