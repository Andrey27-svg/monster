"""Add continuous research evidence storage only.

Revision ID: 20260818_0022
Revises: 20260817_0021
"""
from alembic import op
import sqlalchemy as sa

revision = "20260818_0022"
down_revision = "20260817_0021"
branch_labels = None
depends_on = None

TABLES = ("research_timeframe_candles", "research_market_snapshots",
          "research_symbol_snapshots", "research_collector_events")

def _immutable(table):
    op.execute(f"""CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()""")

def upgrade():
    op.create_table("research_timeframe_candles",
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("timeframe", sa.String(10), nullable=False),
        sa.Column("open_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("close_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("provenance", sa.String(30), nullable=False),
        sa.Column("compression", sa.String(20), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_research_timeframe_candles_symbol", "research_timeframe_candles", ["symbol"])
    op.create_index("ix_research_timeframe_candles_timeframe", "research_timeframe_candles", ["timeframe"])
    op.create_index("ix_research_timeframe_candles_lookup", "research_timeframe_candles", ["symbol", "timeframe", "open_time"])
    op.create_table("research_market_snapshots",
        sa.Column("snapshot_id", sa.String(80), primary_key=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("builder_version", sa.String(80), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(20), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False))
    op.create_index("ix_research_market_snapshots_as_of", "research_market_snapshots", ["as_of"])
    op.create_index("ix_research_market_snapshots_state", "research_market_snapshots", ["state"])
    op.create_table("research_symbol_snapshots",
        sa.Column("snapshot_id", sa.String(80), primary_key=True),
        sa.Column("market_snapshot_id", sa.String(80), sa.ForeignKey("research_market_snapshots.snapshot_id"), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("knowledge_mode", sa.String(40), nullable=False),
        sa.Column("builder_version", sa.String(80), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(20), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False))
    for col in ("market_snapshot_id", "state", "knowledge_mode"):
        op.create_index(f"ix_research_symbol_snapshots_{col}", "research_symbol_snapshots", [col])
    op.create_index("ix_research_symbol_snapshots_symbol_as_of", "research_symbol_snapshots", ["symbol", "as_of"])
    op.create_table("research_collector_events",
        sa.Column("event_id", sa.String(80), primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(20), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False))
    for col in ("session_id", "event_type", "occurred_at"):
        op.create_index(f"ix_research_collector_events_{col}", "research_collector_events", [col])
    for table in TABLES: _immutable(table)

def downgrade():
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.drop_table(table)
