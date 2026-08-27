"""Create paper exchange persistence.

Revision ID: 20260810_0003
Revises: 20260809_0002
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260810_0003"
down_revision = "20260809_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "paper_accounts",
        sa.Column("account_id", sa.String(36), primary_key=True),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("starting_balance", sa.Numeric(38, 18), nullable=False),
        sa.Column("cash_balance", sa.Numeric(38, 18), nullable=False),
        sa.Column("reserved_balance", sa.Numeric(38, 18), nullable=False),
        sa.Column("realized_pnl", sa.Numeric(38, 18), nullable=False),
        sa.Column("total_fees", sa.Numeric(38, 18), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "paper_positions",
        sa.Column("position_id", sa.String(36), primary_key=True),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False),
        sa.Column("thesis_id", sa.String(100), nullable=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("average_entry_price", sa.Numeric(38, 18), nullable=False),
        sa.Column("quantity", sa.Numeric(38, 18), nullable=False),
        sa.Column("initial_notional", sa.Numeric(38, 18), nullable=False),
        sa.Column("current_notional", sa.Numeric(38, 18), nullable=False),
        sa.Column("realized_pnl", sa.Numeric(38, 18), nullable=False),
        sa.Column("fees_paid", sa.Numeric(38, 18), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_paper_positions_account_id", "paper_positions", ["account_id"])
    op.create_index("ix_paper_positions_symbol", "paper_positions", ["symbol"])
    op.create_index("ix_paper_positions_status", "paper_positions", ["status"])
    op.create_table(
        "paper_transactions",
        sa.Column("transaction_id", sa.String(36), primary_key=True),
        sa.Column("command_id", sa.String(100), nullable=False),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False),
        sa.Column("position_id", sa.String(36), sa.ForeignKey("paper_positions.position_id"), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("market_price_usdt", sa.Numeric(38, 18), nullable=False),
        sa.Column("execution_price_usdt", sa.Numeric(38, 18), nullable=False),
        sa.Column("rub_per_usdt", sa.Numeric(38, 18), nullable=False),
        sa.Column("requested_notional_rub", sa.Numeric(38, 18), nullable=True),
        sa.Column("requested_fraction", sa.Numeric(38, 18), nullable=True),
        sa.Column("spread_cost_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("slippage_cost_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("fee_rub", sa.Numeric(38, 18), nullable=False),
        sa.Column("quantity", sa.Numeric(38, 18), nullable=False),
        sa.Column("balance_before", sa.Numeric(38, 18), nullable=False),
        sa.Column("balance_after", sa.Numeric(38, 18), nullable=False),
        sa.Column("realized_pnl_rub", sa.Numeric(38, 18), nullable=False),
    )
    op.create_index("ix_paper_transactions_command_id", "paper_transactions", ["command_id"], unique=True)
    op.create_index("ix_paper_transactions_account_id", "paper_transactions", ["account_id"])
    op.create_index("ix_paper_transactions_position_id", "paper_transactions", ["position_id"])


def downgrade() -> None:
    op.drop_index("ix_paper_transactions_position_id", table_name="paper_transactions")
    op.drop_index("ix_paper_transactions_account_id", table_name="paper_transactions")
    op.drop_index("ix_paper_transactions_command_id", table_name="paper_transactions")
    op.drop_table("paper_transactions")
    op.drop_index("ix_paper_positions_status", table_name="paper_positions")
    op.drop_index("ix_paper_positions_symbol", table_name="paper_positions")
    op.drop_index("ix_paper_positions_account_id", table_name="paper_positions")
    op.drop_table("paper_positions")
    op.drop_table("paper_accounts")
