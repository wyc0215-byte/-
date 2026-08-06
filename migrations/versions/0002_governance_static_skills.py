"""Create durable V2 governance tables without changing V1 revision 0001.

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "governance_capability_invocations",
        sa.Column("invocation_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("capability_id", sa.String(), nullable=False),
        sa.Column("capability_version", sa.String(), nullable=False),
        sa.Column("invocation_order", sa.Integer(), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(), nullable=False),
        sa.Column("normalized_input_hash", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("intent_persisted", sa.Boolean(), nullable=False),
        sa.Column("terminal_status", sa.String()),
        sa.Column("terminal_reason_code", sa.String()),
        sa.Column("terminal_preview", sa.Text()),
        sa.Column("stable_reference", sa.String()),
        sa.Column("provenance_json", sa.Text()),
        sa.Column("redaction_markers_json", sa.Text()),
        sa.UniqueConstraint(
            "user_id",
            "capability_id",
            "capability_version",
            "idempotency_key_hash",
            name="uq_governance_capability_idempotency",
        ),
    )
    op.create_table(
        "governance_capability_authorizations",
        sa.Column(
            "invocation_id",
            sa.String(),
            sa.ForeignKey("governance_capability_invocations.invocation_id"),
            primary_key=True,
        ),
        sa.Column("policy_decision", sa.String(), nullable=False),
        sa.Column("normalized_scope", sa.Text(), nullable=False),
        sa.Column("normalized_input_hash", sa.String(), nullable=False),
        sa.Column("approval_id", sa.String()),
        sa.Column("hook_versions_json", sa.Text(), nullable=False),
    )
    op.create_table(
        "governance_capability_audit_events",
        sa.Column("event_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "invocation_id",
            sa.String(),
            sa.ForeignKey("governance_capability_invocations.invocation_id"),
            nullable=False,
        ),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
        sa.UniqueConstraint(
            "invocation_id", "sequence_number", name="uq_governance_capability_audit_sequence"
        ),
    )
    op.create_table(
        "governance_capability_approvals",
        sa.Column("approval_id", sa.String(), primary_key=True),
        sa.Column("token_salt_hex", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False, unique=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("invocation_id", sa.String(), nullable=False),
        sa.Column("capability_id", sa.String(), nullable=False),
        sa.Column("capability_version", sa.String(), nullable=False),
        sa.Column("normalized_scope", sa.Text(), nullable=False),
        sa.Column("normalized_input_hash", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "governance_reconciliation_records",
        sa.Column("record_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("correlation_id", sa.String(), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
    )
    op.create_table(
        "governance_stable_references",
        sa.Column("reference", sa.String(), primary_key=True),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.create_table(
        "governance_skill_runs",
        sa.Column("skill_run_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("skill_id", sa.String(), nullable=False),
        sa.Column("skill_version", sa.String(), nullable=False),
        sa.Column("input_hash", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("intent_persisted", sa.Boolean(), nullable=False),
        sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.Column("terminal_status", sa.String()),
        sa.Column("terminal_result_json", sa.Text()),
        sa.UniqueConstraint(
            "user_id",
            "skill_id",
            "skill_version",
            "skill_run_id",
            name="uq_governance_skill_run_identity",
        ),
    )
    op.create_table(
        "governance_skill_audit_events",
        sa.Column("event_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "skill_run_id",
            sa.String(),
            sa.ForeignKey("governance_skill_runs.skill_run_id"),
            nullable=False,
        ),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
        sa.Column("step_id", sa.String()),
        sa.Column("invocation_id", sa.String()),
        sa.UniqueConstraint(
            "skill_run_id", "sequence_number", name="uq_governance_skill_audit_sequence"
        ),
    )


def downgrade() -> None:
    op.drop_table("governance_skill_audit_events")
    op.drop_table("governance_skill_runs")
    op.drop_table("governance_stable_references")
    op.drop_table("governance_reconciliation_records")
    op.drop_table("governance_capability_approvals")
    op.drop_table("governance_capability_audit_events")
    op.drop_table("governance_capability_authorizations")
    op.drop_table("governance_capability_invocations")
