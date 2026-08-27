"""Create OHLCV candle storage.

Revision ID: 20260809_0002
Revises: 20260809_0001
Create Date: 2026-08-09
"""

from alembic import op
import sqlalchemy as sa


revision = "20260809_0002"
down_revision = "20260809_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ohlcv_candles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("timeframe", sa.String(length=10), nullable=False),
        sa.Column("open_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("close_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("open", sa.Numeric(38, 18), nullable=False),
        sa.Column("high", sa.Numeric(38, 18), nullable=False),
        sa.Column("low", sa.Numeric(38, 18), nullable=False),
        sa.Column("close", sa.Numeric(38, 18), nullable=False),
        sa.Column("volume", sa.Numeric(38, 18), nullable=False),
        sa.Column("quote_volume", sa.Numeric(38, 18), nullable=True),
        sa.Column("number_of_trades", sa.Integer(), nullable=True),
        sa.Column("is_closed", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "symbol", "timeframe", "open_time", "source", name="uq_ohlcv_identity"
        ),
    )
    op.create_index("ix_ohlcv_candles_symbol", "ohlcv_candles", ["symbol"])
    op.create_index("ix_ohlcv_candles_timeframe", "ohlcv_candles", ["timeframe"])
    op.create_index("ix_ohlcv_candles_open_time", "ohlcv_candles", ["open_time"])
    op.create_index("ix_ohlcv_candles_is_closed", "ohlcv_candles", ["is_closed"])


def downgrade() -> None:
    op.drop_index("ix_ohlcv_candles_is_closed", table_name="ohlcv_candles")
    op.drop_index("ix_ohlcv_candles_open_time", table_name="ohlcv_candles")
    op.drop_index("ix_ohlcv_candles_timeframe", table_name="ohlcv_candles")
    op.drop_index("ix_ohlcv_candles_symbol", table_name="ohlcv_candles")
    op.drop_table("ohlcv_candles")
