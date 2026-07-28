from datetime import UTC, datetime, timedelta
from hashlib import sha256

from personal_agent.capabilities.approval import InMemoryCapabilityApproval
from personal_agent.capabilities.models import CapabilityInvocation, ExecutionEnvironment


def invocation(*, arguments: dict[str, str] | None = None) -> CapabilityInvocation:
    return CapabilityInvocation(
        "i",
        "r",
        "u",
        "local.one",
        "1.0.0",
        0,
        arguments or {},
        "key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.one",),
        "cancel",
        datetime.now(UTC),
    )


def test_approval_rejects_scope_or_input_change_without_consuming_grant() -> None:
    approvals = InMemoryCapabilityApproval()
    original = invocation(arguments={"path": "project/a"})
    grant = approvals.create(
        original,
        normalized_scope="project:a:read",
        normalized_input_hash="hash-a",
        expires_after=timedelta(minutes=10),
    )
    changed = invocation(arguments={"path": "project/b"})

    mismatch = approvals.authorize(
        changed,
        normalized_scope="project:b:read",
        normalized_input_hash="hash-b",
        presented_token=grant.token,
    )
    assert mismatch.allowed is False
    assert mismatch.reason_code == "approval_binding_mismatch"
    assert approvals.authorize(
        original,
        normalized_scope="project:a:read",
        normalized_input_hash="hash-a",
        presented_token=grant.token,
    ).allowed is True
    assert approvals.authorize(
        original,
        normalized_scope="project:a:read",
        normalized_input_hash="hash-a",
        presented_token=grant.token,
    ).reason_code == "approval_consumed"


def test_approval_records_successful_one_time_lifecycle() -> None:
    approvals = InMemoryCapabilityApproval()
    item = invocation()
    grant = approvals.create(
        item,
        normalized_scope="scope",
        normalized_input_hash="hash",
        expires_after=timedelta(minutes=1),
    )

    resolution = approvals.authorize(
        item, normalized_scope="scope", normalized_input_hash="hash", presented_token=grant.token
    )

    binding = approvals._bindings[grant.approval_id]
    assert resolution.allowed is True
    assert resolution.approval_id == grant.approval_id
    assert grant.approval_id != grant.token
    assert resolution.reason_code == "approval_granted"
    assert binding.status == "approved"
    assert binding.consumed_at is not None
    assert grant.token not in repr(binding)
    assert grant.token not in repr(resolution)


def test_expired_approval_records_expired_lifecycle() -> None:
    approvals = InMemoryCapabilityApproval()
    item = invocation()
    grant = approvals.create(
        item,
        normalized_scope="scope",
        normalized_input_hash="hash",
        expires_after=timedelta(seconds=-1),
    )

    resolution = approvals.authorize(
        item, normalized_scope="scope", normalized_input_hash="hash", presented_token=grant.token
    )

    binding = approvals._bindings[grant.approval_id]
    assert resolution.allowed is False
    assert resolution.reason_code == "approval_expired"
    assert binding.status == "expired"
    assert binding.consumed_at is None


def test_approval_stores_per_grant_salted_verifier(monkeypatch) -> None:
    tokens = iter(("shared-token", "approval-a", "shared-token", "approval-b"))
    monkeypatch.setattr(
        "personal_agent.capabilities.approval.token_urlsafe", lambda _: next(tokens)
    )
    approvals = InMemoryCapabilityApproval()
    item = invocation()
    first = approvals.create(
        item,
        normalized_scope="scope",
        normalized_input_hash="hash",
        expires_after=timedelta(minutes=1),
    )
    second = approvals.create(
        item,
        normalized_scope="scope",
        normalized_input_hash="hash",
        expires_after=timedelta(minutes=1),
    )

    first_binding = approvals._bindings[first.approval_id]
    second_binding = approvals._bindings[second.approval_id]
    bare_hash = sha256(first.token.encode()).hexdigest()
    assert first.token == second.token
    assert first_binding.token_salt != second_binding.token_salt
    assert first_binding.token_hash != second_binding.token_hash
    assert first_binding.token_hash != bare_hash
    assert first.token not in repr(first_binding)


def test_missing_or_unknown_token_is_rejected_without_exposure() -> None:
    approvals = InMemoryCapabilityApproval()
    grant = approvals.create(
        invocation(),
        normalized_scope="scope",
        normalized_input_hash="hash",
        expires_after=timedelta(minutes=1),
    )
    missing = approvals.authorize(
        invocation(), normalized_scope="scope", normalized_input_hash="hash", presented_token=None
    )
    unknown = approvals.authorize(
        invocation(),
        normalized_scope="scope",
        normalized_input_hash="hash",
        presented_token="unknown",
    )
    assert missing.reason_code == "approval_token_missing"
    assert unknown.reason_code == "approval_token_invalid"
    assert grant.token not in repr(missing)
    assert grant.token not in repr(unknown)
