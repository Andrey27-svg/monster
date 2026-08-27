"""Add append-only forward integrity and shadow quality evidence.

Revision ID: 20260821_0025
Revises: 20260820_0024
"""

from alembic import op
import sqlalchemy as sa


revision = "20260821_0025"
down_revision = "20260820_0024"
branch_labels = None
depends_on = None

TABLES = (
    "research_forward_trial_events",
    "research_forward_n_checkpoints",
    "research_pump_events",
    "research_missed_opportunities",
    "research_decision_quality",
)


def _immutable(table: str) -> None:
    op.execute(
        f"""CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table}
        FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()"""
    )


def upgrade() -> None:
    op.create_table(
        "research_forward_trial_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("enrollment_id", sa.String(36), nullable=True),
        sa.Column("trade_id", sa.String(100), nullable=True),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(120), nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("experiment_id", "sequence", name="uq_research_forward_trial_sequence"),
    )
    for name in ("experiment_id", "enrollment_id", "trade_id", "event_type", "event_time", "recorded_at"):
        op.create_index(f"ix_research_forward_trial_events_{name}", "research_forward_trial_events", [name])
    op.create_table(
        "research_forward_n_checkpoints",
        sa.Column("checkpoint_id", sa.String(36), primary_key=True),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("authoritative_n", sa.Integer(), nullable=False),
        sa.Column("ledger_last_sequence", sa.BigInteger(), nullable=False),
        sa.Column("ledger_fingerprint", sa.String(64), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(120), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_research_forward_n_checkpoints_experiment_id", "research_forward_n_checkpoints", ["experiment_id"])
    op.create_index("ix_research_forward_n_checkpoints_recorded_at", "research_forward_n_checkpoints", ["recorded_at"])
    op.create_table(
        "research_pump_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("direction", sa.String(20), nullable=False),
        sa.Column("severity", sa.String(30), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("detected_at", "direction", "severity"):
        op.create_index(f"ix_research_pump_events_{name}", "research_pump_events", [name])
    op.create_table(
        "research_missed_opportunities",
        sa.Column("observation_id", sa.String(36), primary_key=True),
        sa.Column("pump_event_id", sa.String(36), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("classification", sa.String(40), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("pump_event_id", "symbol", "classification", "observed_at"):
        op.create_index(f"ix_research_missed_opportunities_{name}", "research_missed_opportunities", [name])
    op.create_table(
        "research_decision_quality",
        sa.Column("assessment_id", sa.String(36), primary_key=True),
        sa.Column("enrollment_id", sa.String(36), nullable=False),
        sa.Column("trade_id", sa.String(100), nullable=False),
        sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("process_quality", sa.String(40), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("process_input_fingerprint", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("enrollment_id", "trade_id", "assessed_at", "process_quality", "outcome"):
        op.create_index(f"ix_research_decision_quality_{name}", "research_decision_quality", [name])
    for table in TABLES:
        _immutable(table)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.drop_table(table)
