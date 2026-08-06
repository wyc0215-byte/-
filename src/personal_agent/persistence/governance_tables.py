"""Dedicated V2 governance schema mappings.

These mappings intentionally use separate metadata.  The V1 initial migration creates
``persistence.tables.Base`` dynamically, so adding these tables to that metadata would
silently rewrite the meaning of migration 0001.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class GovernanceBase(DeclarativeBase):
    """Metadata owned exclusively by the explicit V2 migration."""


class GovernanceCapabilityInvocationTable(GovernanceBase):
    __tablename__ = "governance_capability_invocations"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "capability_id",
            "capability_version",
            "idempotency_key_hash",
            name="uq_governance_capability_idempotency",
        ),
    )

    invocation_id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    capability_id: Mapped[str] = mapped_column(String, nullable=False)
    capability_version: Mapped[str] = mapped_column(String, nullable=False)
    invocation_order: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key_hash: Mapped[str] = mapped_column(String, nullable=False)
    normalized_input_hash: Mapped[str] = mapped_column(String, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    intent_persisted: Mapped[bool] = mapped_column(nullable=False, default=False)
    terminal_status: Mapped[str | None] = mapped_column(String)
    terminal_reason_code: Mapped[str | None] = mapped_column(String)
    terminal_preview: Mapped[str | None] = mapped_column(Text)
    stable_reference: Mapped[str | None] = mapped_column(String)
    provenance_json: Mapped[str | None] = mapped_column(Text)
    redaction_markers_json: Mapped[str | None] = mapped_column(Text)


class GovernanceCapabilityAuthorizationTable(GovernanceBase):
    __tablename__ = "governance_capability_authorizations"

    invocation_id: Mapped[str] = mapped_column(
        ForeignKey("governance_capability_invocations.invocation_id"), primary_key=True
    )
    policy_decision: Mapped[str] = mapped_column(String, nullable=False)
    normalized_scope: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_input_hash: Mapped[str] = mapped_column(String, nullable=False)
    approval_id: Mapped[str | None] = mapped_column(String)
    hook_versions_json: Mapped[str] = mapped_column(Text, nullable=False)


class GovernanceCapabilityAuditTable(GovernanceBase):
    __tablename__ = "governance_capability_audit_events"
    __table_args__ = (
        UniqueConstraint(
            "invocation_id", "sequence_number", name="uq_governance_capability_audit_sequence"
        ),
    )

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invocation_id: Mapped[str] = mapped_column(
        ForeignKey("governance_capability_invocations.invocation_id"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    reason_code: Mapped[str] = mapped_column(String, nullable=False)


class GovernanceApprovalTable(GovernanceBase):
    __tablename__ = "governance_capability_approvals"

    approval_id: Mapped[str] = mapped_column(String, primary_key=True)
    token_salt_hex: Mapped[str] = mapped_column(String, nullable=False)
    token_hash: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    run_id: Mapped[str] = mapped_column(String, nullable=False)
    invocation_id: Mapped[str] = mapped_column(String, nullable=False)
    capability_id: Mapped[str] = mapped_column(String, nullable=False)
    capability_version: Mapped[str] = mapped_column(String, nullable=False)
    normalized_scope: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_input_hash: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GovernanceReconciliationTable(GovernanceBase):
    __tablename__ = "governance_reconciliation_records"

    record_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    correlation_id: Mapped[str] = mapped_column(String, nullable=False)
    reason_code: Mapped[str] = mapped_column(String, nullable=False)


class GovernanceStableReferenceTable(GovernanceBase):
    __tablename__ = "governance_stable_references"

    reference: Mapped[str] = mapped_column(String, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class GovernanceSkillRunTable(GovernanceBase):
    __tablename__ = "governance_skill_runs"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "skill_id",
            "skill_version",
            "skill_run_id",
            name="uq_governance_skill_run_identity",
        ),
    )

    skill_run_id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    skill_id: Mapped[str] = mapped_column(String, nullable=False)
    skill_version: Mapped[str] = mapped_column(String, nullable=False)
    input_hash: Mapped[str] = mapped_column(String, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    intent_persisted: Mapped[bool] = mapped_column(nullable=False, default=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    terminal_status: Mapped[str | None] = mapped_column(String)
    terminal_result_json: Mapped[str | None] = mapped_column(Text)


class GovernanceSkillAuditTable(GovernanceBase):
    __tablename__ = "governance_skill_audit_events"
    __table_args__ = (
        UniqueConstraint(
            "skill_run_id", "sequence_number", name="uq_governance_skill_audit_sequence"
        ),
    )

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_run_id: Mapped[str] = mapped_column(
        ForeignKey("governance_skill_runs.skill_run_id"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    reason_code: Mapped[str] = mapped_column(String, nullable=False)
    step_id: Mapped[str | None] = mapped_column(String)
    invocation_id: Mapped[str | None] = mapped_column(String)
