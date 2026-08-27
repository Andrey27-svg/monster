"""Add deterministic risk policy state and decision audit.

Revision ID: 20260810_0006
Revises: 20260810_0005
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260810_0006"
down_revision = "20260810_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "risk_account_states",
        sa.Column("account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), primary_key=True),
        sa.Column("high_water_mark", sa.Numeric(38, 18), nullable=False),
        sa.Column("risk_day", sa.Date(), nullable=False),
        sa.Column("risk_day_start_equity", sa.Numeric(38, 18), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "risk_decisions",
        sa.Column("risk_decision_id", sa.String(36), primary_key=True),
        sa.Column("intent_id", sa.String(100), nullable=False),
        sa.Column("thesis_id", sa.String(100), nullable=False),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("direction", sa.String(10), nullable=False),
        sa.Column("requested_action", sa.String(20), nullable=False),
        sa.Column("entry_reference_price", sa.Numeric(38, 18), nullable=False),
        sa.Column("stop_price", sa.Numeric(38, 18), nullable=True),
        sa.Column("target_price", sa.Numeric(38, 18), nullable=True),
        sa.Column("confidence", sa.Numeric(38, 18), nullable=True),
        sa.Column("horizon", sa.String(100), nullable=True),
        sa.Column("intent_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decision_status", sa.String(20), nullable=False),
        sa.Column("reservation_status", sa.String(20), nullable=False),
        sa.Column("requested_notional_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("approved_notional_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("allowed_loss_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("approved_risk_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("calculated_position_size", sa.Numeric(38, 18), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("violated_limits", sa.JSON(), nullable=False),
        sa.Column("policy_state", sa.String(20), nullable=False),
        sa.Column("policy_version", sa.String(50), nullable=False),
        sa.Column("account_equity_at_decision", sa.Numeric(38, 18), nullable=False),
        sa.Column("exposure_snapshot", sa.JSON(), nullable=False),
        sa.Column("paper_command_id", sa.String(100), nullable=True),
        sa.Column("paper_transaction_id", sa.String(36), nullable=True),
        sa.Column("position_id", sa.String(36), sa.ForeignKey("paper_positions.position_id"), nullable=True),
        sa.Column("failure_reason", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("account_id", "intent_id", name="uq_risk_account_intent"),
    )
    op.create_index("ix_risk_decisions_thesis_id", "risk_decisions", ["thesis_id"])
    op.create_index("ix_risk_decisions_account_id", "risk_decisions", ["account_id"])
    op.create_index("ix_risk_decisions_symbol", "risk_decisions", ["symbol"])
    op.create_index("ix_risk_decisions_reservation_status", "risk_decisions", ["reservation_status"])
    op.create_index("ix_risk_decisions_position_id", "risk_decisions", ["position_id"])


def downgrade() -> None:
    for name in (
        "ix_risk_decisions_position_id",
        "ix_risk_decisions_reservation_status",
        "ix_risk_decisions_symbol",
        "ix_risk_decisions_account_id",
        "ix_risk_decisions_thesis_id",
    ):
        op.drop_index(name, table_name="risk_decisions")
    op.drop_table("risk_decisions")
    op.drop_table("risk_account_states")
