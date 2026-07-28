from datetime import UTC, datetime
from hashlib import sha256

from personal_agent.capabilities.models import (
    CapabilityDescriptor,
    CapabilityInvocation,
    ExecutionEnvironment,
    ExternalContent,
    RawCapabilityResult,
    RiskLevel,
    TerminalStatus,
)
from personal_agent.capabilities.result_governance import ResultGovernor


def descriptor() -> CapabilityDescriptor:
    return CapabilityDescriptor(
        "local.one",
        "1.0.0",
        {"type": "object"},
        {"type": "object", "required": ("value",)},
        RiskLevel.READ_ONLY,
        "scope",
        1.0,
        100,
        20,
        16,
        24,
    )


def invocation() -> CapabilityInvocation:
    return CapabilityInvocation(
        "i",
        "r",
        "u",
        "local.one",
        "1.0.0",
        0,
        {},
        "k",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.one",),
        "c",
        datetime.now(UTC),
    )


def external(content: str, content_hash: str | None = None) -> ExternalContent:
    return ExternalContent(
        "local",
        "e1",
        "file:e1",
        "untrusted",
        datetime.now(UTC),
        content_hash or sha256(content.encode()).hexdigest(),
        content,
    )


def test_governor_rejects_mismatched_external_hash() -> None:
    result = ResultGovernor().govern(
        descriptor(),
        invocation(),
        RawCapabilityResult({"value": "ok"}, (external("actual", "different"),)),
    )
    assert result.terminal_status is TerminalStatus.GOVERNANCE_FAILED
    assert result.reason_code == "external_content_hash_mismatch"


def test_governor_checks_external_limits_before_output_schema() -> None:
    result = ResultGovernor().govern(
        descriptor(),
        invocation(),
        RawCapabilityResult({"wrong": "schema"}, (external("a" * 16), external("b" * 16))),
    )
    assert result.reason_code == "external_content_aggregate_budget_exceeded"
    assert result.stable_reference is None


def test_governor_rejects_oversized_item_before_schema() -> None:
    result = ResultGovernor().govern(
        descriptor(),
        invocation(),
        RawCapabilityResult({"wrong": "schema"}, (external("x" * 17),)),
    )
    assert result.reason_code == "external_content_item_budget_exceeded"
    assert result.stable_reference is None


def test_governor_enforces_aggregate_budget_and_redacts() -> None:
    aggregate = ResultGovernor().govern(
        descriptor(),
        invocation(),
        RawCapabilityResult({"value": "ok"}, (external("a" * 16), external("b" * 16))),
    )
    assert aggregate.reason_code == "external_content_aggregate_budget_exceeded"
    redacted = ResultGovernor().govern(
        descriptor(), invocation(), RawCapabilityResult({"value": "api_key=raw-secret-value"})
    )
    assert "raw-secret-value" not in redacted.preview
    assert "api_key" not in redacted.preview
