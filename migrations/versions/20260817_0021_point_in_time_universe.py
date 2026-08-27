"""Add append-only point-in-time research universe evidence.

Revision ID: 20260817_0021
Revises: 20260812_0020
Create Date: 2026-08-17
"""

from alembic import op
import sqlalchemy as sa


revision = "20260817_0021"
down_revision = "20260812_0020"
branch_labels = None
depends_on = None


TABLES = (
    "universe_assets", "universe_venue_instruments",
    "universe_lifecycle_events", "universe_symbol_history",
)


def _immutable(table: str) -> None:
    op.execute(f"""
        CREATE TRIGGER trg_{table}_immutable
        BEFORE UPDATE OR DELETE ON {table}
        FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()
    """)


def upgrade() -> None:
    op.create_table(
        "universe_assets",
        sa.Column("asset_id", sa.String(36), primary_key=True),
        sa.Column("identity_key", sa.String(180), nullable=False, unique=True),
        sa.Column("canonical_symbol", sa.String(50), nullable=False),
        sa.Column("first_known_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_universe_assets_canonical_symbol", "universe_assets", ["canonical_symbol"])
    op.create_index("ix_universe_assets_first_known_at", "universe_assets", ["first_known_at"])
    op.create_table(
        "universe_venue_instruments",
        sa.Column("instrument_id", sa.String(36), primary_key=True),
        sa.Column("asset_id", sa.String(36), sa.ForeignKey("universe_assets.asset_id"), nullable=False),
        sa.Column("venue", sa.String(20), nullable=False),
        sa.Column("market_type", sa.String(20), nullable=False),
        sa.Column("venue_symbol", sa.String(80), nullable=False),
        sa.Column("quote_asset", sa.String(50), nullable=False),
        sa.Column("source_instrument_id", sa.String(180), nullable=False),
        sa.Column("first_known_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("venue", "source_instrument_id", name="uq_universe_venue_source_instrument"),
    )
    for col in ("asset_id", "venue", "market_type", "venue_symbol", "quote_asset", "first_known_at"):
        op.create_index(f"ix_universe_venue_instruments_{col}", "universe_venue_instruments", [col])
    op.create_table(
        "universe_lifecycle_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("instrument_id", sa.String(36), sa.ForeignKey("universe_venue_instruments.instrument_id"), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for col in ("instrument_id", "status", "effective_at", "observed_at", "recorded_at"):
        op.create_index(f"ix_universe_lifecycle_events_{col}", "universe_lifecycle_events", [col])
    op.create_index("ix_universe_lifecycle_point_in_time", "universe_lifecycle_events",
                    ["instrument_id", "effective_at", "observed_at", "recorded_at"])
    op.create_table(
        "universe_symbol_history",
        sa.Column("symbol_event_id", sa.String(36), primary_key=True),
        sa.Column("asset_id", sa.String(36), sa.ForeignKey("universe_assets.asset_id"), nullable=False),
        sa.Column("symbol", sa.String(50), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for col in ("asset_id", "symbol", "effective_from", "observed_at", "recorded_at"):
        op.create_index(f"ix_universe_symbol_history_{col}", "universe_symbol_history", [col])
    op.create_index("ix_universe_symbol_point_in_time", "universe_symbol_history",
                    ["asset_id", "effective_from", "observed_at", "recorded_at"])
    for table in TABLES:
        _immutable(table)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.drop_table(table)
