from datetime import UTC, datetime
from hashlib import sha256

import pytest

from personal_agent.capabilities.journal import InMemoryCapabilityJournal
from personal_agent.capabilities.models import (
    AuthorizationSnapshot,
    CapabilityInvocation,
    CapabilityResult,
    ExecutionEnvironment,
    PolicyDecision,
    TerminalStatus,
)


def invocation(
    *,
    invocation_id: str = "invocation-1",
    run_id: str = "run-1",
    user_id: str = "user-a",
    capability_id: str = "local.one",
    version: str = "1.0.0",
    invocation_order: int = 0,
    arguments: dict[str, object] | None = None,
    key: str = "plain-idempotency-key",
) -> CapabilityInvocation:
    return CapabilityInvocation(
        invocation_id,
        run_id,
        user_id,
        capability_id,
        version,
        invocation_order,
        {"value": "one"} if arguments is None else arguments,
        key,
        ExecutionEnvironment.INTERACTIVE,
        True,
        (capability_id,),
        "cancel",
        datetime.now(UTC),
    )


def authorization(item: CapabilityInvocation, input_hash: str) -> AuthorizationSnapshot:
    return AuthorizationSnapshot(
        item.invocation_id,
        PolicyDecision.ALLOW,
        "local:one:read",
        input_hash,
        None,
        ("local.guard@1.0.0",),
    )


def test_journal_persists_actual_intent_and_authorization() -> None:
    journal = InMemoryCapabilityJournal()
    item = invocation(arguments={"value": "raw-secret-value"})
    assert journal.reserve(item).status is None
    journal.persist_intent(item, normalized_input_hash="input-sha")
    snapshot = authorization(item, "input-sha")
    journal.persist_authorization(snapshot)

    stored = journal.snapshot_for(item.invocation_id)
    assert stored.intent.invocation_id == item.invocation_id
    assert stored.intent.run_id == "run-1"
    assert stored.intent.user_id == "user-a"
    assert stored.intent.capability_id == "local.one"
    assert stored.intent.capability_version == "1.0.0"
    assert stored.intent.invocation_order == 0
    assert stored.intent.normalized_input_hash == "input-sha"
    assert stored.intent.idempotency_key_hash == sha256(item.idempotency_key.encode()).hexdigest()
    assert stored.authorization == snapshot
    assert "raw-secret-value" not in repr(stored)
    assert item.idempotency_key not in repr(stored)


def test_same_key_is_isolated_by_user_capability_and_version() -> None:
    journal = InMemoryCapabilityJournal()
    assert journal.reserve(invocation(user_id="user-a", key="key")).status is None
    assert journal.reserve(
        invocation(invocation_id="i-2", user_id="user-b", key="key")
    ).status is None
    assert (
        journal.reserve(
            invocation(invocation_id="i-3", capability_id="local.two", key="key")
        ).status
        is None
    )
    assert journal.reserve(
        invocation(invocation_id="i-4", version="2.0.0", key="key")
    ).status is None


def test_same_key_with_changed_input_conflicts() -> None:
    journal = InMemoryCapabilityJournal()
    first = invocation()
    assert journal.reserve(first).status is None
    assert journal.reserve(
        invocation(invocation_id="another", arguments={"value": "two"})
    ).status == "idempotency_conflict"


def test_matching_reservation_reports_in_progress_then_replays_terminal_result() -> None:
    journal = InMemoryCapabilityJournal()
    item = invocation()
    assert journal.reserve(item).status is None
    assert journal.reserve(item).status == "idempotency_in_progress"
    terminal = CapabilityResult(TerminalStatus.COMPLETED, "completed", stable_reference="ref:one")
    journal.persist_terminal(item.invocation_id, terminal)
    replay = journal.reserve(item)
    assert replay.status == "idempotent_replay"
    assert replay.result == terminal


def test_duplicate_invocation_id_cannot_replace_another_namespace_snapshot() -> None:
    journal = InMemoryCapabilityJournal()
    original = invocation(invocation_id="shared-id", user_id="user-a", key="key-a")
    assert journal.reserve(original).status is None
    journal.persist_intent(original, normalized_input_hash="input-a")
    journal.persist_authorization(authorization(original, "input-a"))

    conflicting = invocation(
        invocation_id="shared-id", user_id="user-b", capability_id="local.two", key="key-b"
    )
    assert journal.reserve(conflicting).status == "idempotency_conflict"
    stored = journal.snapshot_for("shared-id")
    assert stored.intent.user_id == "user-a"
    assert stored.authorization == authorization(original, "input-a")


def test_persist_intent_rejects_identity_mismatch_without_mutating_reserved_entry() -> None:
    journal = InMemoryCapabilityJournal()
    original = invocation()
    assert journal.reserve(original).status is None
    changed = invocation(user_id="user-b")
    with pytest.raises(ValueError, match="intent identity mismatch"):
        journal.persist_intent(changed, normalized_input_hash="other-input")
    assert journal.snapshot_for(original.invocation_id).intent.user_id == "user-a"


def test_persist_authorization_requires_persisted_input_hash() -> None:
    journal = InMemoryCapabilityJournal()
    item = invocation()
    assert journal.reserve(item).status is None
    journal.persist_intent(item, normalized_input_hash="input-sha-a")
    with pytest.raises(ValueError, match="authorization input hash mismatch"):
        journal.persist_authorization(authorization(item, "input-sha-b"))
    assert journal.snapshot_for(item.invocation_id).authorization is None
