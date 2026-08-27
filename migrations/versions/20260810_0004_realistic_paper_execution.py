"""Add realistic order-book execution audit fields.

Revision ID: 20260810_0004
Revises: 20260810_0003
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260810_0004"
down_revision = "20260810_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("paper_transactions", "position_id", nullable=True)
    op.add_column("paper_transactions", sa.Column("execution_data_source", sa.String(50), nullable=True))
    op.add_column("paper_transactions", sa.Column("execution_snapshot_timestamp", sa.DateTime(timezone=True), nullable=True))
    op.add_column("paper_transactions", sa.Column("best_bid", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("best_ask", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("spread", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("requested_quantity", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("filled_quantity", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("vwap", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("worst_price", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("consumed_levels", sa.Integer(), nullable=True))
    op.add_column("paper_transactions", sa.Column("bid_ask_spread_cost_rub", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("depth_slippage_cost_rub", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("adverse_buffer_cost_rub", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("fill_status", sa.String(20), nullable=True))
    op.add_column("paper_transactions", sa.Column("unfilled_quantity", sa.Numeric(38, 18), nullable=True))
    op.add_column("paper_transactions", sa.Column("fallback_used", sa.Boolean(), nullable=True))
    op.execute("""
        UPDATE paper_transactions
        SET execution_data_source = 'legacy_candle_model',
            execution_snapshot_timestamp = timestamp,
            requested_quantity = quantity,
            filled_quantity = quantity,
            vwap = execution_price_usdt,
            worst_price = execution_price_usdt,
            consumed_levels = 0,
            bid_ask_spread_cost_rub = spread_cost_rub,
            depth_slippage_cost_rub = slippage_cost_rub,
            adverse_buffer_cost_rub = 0,
            fill_status = 'FILLED',
            unfilled_quantity = 0,
            fallback_used = true
    """)
    for name in (
        "execution_data_source", "consumed_levels", "bid_ask_spread_cost_rub",
        "depth_slippage_cost_rub", "adverse_buffer_cost_rub", "fill_status",
        "unfilled_quantity", "fallback_used",
    ):
        op.alter_column("paper_transactions", name, nullable=False)


def downgrade() -> None:
    for name in (
        "fallback_used", "unfilled_quantity", "fill_status", "adverse_buffer_cost_rub",
        "depth_slippage_cost_rub", "bid_ask_spread_cost_rub", "consumed_levels",
        "worst_price", "vwap", "filled_quantity", "requested_quantity", "spread",
        "best_ask", "best_bid", "execution_snapshot_timestamp", "execution_data_source",
    ):
        op.drop_column("paper_transactions", name)
    op.alter_column("paper_transactions", "position_id", nullable=False)
