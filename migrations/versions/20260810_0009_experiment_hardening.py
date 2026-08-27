"""Add active experiment run progress and checkpoints.

Revision ID: 20260810_0009
Revises: 20260810_0008
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260810_0009"
down_revision = "20260810_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiment_run_progress",
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("experiment_runs.run_id"),
            primary_key=True,
        ),
        sa.Column(
            "experiment_id",
            sa.String(36),
            sa.ForeignKey("experiments.experiment_id"),
            nullable=False,
        ),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("current_simulation_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_steps", sa.Integer(), nullable=False),
        sa.Column("completed_steps", sa.Integer(), nullable=False),
        sa.Column("progress_payload", sa.JSON(), nullable=False),
        sa.Column("checkpoint_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_experiment_run_progress_experiment_id",
        "experiment_run_progress",
        ["experiment_id"],
    )
    op.create_index(
        "ix_experiment_run_progress_state",
        "experiment_run_progress",
        ["state"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_experiment_run_progress_state", table_name="experiment_run_progress"
    )
    op.drop_index(
        "ix_experiment_run_progress_experiment_id",
        table_name="experiment_run_progress",
    )
    op.drop_table("experiment_run_progress")
