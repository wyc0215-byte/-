"""Provider-neutral contracts for the standalone V2 Capability boundary."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol


class RiskLevel(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    EXTERNAL_EFFECT = "external_effect"
    DESTRUCTIVE = "destructive"


class ExecutionEnvironment(StrEnum):
    INTERACTIVE = "interactive"
    HEADLESS = "headless"


class PolicyDecision(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


class TerminalStatus(StrEnum):
    COMPLETED = "completed"
    UNKNOWN_CAPABILITY = "unknown_capability"
    DISABLED_OR_VERSION_MISMATCH = "disabled_or_version_mismatch"
    SCHEMA_FAILED = "schema_failed"
    SEMANTIC_FAILED = "semantic_failed"
    DENIED = "denied"
    APPROVAL_UNAVAILABLE = "approval_unavailable"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    AUTHENTICATION_ERROR = "authentication_error"
    CONNECTOR_ERROR = "connector_error"
    EXECUTION_FAILED = "execution_failed"
    GOVERNANCE_FAILED = "governance_failed"
    SYSTEM_FAULT = "system_fault"
    IDEMPOTENCY_IN_PROGRESS = "idempotency_in_progress"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"


@dataclass(frozen=True, repr=False)
class CapabilityInvocation:
    invocation_id: str
    run_id: str
    user_id: str
    capability_id: str
    capability_version: str
    invocation_order: int
    arguments: Mapping[str, object]
    idempotency_key: str
    environment: ExecutionEnvironment
    interactive: bool
    allowed_capability_ids: tuple[str, ...]
    cancel_token_id: str
    created_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "invocation_id",
            "run_id",
            "user_id",
            "capability_id",
            "capability_version",
            "idempotency_key",
            "cancel_token_id",
        ):
            if not getattr(self, name):
                raise ValueError(f"{name} must be non-empty")
        if self.invocation_order < 0:
            raise ValueError("invocation_order must be non-negative")

    def __repr__(self) -> str:
        return (
            "CapabilityInvocation("
            f"invocation_id={self.invocation_id!r}, capability_id={self.capability_id!r}, "
            f"capability_version={self.capability_version!r})"
        )


@dataclass(frozen=True)
class CapabilityDescriptor:
    capability_id: str
    version: str
    input_schema: Mapping[str, object]
    output_schema: Mapping[str, object]
    risk_level: RiskLevel
    policy_scope: str
    timeout_seconds: float
    result_budget_bytes: int
    preview_budget_bytes: int
    external_item_budget_bytes: int
    external_aggregate_budget_bytes: int
    concurrency_safe: bool = False
    has_external_effect: bool = False
    produces_external_content: bool = False
    audit_category: str = "capability"
    redaction_policy: str = "default"
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.capability_id:
            raise ValueError("capability_id must be non-empty")
        if not self.version:
            raise ValueError("version must be non-empty")
        if not self.policy_scope:
            raise ValueError("policy_scope must be non-empty")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        for name in (
            "result_budget_bytes",
            "preview_budget_bytes",
            "external_item_budget_bytes",
            "external_aggregate_budget_bytes",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.preview_budget_bytes > self.result_budget_bytes:
            raise ValueError("preview budget cannot exceed result budget")
        if self.external_item_budget_bytes > self.external_aggregate_budget_bytes:
            raise ValueError("external item budget cannot exceed aggregate budget")


@dataclass(frozen=True)
class ExternalContent:
    source_kind: str
    source_id: str
    uri: str
    trust_level: str
    received_at: datetime
    content_hash: str
    content: str | None


@dataclass(frozen=True)
class RawCapabilityResult:
    content: Mapping[str, object]
    external_content: tuple[ExternalContent, ...] = ()


@dataclass(frozen=True)
class CapabilityResult:
    terminal_status: TerminalStatus
    reason_code: str
    preview: str = ""
    stable_reference: str | None = None
    provenance: tuple[str, ...] = ()
    invocation_order: int = 0
    redaction_markers: tuple[str, ...] = ()


CapabilityHandler = Callable[[CapabilityInvocation], Awaitable[RawCapabilityResult]]
SemanticValidator = Callable[[CapabilityInvocation], None]


@dataclass(frozen=True)
class CapabilityDefinition:
    descriptor: CapabilityDescriptor
    handler: CapabilityHandler = field(repr=False)
    semantic_validator: SemanticValidator | None = field(default=None, repr=False)


@dataclass(frozen=True)
class DiscoveryRequest:
    request_id: str
    run_id: str
    user_id: str
    allowed_capability_ids: tuple[str, ...]
    environment: ExecutionEnvironment


@dataclass(frozen=True)
class PolicyResolution:
    decision: PolicyDecision
    normalized_scope: str
    reason_code: str
    rule_source: str


@dataclass(frozen=True)
class AuthorizationSnapshot:
    invocation_id: str
    policy_decision: PolicyDecision
    normalized_scope: str
    normalized_input_hash: str
    approval_id: str | None
    hook_versions: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuditEvent:
    invocation_id: str
    event_type: str
    reason_code: str


class UnrecoverableAuditFailure(RuntimeError):
    def __init__(self, correlation_id: str, event_type: str) -> None:
        self.correlation_id = correlation_id
        self.event_type = event_type
        self.reason_code = "audit_failed"
        super().__init__(f"audit failure: {event_type}")


class DiscoveryAuditFailure(UnrecoverableAuditFailure):
    """Raised when a discovery deny cannot be safely audited."""


class EmergencyFaultSink(Protocol):
    def record(self, failure: UnrecoverableAuditFailure) -> None: ...


@dataclass(frozen=True)
class ReconciliationRecord:
    invocation_id: str
    reason_code: str


@dataclass(frozen=True)
class JournalKey:
    user_id: str
    capability_id: str
    capability_version: str
    idempotency_key: str


@dataclass(frozen=True)
class InvocationIntent:
    invocation_id: str
    run_id: str
    user_id: str
    capability_id: str
    capability_version: str
    invocation_order: int
    idempotency_key_hash: str
    normalized_input_hash: str
    created_at: datetime


@dataclass(frozen=True)
class JournalSnapshot:
    intent: InvocationIntent
    authorization: AuthorizationSnapshot | None
    terminal_result: CapabilityResult | None
    audit_events: tuple[AuditEvent, ...]
    reconciliation: tuple[ReconciliationRecord, ...]


@dataclass(frozen=True)
class ApprovalGrant:
    approval_id: str
    token: str


@dataclass(frozen=True)
class ApprovalResolution:
    allowed: bool
    approval_id: str | None
    reason_code: str


PreHook = Callable[[CapabilityInvocation], Awaitable[CapabilityInvocation | None]]
PostHook = Callable[[CapabilityResult], Awaitable[None]]
