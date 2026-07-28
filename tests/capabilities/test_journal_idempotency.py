from datetime import UTC, datetime

from personal_agent.capabilities.journal import InMemoryCapabilityJournal
from personal_agent.capabilities.models import CapabilityInvocation, ExecutionEnvironment


def invocation(
    user_id: str = "user-a",
    capability_id: str = "local.one",
    version: str = "1.0.0",
    key: str = "key",
) -> CapabilityInvocation:
    return CapabilityInvocation(
        f"{user_id}-{capability_id}-{version}",
        "run",
        user_id,
        capability_id,
        version,
        0,
        {"value": "one"},
        key,
        ExecutionEnvironment.INTERACTIVE,
        True,
        (capability_id,),
        "cancel",
        datetime.now(UTC),
    )


def test_same_key_is_isolated_by_user_capability_and_version() -> None:
    journal = InMemoryCapabilityJournal()
    assert journal.reserve(invocation("user-a", "local.one", "1.0.0", "key")).status is None
    assert journal.reserve(invocation("user-b", "local.one", "1.0.0", "key")).status is None
    assert journal.reserve(invocation("user-a", "local.two", "1.0.0", "key")).status is None
    assert journal.reserve(invocation("user-a", "local.one", "2.0.0", "key")).status is None


def test_same_key_with_changed_input_conflicts() -> None:
    journal = InMemoryCapabilityJournal()
    first = invocation()
    assert journal.reserve(first).status is None
    changed = CapabilityInvocation(
        "another",
        first.run_id,
        first.user_id,
        first.capability_id,
        first.capability_version,
        first.invocation_order,
        {"value": "two"},
        first.idempotency_key,
        first.environment,
        first.interactive,
        first.allowed_capability_ids,
        first.cancel_token_id,
        first.created_at,
    )
    assert journal.reserve(changed).status == "idempotency_conflict"
