"""SQLite durability tests for the isolated V2 governance graph."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from personal_agent.capabilities.models import (
    AuthorizationSnapshot,
    CapabilityInvocation,
    CapabilityResult,
    ExecutionEnvironment,
    PolicyDecision,
    TerminalStatus,
)
from personal_agent.persistence.governance_repositories import SqlGovernanceStore


def database_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / 'governance.db').as_posix()}"


def invocation(*, arguments: dict[str, object] | None = None) -> CapabilityInvocation:
    return CapabilityInvocation(
        "invocation-1",
        "run-1",
        "user-a",
        "example.read",
        "1.0.0",
        0,
        arguments or {"value": "secret-value"},
        "idempotency-key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("example.read",),
        "cancel-1",
        datetime.now(UTC),
    )


def _migrate(url: str) -> None:
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")


def test_capability_journal_replays_terminal_result_after_restart(tmp_path: Path) -> None:
    url = database_url(tmp_path)
    _migrate(url)
    item = invocation()
    store = SqlGovernanceStore(url)
    assert store.reserve(item).status is None
    store.persist_intent(item, normalized_input_hash="input-hash")
    store.persist_authorization(
        AuthorizationSnapshot(
            item.invocation_id,
            PolicyDecision.ALLOW,
            "example:read",
            "input-hash",
            None,
            (),
        )
    )
    result = CapabilityResult(TerminalStatus.COMPLETED, "completed", preview="safe")
    store.persist_terminal(item.invocation_id, result)
    store.dispose()

    restarted = SqlGovernanceStore(url)
    replay = restarted.reserve(item)
    snapshot = restarted.snapshot_for(item.invocation_id)

    assert replay.status == "idempotent_replay"
    assert replay.result == result
    assert snapshot.terminal_result == result
    assert "secret-value" not in repr(snapshot)
    restarted.dispose()


def test_capability_journal_detects_conflict_and_keeps_active_reservation(tmp_path: Path) -> None:
    url = database_url(tmp_path)
    _migrate(url)
    store = SqlGovernanceStore(url)
    first = invocation()
    assert store.reserve(first).status is None
    assert store.reserve(first).status == "idempotency_in_progress"
    changed = invocation(arguments={"value": "different"})
    assert store.reserve(changed).status == "idempotency_conflict"
    store.dispose()


def test_approval_is_bound_to_user_scope_input_and_consumed_once(tmp_path: Path) -> None:
    url = database_url(tmp_path)
    _migrate(url)
    store = SqlGovernanceStore(url)
    item = invocation()
    grant = store.create(
        item,
        normalized_scope="example:read",
        normalized_input_hash="input-hash",
        expires_after=timedelta(minutes=1),
    )

    mismatch = store.authorize(
        item,
        normalized_scope="example:other",
        normalized_input_hash="input-hash",
        presented_token=grant.token,
    )
    accepted = store.authorize(
        item,
        normalized_scope="example:read",
        normalized_input_hash="input-hash",
        presented_token=grant.token,
    )
    replay = store.authorize(
        item,
        normalized_scope="example:read",
        normalized_input_hash="input-hash",
        presented_token=grant.token,
    )

    assert mismatch.reason_code == "approval_binding_mismatch"
    assert accepted.allowed is True
    assert replay.reason_code == "approval_consumed"
    assert grant.token not in repr(accepted)
    store.dispose()
