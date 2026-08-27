"""Add append-only on-chain and event research intelligence storage only.

Revision ID: 20260820_0024
Revises: 20260818_0023
"""

from alembic import op
import sqlalchemy as sa


revision = "20260820_0024"
down_revision = "20260818_0023"
branch_labels = None
depends_on = None

TABLES = (
    "research_intelligence_evidence",
    "research_entity_mappings",
    "research_influence_entities",
    "research_project_documents",
    "research_source_audits",
)


def _immutable(table: str) -> None:
    op.execute(
        f"""CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table}
        FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()"""
    )


def upgrade() -> None:
    op.create_table(
        "research_intelligence_evidence",
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("evidence_type", sa.String(60), nullable=False),
        sa.Column("asset_ids", sa.JSON(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingestion_mode", sa.String(30), nullable=False),
        sa.Column("source", sa.String(160), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("evidence_type", "observed_at", "recorded_at", "ingestion_mode", "source"):
        op.create_index(f"ix_research_intelligence_evidence_{name}",
                        "research_intelligence_evidence", [name])
    op.create_table(
        "research_entity_mappings",
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("chain", sa.String(60), nullable=False),
        sa.Column("address", sa.String(180), nullable=False),
        sa.Column("entity_id", sa.String(160), nullable=False),
        sa.Column("entity_type", sa.String(60), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("chain", "address", "entity_id", "entity_type", "observed_at"):
        op.create_index(f"ix_research_entity_mappings_{name}",
                        "research_entity_mappings", [name])
    op.create_index("ix_research_entity_mapping_lookup", "research_entity_mappings",
                    ["chain", "address", "observed_at"])

    op.create_table(
        "research_influence_entities",
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("entity_id", sa.String(160), nullable=False),
        sa.Column("entity_type", sa.String(60), nullable=False),
        sa.Column("related_assets", sa.JSON(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("entity_id", "entity_type", "observed_at"):
        op.create_index(f"ix_research_influence_entities_{name}",
                        "research_influence_entities", [name])

    op.create_table(
        "research_project_documents",
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("project_id", sa.String(160), nullable=False),
        sa.Column("asset_id", sa.String(160), nullable=False),
        sa.Column("version", sa.String(100), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("project_id", "asset_id", "observed_at", "content_hash"):
        op.create_index(f"ix_research_project_documents_{name}",
                        "research_project_documents", [name])

    op.create_table(
        "research_source_audits",
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("provider", sa.String(160), nullable=False),
        sa.Column("access_class", sa.String(40), nullable=False),
        sa.Column("activated", sa.Boolean(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name in ("provider", "access_class", "checked_at"):
        op.create_index(f"ix_research_source_audits_{name}",
                        "research_source_audits", [name])

    for table in TABLES:
        _immutable(table)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.drop_table(table)
