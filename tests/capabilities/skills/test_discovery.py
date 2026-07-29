from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_agent.capabilities.catalog import CapabilityCatalog
from personal_agent.capabilities.executor import CapabilityExecutor
from personal_agent.capabilities.journal import InMemoryCapabilityJournal
from personal_agent.capabilities.models import (
    AuditEvent,
    CapabilityDefinition,
    CapabilityDescriptor,
    CapabilityInvocation,
    DiscoveryAuditFailure,
    DiscoveryRequest,
    ExecutionEnvironment,
    PolicyDecision,
    PolicyResolution,
    RawCapabilityResult,
    RiskLevel,
    TerminalStatus,
)
from personal_agent.capabilities.policy import CapabilityPolicy
from personal_agent.capabilities.result_governance import ResultGovernor
from personal_agent.capabilities.skills.discovery import discover_skill_capabilities
from personal_agent.capabilities.skills.models import (
    SkillCapabilityRef,
    SkillManifest,
    StaticSkillDefinition,
    ValidatedSkill,
)


class RecordingHandler:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, _: CapabilityInvocation) -> RawCapabilityResult:
        self.calls += 1
        return RawCapabilityResult(content={"ok": True})


def descriptor(
    capability_id: str,
    version: str = "1.0.0",
) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id=capability_id,
        version=version,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        risk_level=RiskLevel.READ_ONLY,
        policy_scope=f"{capability_id}:read",
        timeout_seconds=1.0,
        result_budget_bytes=1024,
        preview_budget_bytes=128,
        external_item_budget_bytes=128,
        external_aggregate_budget_bytes=256,
    )


def skill_allowing(*items: CapabilityDescriptor) -> ValidatedSkill:
    references = tuple(
        SkillCapabilityRef(item.capability_id, item.version)
        for item in sorted(items, key=lambda item: (item.capability_id, item.version))
    )
    manifest = SkillManifest(
        skill_id="skill.example",
        version="1.0.0",
        description="Discover bounded local capabilities.",
        allowed_capabilities=references,
        max_steps=2,
        risk_level="read_only",
        timeout_seconds=15.0,
        result_budget_bytes=1024,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        instructions_hash="instructions-hash",
        manifest_hash="manifest-hash",
    )
    return ValidatedSkill(
        definition=StaticSkillDefinition(
            manifest,
            "bounded instructions",
            source_directory=Path("v2_skills/example"),
        ),
        resolved_capabilities=references_to_descriptors(references, items),
    )


def references_to_descriptors(
    references: tuple[SkillCapabilityRef, ...],
    items: tuple[CapabilityDescriptor, ...],
) -> tuple[CapabilityDescriptor, ...]:
    by_key = {(item.capability_id, item.version): item for item in items}
    return tuple(by_key[(item.capability_id, item.capability_version)] for item in references)


def request(
    allowed_capability_ids: tuple[str, ...],
    *,
    request_id: str = "discovery-1",
) -> DiscoveryRequest:
    return DiscoveryRequest(
        request_id=request_id,
        run_id="run-1",
        user_id="user-a",
        allowed_capability_ids=allowed_capability_ids,
        environment=ExecutionEnvironment.INTERACTIVE,
    )


def executor(
    descriptors: tuple[CapabilityDescriptor, ...],
    policy: CapabilityPolicy,
    journal: InMemoryCapabilityJournal,
    handler: RecordingHandler,
) -> CapabilityExecutor:
    return CapabilityExecutor(
        CapabilityCatalog(tuple(CapabilityDefinition(item, handler) for item in descriptors)),
        policy,
        journal,
        ResultGovernor(),
    )


def allowing_policy() -> CapabilityPolicy:
    return CapabilityPolicy(
        lambda *_: PolicyResolution(PolicyDecision.ALLOW, "scope", "allowed", "test")
    )


@pytest.mark.asyncio
async def test_skill_visibility_is_four_way_intersection() -> None:
    local_one = descriptor("local.one")
    local_two = descriptor("local.two")
    local_three = descriptor("local.three")
    handler = RecordingHandler()
    journal = InMemoryCapabilityJournal()

    visible = await discover_skill_capabilities(
        skill=skill_allowing(local_one, local_two),
        invocation_allowed=("local.one", "local.three"),
        executor=executor(
            (local_one, local_two, local_three), allowing_policy(), journal, handler
        ),
        request=request(("local.one", "local.three")),
    )

    assert visible == (local_one,)
    assert journal.audit_events == []
    assert handler.calls == 0


