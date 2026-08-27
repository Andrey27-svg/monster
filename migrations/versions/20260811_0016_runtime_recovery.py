"""Add durable runtime recovery and market provenance.

Revision ID: 20260811_0016
Revises: 20260811_0015
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0016"
down_revision = "20260811_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "runtime_sessions",
        sa.Column("session_id", sa.String(36), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_heartbeat", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("clean_shutdown", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("shutdown_type", sa.String(30), nullable=False),
        sa.Column("startup_mode", sa.String(30), nullable=False),
        sa.Column("runtime_state", sa.String(40), nullable=False),
        sa.Column("reconciliation_status", sa.String(30), nullable=False),
        sa.Column("catchup_status", sa.String(30), nullable=False),
        sa.Column("market_gap_summary", sa.JSON(), nullable=False),
        sa.Column("backfill_summary", sa.JSON(), nullable=False),
        sa.Column("version", sa.String(40), nullable=False),
        sa.Column("config_fingerprint", sa.String(64), nullable=False),
        sa.Column("schema_revision", sa.String(40), nullable=True),
    )
    op.create_index("ix_runtime_sessions_started_at", "runtime_sessions", ["started_at"])
    op.create_index("ix_runtime_sessions_runtime_state", "runtime_sessions", ["runtime_state"])
    op.create_index("ix_runtime_sessions_config_fingerprint", "runtime_sessions", ["config_fingerprint"])
    op.create_table(
        "runtime_transition_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("runtime_sessions.session_id"), nullable=False),
        sa.Column("state", sa.String(40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
    )
    op.create_index("ix_runtime_transition_events_session_id", "runtime_transition_events", ["session_id"])
    op.create_table(
        "runtime_recovery_events",
        sa.Column("event_key", sa.String(240), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("runtime_sessions.session_id"), nullable=False),
        sa.Column("event_type", sa.String(50), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("risk_decision_id", sa.String(36), nullable=True),
        sa.Column("command_id", sa.String(100), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_runtime_recovery_events_session_id", "runtime_recovery_events", ["session_id"])
    op.create_index("ix_runtime_recovery_events_risk_decision_id", "runtime_recovery_events", ["risk_decision_id"])
    op.create_table(
        "runtime_source_cursors",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("venue", sa.String(30), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("timeframe", sa.String(10), nullable=False),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("last_seen_event", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_successful_poll", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_live_observation", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backfill_cursor", sa.DateTime(timezone=True), nullable=True),
        sa.Column("coverage_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("coverage_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("coverage_status", sa.String(30), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("venue", "symbol", "timeframe", "source", name="uq_runtime_source_cursor"),
    )
    op.create_table(
        "market_provenance_ranges",
        sa.Column("source_fingerprint", sa.String(64), primary_key=True),
        sa.Column("venue", sa.String(30), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("timeframe", sa.String(10), nullable=False),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("event_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingestion_mode", sa.String(30), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False),
    )
    op.create_index("ix_market_provenance_ranges_symbol", "market_provenance_ranges", ["symbol"])
    op.execute("""
        CREATE OR REPLACE FUNCTION reject_runtime_append_only_mutation()
        RETURNS trigger AS $$ BEGIN
          RAISE EXCEPTION 'runtime audit/provenance rows are append-only';
        END; $$ LANGUAGE plpgsql
    """)
    for table in ("runtime_transition_events", "runtime_recovery_events", "market_provenance_ranges"):
        op.execute(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_runtime_append_only_mutation()")
    op.execute("""
        CREATE OR REPLACE FUNCTION protect_closed_runtime_session()
        RETURNS trigger AS $$ BEGIN
          IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND OLD.ended_at IS NOT NULL) THEN
            RAISE EXCEPTION 'closed runtime sessions are immutable';
          END IF;
          RETURN NEW;
        END; $$ LANGUAGE plpgsql
    """)
    op.execute("CREATE TRIGGER trg_runtime_sessions_closed_immutable BEFORE UPDATE OR DELETE ON runtime_sessions FOR EACH ROW EXECUTE FUNCTION protect_closed_runtime_session()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_runtime_sessions_closed_immutable ON runtime_sessions")
    op.execute("DROP FUNCTION IF EXISTS protect_closed_runtime_session")
    for table in ("runtime_transition_events", "runtime_recovery_events", "market_provenance_ranges"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
    op.execute("DROP FUNCTION IF EXISTS reject_runtime_append_only_mutation")
    op.drop_index("ix_market_provenance_ranges_symbol", table_name="market_provenance_ranges")
    op.drop_table("market_provenance_ranges")
    op.drop_table("runtime_source_cursors")
    op.drop_index("ix_runtime_recovery_events_risk_decision_id", table_name="runtime_recovery_events")
    op.drop_index("ix_runtime_recovery_events_session_id", table_name="runtime_recovery_events")
    op.drop_table("runtime_recovery_events")
    op.drop_index("ix_runtime_transition_events_session_id", table_name="runtime_transition_events")
    op.drop_table("runtime_transition_events")
    op.drop_index("ix_runtime_sessions_config_fingerprint", table_name="runtime_sessions")
    op.drop_index("ix_runtime_sessions_runtime_state", table_name="runtime_sessions")
    op.drop_index("ix_runtime_sessions_started_at", table_name="runtime_sessions")
    op.drop_table("runtime_sessions")
