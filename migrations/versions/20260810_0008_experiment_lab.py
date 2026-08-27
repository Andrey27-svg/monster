"""Add deterministic experiment and population laboratory persistence.

Revision ID: 20260810_0008
Revises: 20260810_0007
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260810_0008"
down_revision = "20260810_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiments",
        sa.Column("experiment_id", sa.String(36), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("experiment_version", sa.String(50), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("strategy_id", sa.String(100), nullable=False),
        sa.Column("strategy_version", sa.String(50), nullable=False),
        sa.Column("strategy_config_fingerprint", sa.String(64), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(64), nullable=False),
        sa.Column("spec_payload", sa.JSON(), nullable=False),
        sa.Column("resource_policy", sa.JSON(), nullable=False),
        sa.Column("checkpoint_payload", sa.JSON(), nullable=True),
        sa.Column("aggregate_payload", sa.JSON(), nullable=True),
        sa.Column("result_fingerprint", sa.String(64), nullable=True),
        sa.Column("failure", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_experiments_status", "experiments", ["status"])
    op.create_index(
        "ix_experiments_strategy_config_fingerprint",
        "experiments",
        ["strategy_config_fingerprint"],
    )
    op.create_index(
        "ix_experiments_dataset_fingerprint",
        "experiments",
        ["dataset_fingerprint"],
    )
    op.create_table(
        "experiment_runs",
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column(
            "experiment_id",
            sa.String(36),
            sa.ForeignKey("experiments.experiment_id"),
            nullable=False,
        ),
        sa.Column("monster_id", sa.String(100), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("period_id", sa.String(100), nullable=False),
        sa.Column("evaluation_role", sa.String(20), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(64), nullable=False),
        sa.Column("replay_session_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("result_payload", sa.JSON(), nullable=False),
        sa.Column("gate_diagnostics", sa.JSON(), nullable=True),
        sa.Column("resource_observation", sa.JSON(), nullable=True),
        sa.Column("result_fingerprint", sa.String(64), nullable=True),
        sa.Column("failure", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_experiment_runs_experiment_id", "experiment_runs", ["experiment_id"])
    op.create_index("ix_experiment_runs_monster_id", "experiment_runs", ["monster_id"])
    op.create_index("ix_experiment_runs_evaluation_role", "experiment_runs", ["evaluation_role"])
    op.create_index("ix_experiment_runs_status", "experiment_runs", ["status"])
    op.create_table(
        "population_members",
        sa.Column(
            "experiment_id",
            sa.String(36),
            sa.ForeignKey("experiments.experiment_id"),
            primary_key=True,
        ),
        sa.Column("monster_id", sa.String(100), primary_key=True),
        sa.Column("population_id", sa.String(36), nullable=False),
        sa.Column("strategy_id", sa.String(100), nullable=False),
        sa.Column("strategy_version", sa.String(50), nullable=False),
        sa.Column("config_fingerprint", sa.String(64), nullable=False),
        sa.Column("member_payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_population_members_population_id", "population_members", ["population_id"])
    op.create_index("ix_population_members_config_fingerprint", "population_members", ["config_fingerprint"])
    op.create_table(
        "experiment_metrics",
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
        sa.Column("metrics_payload", sa.JSON(), nullable=False),
        sa.Column("controls_payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_experiment_metrics_experiment_id", "experiment_metrics", ["experiment_id"])
    op.create_table(
        "experiment_integrity_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column(
            "experiment_id",
            sa.String(36),
            sa.ForeignKey("experiments.experiment_id"),
            nullable=False,
        ),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("monster_id", sa.String(100), nullable=True),
        sa.Column("event_type", sa.String(50), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index(
        "ix_experiment_integrity_events_experiment_id",
        "experiment_integrity_events",
        ["experiment_id"],
    )
    op.create_index(
        "ix_experiment_integrity_events_run_id",
        "experiment_integrity_events",
        ["run_id"],
    )
    op.create_index(
        "ix_experiment_integrity_events_event_type",
        "experiment_integrity_events",
        ["event_type"],
    )
    op.create_index(
        "ix_experiment_integrity_events_severity",
        "experiment_integrity_events",
        ["severity"],
    )


def downgrade() -> None:
    for name in (
        "ix_experiment_integrity_events_severity",
        "ix_experiment_integrity_events_event_type",
        "ix_experiment_integrity_events_run_id",
        "ix_experiment_integrity_events_experiment_id",
    ):
        op.drop_index(name, table_name="experiment_integrity_events")
    op.drop_table("experiment_integrity_events")
    op.drop_index("ix_experiment_metrics_experiment_id", table_name="experiment_metrics")
    op.drop_table("experiment_metrics")
    op.drop_index("ix_population_members_config_fingerprint", table_name="population_members")
    op.drop_index("ix_population_members_population_id", table_name="population_members")
    op.drop_table("population_members")
    for name in (
        "ix_experiment_runs_status",
        "ix_experiment_runs_evaluation_role",
        "ix_experiment_runs_monster_id",
        "ix_experiment_runs_experiment_id",
    ):
        op.drop_index(name, table_name="experiment_runs")
    op.drop_table("experiment_runs")
    for name in (
        "ix_experiments_dataset_fingerprint",
        "ix_experiments_strategy_config_fingerprint",
        "ix_experiments_status",
    ):
        op.drop_index(name, table_name="experiments")
    op.drop_table("experiments")
