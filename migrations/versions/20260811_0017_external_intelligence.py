"""Add deterministic external information intelligence.

Revision ID: 20260811_0017
Revises: 20260811_0016
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0017"
down_revision = "20260811_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_sources",
        sa.Column("source_id", sa.String(100), primary_key=True),
        sa.Column("source_type", sa.String(30), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("canonical_domain", sa.String(255), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("config_fingerprint", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_external_sources_source_type", "external_sources", ["source_type"])
    op.create_index("ix_external_sources_enabled", "external_sources", ["enabled"])
    op.create_table(
        "external_source_cursors",
        sa.Column("source_id", sa.String(100), sa.ForeignKey("external_sources.source_id"), primary_key=True),
        sa.Column("last_seen_document", sa.String(500), nullable=True),
        sa.Column("last_successful_poll", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_live_observation", sa.DateTime(timezone=True), nullable=True),
        sa.Column("coverage_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("coverage_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backfill_status", sa.String(30), nullable=False),
        sa.Column("health", sa.String(30), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_external_source_cursors_backfill_status", "external_source_cursors", ["backfill_status"])
    op.create_index("ix_external_source_cursors_health", "external_source_cursors", ["health"])
    op.create_table(
        "external_documents",
        sa.Column("document_id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(100), sa.ForeignKey("external_sources.source_id"), nullable=False),
        sa.Column("identity_fingerprint", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("canonical_url", sa.String(1000), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingestion_mode", sa.String(30), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("identity_fingerprint", "content_hash", name="uq_external_document_version"),
    )
    for name, columns in (
        ("ix_external_documents_source_id", ["source_id"]),
        ("ix_external_documents_identity_fingerprint", ["identity_fingerprint"]),
        ("ix_external_documents_content_hash", ["content_hash"]),
        ("ix_external_documents_published_at", ["published_at"]),
        ("ix_external_documents_first_seen_at", ["first_seen_at"]),
        ("ix_external_documents_ingestion_mode", ["ingestion_mode"]),
        ("ix_external_documents_status", ["status"]),
        ("ix_external_documents_source_published", ["source_id", "published_at"]),
        ("ix_external_documents_first_seen", ["first_seen_at"]),
    ):
        op.create_index(name, "external_documents", columns)
    op.create_table(
        "external_document_observations",
        sa.Column("observation_id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("external_documents.document_id"), nullable=False),
        sa.Column("source_id", sa.String(100), sa.ForeignKey("external_sources.source_id"), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingestion_mode", sa.String(30), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("document_id", "source_id", "observed_at", "ingestion_mode"):
        op.create_index(f"ix_external_document_observations_{column}", "external_document_observations", [column])
    op.create_table(
        "external_content_clusters",
        sa.Column("cluster_id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_external_content_clusters_created_at", "external_content_clusters", ["created_at"])
    op.create_table(
        "external_cluster_memberships",
        sa.Column("cluster_id", sa.String(36), sa.ForeignKey("external_content_clusters.cluster_id"), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("external_documents.document_id"), primary_key=True),
        sa.Column("independence_group", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_external_cluster_memberships_independence_group", "external_cluster_memberships", ["independence_group"])
    op.create_table(
        "external_document_relations",
        sa.Column("relation_id", sa.String(36), primary_key=True),
        sa.Column("from_document_id", sa.String(36), sa.ForeignKey("external_documents.document_id"), nullable=False),
        sa.Column("to_document_id", sa.String(36), sa.ForeignKey("external_documents.document_id"), nullable=False),
        sa.Column("relation_type", sa.String(30), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("from_document_id", "to_document_id", "relation_type"):
        op.create_index(f"ix_external_document_relations_{column}", "external_document_relations", [column])
    op.create_table(
        "external_claim_candidates",
        sa.Column("claim_id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("external_documents.document_id"), nullable=False),
        sa.Column("source_id", sa.String(100), sa.ForeignKey("external_sources.source_id"), nullable=False),
        sa.Column("claim_category", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("document_id", "source_id", "claim_category", "created_at"):
        op.create_index(f"ix_external_claim_candidates_{column}", "external_claim_candidates", [column])
    op.create_table(
        "external_claim_outcomes",
        sa.Column("outcome_id", sa.String(36), primary_key=True),
        sa.Column("claim_id", sa.String(36), sa.ForeignKey("external_claim_candidates.claim_id"), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_external_claim_outcomes_claim_id", "external_claim_outcomes", ["claim_id"])
    op.create_index("ix_external_claim_outcomes_status", "external_claim_outcomes", ["status"])
    op.create_table(
        "external_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_known_publication_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_by_monster", sa.DateTime(timezone=True), nullable=False),
        sa.Column("initial_status", sa.String(30), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for name, columns in (
        ("ix_external_events_event_type", ["event_type"]),
        ("ix_external_events_event_time", ["event_time"]),
        ("ix_external_events_first_seen_by_monster", ["first_seen_by_monster"]),
        ("ix_external_events_initial_status", ["initial_status"]),
        ("ix_external_events_type_seen", ["event_type", "first_seen_by_monster"]),
    ):
        op.create_index(name, "external_events", columns)
    op.create_table(
        "external_event_statuses",
        sa.Column("status_observation_id", sa.String(36), primary_key=True),
        sa.Column("event_id", sa.String(36), sa.ForeignKey("external_events.event_id"), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("event_id", "status", "observed_at"):
        op.create_index(f"ix_external_event_statuses_{column}", "external_event_statuses", [column])
    op.create_table(
        "external_reliability_profiles",
        sa.Column("profile_id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(100), sa.ForeignKey("external_sources.source_id"), nullable=False),
        sa.Column("claim_category", sa.String(40), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("source_id", "claim_category", "calculated_at"):
        op.create_index(f"ix_external_reliability_profiles_{column}", "external_reliability_profiles", [column])
    op.create_table(
        "external_collector_health",
        sa.Column("source_id", sa.String(100), sa.ForeignKey("external_sources.source_id"), primary_key=True),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_external_collector_health_state", "external_collector_health", ["state"])
    op.create_table(
        "external_audit_events",
        sa.Column("audit_id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("source_id", sa.String(100), nullable=True),
        sa.Column("object_id", sa.String(100), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    for column in ("event_type", "source_id", "object_id", "occurred_at"):
        op.create_index(f"ix_external_audit_events_{column}", "external_audit_events", [column])

    op.execute("""
        CREATE OR REPLACE FUNCTION reject_external_intelligence_mutation()
        RETURNS trigger AS $$ BEGIN
          RAISE EXCEPTION 'external intelligence evidence is append-only';
        END; $$ LANGUAGE plpgsql
    """)
    immutable = (
        "external_sources", "external_documents", "external_document_observations",
        "external_content_clusters", "external_cluster_memberships", "external_document_relations",
        "external_claim_candidates", "external_claim_outcomes", "external_events",
        "external_event_statuses", "external_reliability_profiles", "external_audit_events",
    )
    for table in immutable:
        op.execute(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_external_intelligence_mutation()")


def downgrade() -> None:
    immutable = (
        "external_sources", "external_documents", "external_document_observations",
        "external_content_clusters", "external_cluster_memberships", "external_document_relations",
        "external_claim_candidates", "external_claim_outcomes", "external_events",
        "external_event_statuses", "external_reliability_profiles", "external_audit_events",
    )
    for table in immutable:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
    op.execute("DROP FUNCTION IF EXISTS reject_external_intelligence_mutation")
    for table in (
        "external_audit_events", "external_collector_health", "external_reliability_profiles",
        "external_event_statuses", "external_events", "external_claim_outcomes",
        "external_claim_candidates", "external_document_relations", "external_cluster_memberships",
        "external_content_clusters", "external_document_observations", "external_documents",
        "external_source_cursors", "external_sources",
    ):
        op.drop_table(table)
