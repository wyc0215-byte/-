"""Add durable user-scoped isolated experiment records.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "experiment_proposals",
        sa.Column("proposal_id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("proposal_hash", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "experiment_plans",
        sa.Column("plan_id", sa.String(), primary_key=True),
        sa.Column("proposal_id", sa.String(), sa.ForeignKey("experiment_proposals.proposal_id")),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("source_revision", sa.String(), nullable=False),
        sa.Column("plan_hash", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "plan_hash", name="uq_experiment_plan_user_hash"),
    )
    op.create_table(
        "experiment_runs",
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column(
            "plan_id",
            sa.String(),
            sa.ForeignKey("experiment_plans.plan_id"),
            nullable=False,
        ),
        sa.Column("idempotency_hash", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("result_json", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "user_id",
            "idempotency_hash",
            name="uq_experiment_run_user_idempotency",
        ),
    )
    op.create_table(
        "experiment_audit_events",
        sa.Column("event_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("experiment_runs.run_id"), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text()),
        sa.UniqueConstraint("run_id", "sequence_number", name="uq_experiment_audit_sequence"),
    )


def downgrade() -> None:
    op.drop_table("experiment_audit_events")
    op.drop_table("experiment_runs")
    op.drop_table("experiment_plans")
    op.drop_table("experiment_proposals")