@pytest.mark.asyncio
async def test_discovery_excludes_unlisted_capabilities_without_policy_or_audit() -> None:
    local_one = descriptor("local.one")
    local_two = descriptor("local.two")
    calls: list[str] = []
    handler = RecordingHandler()
    journal = InMemoryCapabilityJournal()
    policy = CapabilityPolicy(
        lambda _, capability_id, *__: (
            calls.append(capability_id)
            or PolicyResolution(PolicyDecision.ALLOW, "scope", "allowed", "test")
        )
    )

    visible = await discover_skill_capabilities(
        skill=skill_allowing(local_one),
        invocation_allowed=("local.two",),
        executor=executor((local_one, local_two), policy, journal, handler),
        request=request(("local.two",)),
    )

    assert visible == ()
    assert calls == []
    assert journal.audit_events == []


@pytest.mark.asyncio
async def test_skill_discovery_preserves_exact_capability_version() -> None:
    version_one = descriptor("local.one", "1.0.0")
    version_two = descriptor("local.one", "2.0.0")
    handler = RecordingHandler()
    journal = InMemoryCapabilityJournal()

    visible = await discover_skill_capabilities(
        skill=skill_allowing(version_one),
        invocation_allowed=("local.one",),
        executor=executor((version_one, version_two), allowing_policy(), journal, handler),
        request=request(("local.one",)),
    )

    assert visible == (version_one,)


@pytest.mark.asyncio
async def test_skill_discovery_audits_policy_denial() -> None:
    local_one = descriptor("local.one")
    handler = RecordingHandler()
    journal = InMemoryCapabilityJournal()
    policy = CapabilityPolicy(
        lambda *_: PolicyResolution(PolicyDecision.DENY, "scope", "denied", "test")
    )

    visible = await discover_skill_capabilities(
        skill=skill_allowing(local_one),
        invocation_allowed=("local.one",),
        executor=executor((local_one,), policy, journal, handler),
        request=request(("local.one",), request_id="skill-discovery-1"),
    )

    assert visible == ()
    assert journal.audit_events == [
        AuditEvent("skill-discovery-1", "discovery_deny", "denied")
    ]


@pytest.mark.asyncio
async def test_skill_discovery_fails_closed_when_deny_audit_fails() -> None:
    class FailingJournal(InMemoryCapabilityJournal):
        def append_audit(self, event: AuditEvent) -> None:
            if event.event_type == "discovery_deny":
                raise OSError("audit unavailable")
            super().append_audit(event)

    local_one = descriptor("local.one")
    handler = RecordingHandler()
    journal = FailingJournal()
    policy = CapabilityPolicy(
        lambda *_: PolicyResolution(PolicyDecision.DENY, "scope", "denied", "test")
    )

    with pytest.raises(DiscoveryAuditFailure):
        await discover_skill_capabilities(
            skill=skill_allowing(local_one),
            invocation_allowed=("local.one",),
            executor=executor((local_one,), policy, journal, handler),
            request=request(("local.one",), request_id="skill-discovery-1"),
        )

    assert journal.reconciliation[0].invocation_id == "skill-discovery-1"
    assert journal.reconciliation[0].reason_code == "audit_failed"


@pytest.mark.asyncio
async def test_skill_discovery_order_follows_validated_skill() -> None:
    local_one = descriptor("local.one")
    local_two = descriptor("local.two")
    handler = RecordingHandler()
    journal = InMemoryCapabilityJournal()

    visible = await discover_skill_capabilities(
        skill=skill_allowing(local_two, local_one),
        invocation_allowed=("local.one", "local.two"),
        executor=executor((local_two, local_one), allowing_policy(), journal, handler),
        request=request(("local.one", "local.two")),
    )

    assert visible == (local_one, local_two)


@pytest.mark.asyncio
async def test_runtime_policy_rechecks_a_discovered_capability() -> None:
    local_one = descriptor("local.one")
    handler = RecordingHandler()
    journal = InMemoryCapabilityJournal()
    decision = PolicyDecision.ALLOW

    def policy_rule(*_: object) -> PolicyResolution:
        return PolicyResolution(decision, "scope", decision.value, "test")

    capability_executor = executor(
        (local_one,), CapabilityPolicy(policy_rule), journal, handler
    )
    visible = await discover_skill_capabilities(
        skill=skill_allowing(local_one),
        invocation_allowed=("local.one",),
        executor=capability_executor,
        request=request(("local.one",)),
    )
    decision = PolicyDecision.DENY

    result = await capability_executor.execute(
        CapabilityInvocation(
            invocation_id="invocation-1",
            run_id="run-1",
            user_id="user-a",
            capability_id="local.one",
            capability_version="1.0.0",
            invocation_order=0,
            arguments={},
            idempotency_key="key-1",
            environment=ExecutionEnvironment.INTERACTIVE,
            interactive=True,
            allowed_capability_ids=("local.one",),
            cancel_token_id="cancel-1",
            created_at=datetime.now(UTC),
        )
    )

    assert visible == (local_one,)
    assert result.terminal_status is TerminalStatus.DENIED
    assert handler.calls == 0
