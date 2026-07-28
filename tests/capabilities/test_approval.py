from datetime import UTC, datetime, timedelta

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


def test_approval_is_bound_to_input_and_consumed_once() -> None:
    approvals = InMemoryCapabilityApproval()
    original = invocation(arguments={"path": "a"})
    grant = approvals.create(
        original,
        normalized_scope="local:a:read",
        normalized_input_hash="hash-a",
        expires_after=timedelta(minutes=1),
    )
    assert (
        approvals.authorize(
            invocation(arguments={"path": "b"}),
            normalized_scope="local:b:read",
            normalized_input_hash="hash-b",
            presented_token=grant.token,
        ).allowed
        is False
    )
    assert (
        approvals.authorize(
            original,
            normalized_scope="local:a:read",
            normalized_input_hash="hash-a",
            presented_token=grant.token,
        ).allowed
        is True
    )
    assert (
        approvals.authorize(
            original,
            normalized_scope="local:a:read",
            normalized_input_hash="hash-a",
            presented_token=grant.token,
        ).allowed
        is False
    )


def test_approval_does_not_expose_token_in_result() -> None:
    approvals = InMemoryCapabilityApproval()
    grant = approvals.create(
        invocation(),
        normalized_scope="scope",
        normalized_input_hash="hash",
        expires_after=timedelta(minutes=1),
    )
    result = approvals.authorize(
        invocation(), normalized_scope="scope", normalized_input_hash="hash", presented_token=None
    )
    assert grant.token not in repr(result)
