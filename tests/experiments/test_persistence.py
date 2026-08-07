from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from personal_agent.experiments.persistence import SqlExperimentStore
from personal_agent.experiments.service import ExperimentApplicationService


def upgrade(tmp_path: Path) -> str:
    root = Path(__file__).resolve().parents[2]
    url = f"sqlite+aiosqlite:///{(tmp_path / 'experiments.db').as_posix()}"
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    return url


def _planned_store(tmp_path: Path) -> SqlExperimentStore:
    store = SqlExperimentStore(upgrade(tmp_path))
    store.create_proposal("proposal-a", "user-a", {"change": "x"})
    store.create_plan(
        "plan-a", "proposal-a", "user-a", "a" * 40, {"commands": ["project.pytest"]}
    )
    return store


def test_durable_store_scopes_proposals_plans_and_runs_by_user(tmp_path: Path) -> None:
    store = _planned_store(tmp_path)
    reserved = store.reserve_run("run-a", "user-a", "plan-a", {"key": "a"})
    assert reserved.status == "reserved"
    store.append_audit("run-a", "user-a", "reserved", "persisted", {})
    store.complete_run("run-a", "user-a", "blocked", {"reason_code": "sandbox_unavailable"})
    replay = store.reserve_run("run-b", "user-a", "plan-a", {"key": "a"})
    assert replay.run_id == "run-a"
    assert replay.result == {"reason_code": "sandbox_unavailable"}
    assert store.get_run("run-a", "user-b") is None

    with pytest.raises(LookupError):
        store.create_plan("plan-b", "proposal-a", "user-b", "a" * 40, {"commands": []})
    store.dispose()


def test_lifecycle_records_are_user_scoped_and_approval_is_one_time(tmp_path: Path) -> None:
    store = _planned_store(tmp_path)
    store.create_evidence("evidence-a", "user-a", "proposal-a", "b" * 64, {"paths": ["src/a.py"]})
    store.create_candidate("candidate-a", "user-a", "plan-a", "c" * 64, {"title": "candidate"})
    binding = {"plan_id": "plan-a", "idempotency_key": "key-a"}
    token = store.create_approval(
        "approval-a", "user-a", "run", binding, timedelta(minutes=5)
    )

    with pytest.raises(LookupError):
        store.consume_approval("user-b", token, "run", binding)
    with pytest.raises(ValueError):
        store.consume_approval("user-a", token, "run", {"plan_id": "plan-a"})

    assert store.consume_approval("user-a", token, "run", binding) == "approval-a"
    with pytest.raises(ValueError, match="consumed"):
        store.consume_approval("user-a", token, "run", binding)
    store.dispose()


def test_fail_closed_preflight_creates_blocked_replay_without_approval_consumption(
    tmp_path: Path,
) -> None:
    store = _planned_store(tmp_path)
    service = ExperimentApplicationService(store)
    binding = {"plan_id": "plan-a", "idempotency_key": "key-a"}
    _, token, _ = service.request_approval("user-a", "run", binding)

    blocked = service.block_run_after_preflight(
        "user-a", "plan-a", binding, "windows_sandbox_principal_unavailable"
    )
    replay = service.block_run_after_preflight(
        "user-a", "plan-a", binding, "windows_sandbox_principal_unavailable"
    )

    assert blocked.status == "blocked"
    assert blocked.result == {"reason_code": "windows_sandbox_principal_unavailable"}
    assert replay.run_id == blocked.run_id
    assert service.consume_approval("user-a", token, "run", binding)
    store.dispose()


def test_reserved_run_can_be_cancelled_once(tmp_path: Path) -> None:
    store = _planned_store(tmp_path)
    service = ExperimentApplicationService(store)
    reserved = service.reserve_run("user-a", "plan-a", {"idempotency_key": "key-a"})

    cancelled = service.cancel("user-a", reserved.run_id)

    assert cancelled.status == "cancelled"
    assert cancelled.result == {"reason_code": "cancelled_by_user"}
    with pytest.raises(ValueError, match="cancellable"):
        service.cancel("user-a", reserved.run_id)
    store.dispose()
