"""Add durable experiment lifecycle records.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "experiment_evidence",
        sa.Column("evidence_id", sa.String(), primary_key=True),
        sa.Column(
            "proposal_id",
            sa.String(),
            sa.ForeignKey("experiment_proposals.proposal_id"),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("manifest_hash", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "user_id",
            "proposal_id",
            "manifest_hash",
            name="uq_experiment_evidence_manifest",
        ),
    )
    op.create_table(
        "experiment_candidates",
        sa.Column("candidate_id", sa.String(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.String(),
            sa.ForeignKey("experiment_plans.plan_id"),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("patch_hash", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "user_id",
            "plan_id",
            "patch_hash",
            name="uq_experiment_candidate_patch",
        ),
    )
    op.create_table(
        "experiment_approvals",
        sa.Column("approval_id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("operation", sa.String(), nullable=False),
        sa.Column("binding_hash", sa.String(), nullable=False, unique=True),
        sa.Column("token_hash", sa.String(), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("payload_json", sa.Text(), nullable=False),
    )
    op.create_table(
        "experiment_workspaces",
        sa.Column("workspace_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("experiment_runs.run_id"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("candidate_id", sa.String(), nullable=False),
        sa.Column("lifecycle_status", sa.String(), nullable=False),
        sa.Column("relative_path", sa.String(), nullable=False),
        sa.Column("source_revision", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "experiment_artifacts",
        sa.Column("artifact_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("experiment_runs.run_id"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("uri", sa.String(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "experiment_reconciliation",
        sa.Column("record_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("experiment_runs.run_id"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("reason_code", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("experiment_reconciliation")
    op.drop_table("experiment_artifacts")
    op.drop_table("experiment_workspaces")
    op.drop_table("experiment_approvals")
    op.drop_table("experiment_candidates")
    op.drop_table("experiment_evidence")
