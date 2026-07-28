import asyncio
from datetime import UTC, datetime

import pytest

from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.executor import CapabilityExecutor
from personal_agent.capabilities.journal import InMemoryCapabilityJournal
from personal_agent.capabilities.models import (
    AuditEvent,
    CapabilityDefinition,
    CapabilityDescriptor,
    CapabilityInvocation,
    CapabilityResult,
    ExecutionEnvironment,
    PolicyDecision,
    PolicyResolution,
    RawCapabilityResult,
    RiskLevel,
    TerminalStatus,
    UnrecoverableAuditFailure,
)
from personal_agent.capabilities.policy import CapabilityPolicy
from personal_agent.capabilities.result_governance import ResultGovernor


class RecordingEmergencySink:
    def __init__(self) -> None:
        self.failures: list[UnrecoverableAuditFailure] = []

    def record(self, failure: UnrecoverableAuditFailure) -> None:
        self.failures.append(failure)


class FailingAuditJournal(InMemoryCapabilityJournal):
    def __init__(self, event_type: str, *, fail_replacement: bool = False) -> None:
        super().__init__()
        self._event_type = event_type
        self._fail_replacement = fail_replacement

    def append_audit(self, event: AuditEvent) -> None:
        if event.event_type == self._event_type:
            raise OSError("injected audit failure")
        super().append_audit(event)

    def replace_terminal_after_audit_failure(
        self, invocation_id: str, result: CapabilityResult
    ) -> None:
        if self._fail_replacement:
            raise OSError("injected replacement failure")
        super().replace_terminal_after_audit_failure(invocation_id, result)


def invocation() -> CapabilityInvocation:
    return CapabilityInvocation(
        "i",
        "r",
        "u",
        "local.one",
        "1.0.0",
        0,
        {"value": "ok"},
        "key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.one",),
        "cancel",
        datetime.now(UTC),
    )


def build(
    handler,
    *,
    journal: InMemoryCapabilityJournal | None = None,
    sink: object | None = None,
) -> CapabilityExecutor:
    definition = CapabilityDefinition(
        CapabilityDescriptor(
            "local.one",
            "1.0.0",
            {"type": "object", "required": ("value",)},
            {"type": "object", "required": ("value",)},
            RiskLevel.READ_ONLY,
            "scope",
            0.01,
            1024,
            128,
            128,
            256,
        ),
        handler,
    )
    policy = CapabilityPolicy(
        lambda *_: PolicyResolution(PolicyDecision.ALLOW, "scope", "allow", "test")
    )
    return CapabilityExecutor(
        CapabilityCatalog((definition,)),
        policy,
        journal or InMemoryCapabilityJournal(),
        ResultGovernor(),
        emergency_fault_sink=sink,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (PermissionError(), TerminalStatus.AUTHENTICATION_ERROR),
        (ConnectionError(), TerminalStatus.CONNECTOR_ERROR),
        (RuntimeError(), TerminalStatus.EXECUTION_FAILED),
    ],
)
async def test_handler_failures_are_governed(failure: Exception, status: TerminalStatus) -> None:
    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        raise failure

    assert (await build(handler).execute(invocation())).terminal_status is status


@pytest.mark.asyncio
async def test_handler_timeout_is_governed() -> None:
    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        await asyncio.sleep(1)
        return RawCapabilityResult({"value": "ok"})

    assert (await build(handler).execute(invocation())).terminal_status is TerminalStatus.TIMED_OUT


@pytest.mark.asyncio
async def test_successful_lifecycle_audits_only_completed_milestones() -> None:
    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        return RawCapabilityResult({"value": "ok"})

    journal = InMemoryCapabilityJournal()
    result = await build(handler, journal=journal).execute(invocation())

    assert result.terminal_status is TerminalStatus.COMPLETED
    assert [event.event_type for event in journal.audit_events] == [
        "policy_allow",
        "intent_persisted",
        "authorization_snapshot",
        "execute_started",
        "execute_completed",
        "result_governed",
        "terminal_persisted",
        "terminal",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event_type", "expected_calls"),
    [
        ("policy_allow", 0),
        ("intent_persisted", 0),
        ("authorization_snapshot", 0),
        ("execute_started", 0),
        ("execute_completed", 1),
        ("result_governed", 1),
    ],
)
async def test_lifecycle_audit_failures_fail_closed(
    event_type: str, expected_calls: int
) -> None:
    calls = 0

    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        nonlocal calls
        del item
        calls += 1
        return RawCapabilityResult({"value": "ok"})

    journal = FailingAuditJournal(event_type)
    sink = RecordingEmergencySink()
    result = await build(handler, journal=journal, sink=sink).execute(invocation())

    assert result.terminal_status is TerminalStatus.SYSTEM_FAULT
    assert result.reason_code == "audit_failed"
    assert calls == expected_calls
    assert journal.reconciliation[0].reason_code == "audit_failed"
    assert sink.failures[0].event_type == event_type


@pytest.mark.asyncio
async def test_terminal_audit_failure_replaces_replay_with_fault() -> None:
    calls = 0

    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        nonlocal calls
        del item
        calls += 1
        return RawCapabilityResult({"value": "ok"})

    journal = FailingAuditJournal("terminal_persisted")
    sink = RecordingEmergencySink()
    executor = build(handler, journal=journal, sink=sink)
    item = invocation()

    result = await executor.execute(item)
    replay = await executor.execute(item)
    stored = journal.snapshot_for(item.invocation_id)

    assert result.terminal_status is TerminalStatus.SYSTEM_FAULT
    assert result.reason_code == "audit_failed"
    assert replay == result
    assert stored.terminal_result == result
    assert calls == 1
    assert sink.failures[0].event_type == "terminal_persisted"


@pytest.mark.asyncio
async def test_emergency_sink_failure_is_unrecoverable() -> None:
    class FailingSink:
        def record(self, failure: UnrecoverableAuditFailure) -> None:
            del failure
            raise OSError("sink unavailable")

    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        return RawCapabilityResult({"value": "ok"})

    with pytest.raises(UnrecoverableAuditFailure) as error:
        await build(
            handler,
            journal=FailingAuditJournal("policy_allow"),
            sink=FailingSink(),
        ).execute(invocation())
    assert error.value.reason_code == "audit_failed"
    assert error.value.event_type == "policy_allow"


@pytest.mark.asyncio
async def test_terminal_fault_replacement_failure_is_unrecoverable() -> None:
    async def handler(item: CapabilityInvocation) -> RawCapabilityResult:
        del item
        return RawCapabilityResult({"value": "ok"})

    with pytest.raises(UnrecoverableAuditFailure):
        await build(
            handler,
            journal=FailingAuditJournal("terminal_persisted", fail_replacement=True),
            sink=RecordingEmergencySink(),
        ).execute(invocation())
