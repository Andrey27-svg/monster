"""Add immutable forward-validation experiment and evidence tables.

Revision ID: 20260811_0019
Revises: 20260811_0018
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0019"
down_revision = "20260811_0018"
branch_labels = None
depends_on = None


def _immutable(table: str) -> None:
    op.execute(f"""
        CREATE TRIGGER trg_{table}_immutable
        BEFORE UPDATE OR DELETE ON {table}
        FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()
    """)


def upgrade() -> None:
    op.create_table(
        "forward_experiments",
        sa.Column("experiment_revision_id", sa.String(36), primary_key=True),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("previous_revision_id", sa.String(36), sa.ForeignKey("forward_experiments.experiment_revision_id"), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("account_id", sa.String(100), nullable=False),
        sa.Column("cohort_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sealed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("config_fingerprint", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
    )
    for column in ("experiment_id", "state", "account_id", "cohort_id", "created_at", "sealed_at"):
        op.create_index(f"ix_forward_experiments_{column}", "forward_experiments", [column])

    op.create_table(
        "forward_trade_enrollments",
        sa.Column("enrollment_id", sa.String(36), primary_key=True),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("experiment_revision_id", sa.String(36), sa.ForeignKey("forward_experiments.experiment_revision_id"), nullable=False),
        sa.Column("cohort_id", sa.String(36), nullable=False),
        sa.Column("candidate_id", sa.String(36), nullable=False),
        sa.Column("trade_id", sa.String(100), nullable=False),
        sa.Column("account_id", sa.String(100), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("entry_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("eligible", sa.Boolean(), nullable=False),
        sa.Column("exclusion_reason", sa.String(50), nullable=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
    )
    for column in ("experiment_id", "cohort_id", "trade_id", "account_id", "symbol", "entry_time", "eligible", "exclusion_reason", "status"):
        op.create_index(f"ix_forward_trade_enrollments_{column}", "forward_trade_enrollments", [column])

    op.create_table(
        "forward_trade_results",
        sa.Column("result_id", sa.String(36), primary_key=True),
        sa.Column("enrollment_id", sa.String(36), sa.ForeignKey("forward_trade_enrollments.enrollment_id"), nullable=False, unique=True),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("trade_id", sa.String(100), nullable=False),
        sa.Column("exit_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gross_pnl_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("fees_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("net_pnl_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
    )
    for column in ("experiment_id", "trade_id", "exit_time"):
        op.create_index(f"ix_forward_trade_results_{column}", "forward_trade_results", [column])

    op.create_table(
        "forward_autopsy_links",
        sa.Column("link_id", sa.String(36), primary_key=True),
        sa.Column("enrollment_id", sa.String(36), sa.ForeignKey("forward_trade_enrollments.enrollment_id"), nullable=False),
        sa.Column("trade_id", sa.String(100), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("analysis_mode", sa.String(40), nullable=False),
        sa.Column("autopsy_id", sa.String(36), nullable=True),
        sa.Column("experience_id", sa.String(36), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("enrollment_id", "trade_id", "state", "autopsy_id", "created_at"):
        op.create_index(f"ix_forward_autopsy_links_{column}", "forward_autopsy_links", [column])

    op.create_table(
        "forward_milestones",
        sa.Column("milestone_id", sa.String(36), primary_key=True),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("completed_trades", sa.Integer(), nullable=False),
        sa.Column("reached_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("report_fingerprint", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("experiment_id", "completed_trades", name="uq_forward_milestone"),
    )
    op.create_index("ix_forward_milestones_experiment_id", "forward_milestones", ["experiment_id"])
    op.create_index("ix_forward_milestones_reached_at", "forward_milestones", ["reached_at"])

    op.create_table(
        "forward_audit_events",
        sa.Column("audit_id", sa.String(36), primary_key=True),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("object_id", sa.String(100), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("experiment_id", "event_type", "occurred_at", "object_id"):
        op.create_index(f"ix_forward_audit_events_{column}", "forward_audit_events", [column])

    for table in (
        "forward_experiments", "forward_trade_enrollments", "forward_trade_results",
        "forward_autopsy_links", "forward_milestones", "forward_audit_events",
    ):
        _immutable(table)


def downgrade() -> None:
    for table in (
        "forward_audit_events", "forward_milestones", "forward_autopsy_links",
        "forward_trade_results", "forward_trade_enrollments", "forward_experiments",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.drop_table(table)

