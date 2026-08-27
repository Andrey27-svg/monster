"""Add immutable Phase 9.0A agent research sandbox records.

Revision ID: 20260812_0020
Revises: 20260811_0019
Create Date: 2026-08-12
"""

from alembic import op
import sqlalchemy as sa


revision = "20260812_0020"
down_revision = "20260811_0019"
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
        "agent_research_runs",
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column("subject_type", sa.String(50), nullable=False),
        sa.Column("subject_id", sa.String(160), nullable=False),
        sa.Column("analysis_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("analysis_mode", sa.String(40), nullable=False),
        sa.Column("knowledge_mode", sa.String(40), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("bundle_fingerprint", sa.String(64), nullable=False),
        sa.Column("provider_config_fingerprint", sa.String(64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
    )
    for col in ("subject_type", "subject_id", "analysis_time", "analysis_mode", "knowledge_mode", "status", "bundle_fingerprint", "provider_config_fingerprint", "completed_at"):
        op.create_index(f"ix_agent_research_runs_{col}", "agent_research_runs", [col])
    op.create_table(
        "agent_opinions",
        sa.Column("opinion_id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("agent_role", sa.String(30), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("strength", sa.String(30), nullable=False),
        sa.Column("input_fingerprint", sa.String(64), nullable=False),
        sa.Column("output_fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
        sa.UniqueConstraint("run_id", "agent_role", name="uq_agent_opinion_role"),
    )
    for col in ("run_id", "agent_role", "status", "strength"):
        op.create_index(f"ix_agent_opinions_{col}", "agent_opinions", [col])
    op.create_table(
        "agent_conclusions",
        sa.Column("conclusion_id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("overall_state", sa.String(40), nullable=False),
        sa.Column("evidence_strength", sa.String(30), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("compression", sa.String(30), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
        sa.UniqueConstraint("run_id"),
    )
    for col in ("run_id", "overall_state", "evidence_strength"):
        op.create_index(f"ix_agent_conclusions_{col}", "agent_conclusions", [col])
    op.create_table(
        "agent_audit_events",
        sa.Column("audit_id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(50), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("object_id", sa.String(160), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for col in ("run_id", "event_type", "occurred_at", "object_id"):
        op.create_index(f"ix_agent_audit_events_{col}", "agent_audit_events", [col])
    for table in ("agent_research_runs", "agent_opinions", "agent_conclusions", "agent_audit_events"):
        _immutable(table)


def downgrade() -> None:
    for table in ("agent_audit_events", "agent_conclusions", "agent_opinions", "agent_research_runs"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.drop_table(table)
