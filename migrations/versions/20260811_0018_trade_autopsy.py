"""Add immutable trade autopsy and experience memory.

Revision ID: 20260811_0018
Revises: 20260811_0017
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0018"
down_revision = "20260811_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_autopsies",
        sa.Column("autopsy_id", sa.String(36), primary_key=True),
        sa.Column("logical_autopsy_id", sa.String(36), nullable=False),
        sa.Column("previous_revision_id", sa.String(36), sa.ForeignKey("trade_autopsies.autopsy_id"), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("trade_id", sa.String(100), nullable=False),
        sa.Column("account_id", sa.String(100), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("entry_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("exit_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("analysis_mode", sa.String(40), nullable=False),
        sa.Column("process_quality", sa.String(20), nullable=False),
        sa.Column("outcome_quality", sa.String(20), nullable=False),
        sa.Column("primary_attribution", sa.String(50), nullable=False),
        sa.Column("evidence_strength", sa.String(20), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("protocol_version", sa.String(50), nullable=False),
        sa.Column("result_fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("logical_autopsy_id", "trade_id", "account_id", "symbol", "entry_time", "exit_time", "analysis_mode", "process_quality", "outcome_quality", "primary_attribution", "evidence_strength", "state"):
        op.create_index(f"ix_trade_autopsies_{column}", "trade_autopsies", [column])
    op.create_index("ix_trade_autopsies_trade_mode", "trade_autopsies", ["trade_id", "analysis_mode"])
    op.create_index("ix_trade_autopsies_symbol_entry", "trade_autopsies", ["symbol", "entry_time"])

    op.create_table(
        "experience_records",
        sa.Column("experience_id", sa.String(36), primary_key=True),
        sa.Column("autopsy_id", sa.String(36), sa.ForeignKey("trade_autopsies.autopsy_id"), nullable=False, unique=True),
        sa.Column("trade_id", sa.String(100), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("process_quality", sa.String(20), nullable=False),
        sa.Column("outcome_quality", sa.String(20), nullable=False),
        sa.Column("primary_attribution", sa.String(50), nullable=False),
        sa.Column("evidence_strength", sa.String(20), nullable=False),
        sa.Column("market_regime_at_entry", sa.String(30), nullable=True),
        sa.Column("shock_at_entry", sa.String(30), nullable=True),
        sa.Column("labels", sa.JSON(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
    )
    for column in ("trade_id", "symbol", "process_quality", "outcome_quality", "primary_attribution", "evidence_strength", "market_regime_at_entry", "shock_at_entry"):
        op.create_index(f"ix_experience_records_{column}", "experience_records", [column])

    op.create_table(
        "autopsy_audit_events",
        sa.Column("audit_id", sa.String(36), primary_key=True),
        sa.Column("autopsy_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("autopsy_id", "event_type", "occurred_at"):
        op.create_index(f"ix_autopsy_audit_events_{column}", "autopsy_audit_events", [column])

    op.execute("""
        CREATE TRIGGER trg_trade_autopsies_immutable
        BEFORE UPDATE OR DELETE ON trade_autopsies
        FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()
    """)
    op.execute("""
        CREATE TRIGGER trg_experience_records_immutable
        BEFORE UPDATE OR DELETE ON experience_records
        FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()
    """)
    op.execute("""
        CREATE TRIGGER trg_autopsy_audit_events_immutable
        BEFORE UPDATE OR DELETE ON autopsy_audit_events
        FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()
    """)


def downgrade() -> None:
    for table in ("autopsy_audit_events", "experience_records", "trade_autopsies"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.drop_table(table)
