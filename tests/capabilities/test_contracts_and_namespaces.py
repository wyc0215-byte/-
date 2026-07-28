from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from personal_agent.capabilities.models import (
    CapabilityDescriptor,
    CapabilityInvocation,
    ExecutionEnvironment,
    RiskLevel,
)


def descriptor() -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id="local.example",
        version="1.0.0",
        input_schema={"type": "object", "required": ("value",)},
        output_schema={"type": "object"},
        risk_level=RiskLevel.READ_ONLY,
        policy_scope="local:example:read",
        timeout_seconds=1.0,
        result_budget_bytes=1024,
        preview_budget_bytes=128,
        external_item_budget_bytes=256,
        external_aggregate_budget_bytes=512,
    )


def invocation() -> CapabilityInvocation:
    return CapabilityInvocation(
        invocation_id="invocation-1",
        run_id="run-1",
        user_id="user-a",
        capability_id="local.example",
        capability_version="1.0.0",
        invocation_order=0,
        arguments={"value": "raw-secret-value"},
        idempotency_key="key-1",
        environment=ExecutionEnvironment.INTERACTIVE,
        interactive=True,
        allowed_capability_ids=("local.example",),
        cancel_token_id="cancel-1",
        created_at=datetime.now(UTC),
    )


def test_descriptor_is_frozen_and_validates_budgets() -> None:
    item = descriptor()
    with pytest.raises(FrozenInstanceError):
        item.timeout_seconds = 0.0  # type: ignore[misc]
    with pytest.raises(ValueError, match="preview"):
        CapabilityDescriptor(
            **{**item.__dict__, "preview_budget_bytes": item.result_budget_bytes + 1}
        )
    with pytest.raises(ValueError, match="external item"):
        CapabilityDescriptor(
            **{
                **item.__dict__,
                "external_item_budget_bytes": item.external_aggregate_budget_bytes + 1,
            }
        )
    with pytest.raises(ValueError, match="external_item_budget_bytes"):
        CapabilityDescriptor(**{**item.__dict__, "external_item_budget_bytes": 0})


def test_invocation_repr_does_not_include_arguments() -> None:
    assert "raw-secret-value" not in repr(invocation())


def test_descriptor_requires_exact_identifiers() -> None:
    item = descriptor()
    with pytest.raises(ValueError, match="capability_id"):
        CapabilityDescriptor(**{**item.__dict__, "capability_id": ""})
    with pytest.raises(ValueError, match="version"):
        CapabilityDescriptor(**{**item.__dict__, "version": ""})
