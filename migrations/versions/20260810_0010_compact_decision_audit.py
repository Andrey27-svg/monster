"""Add compact immutable decision audit and content-addressed payloads.

Revision ID: 20260810_0010
Revises: 20260810_0009
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260810_0010"
down_revision = "20260810_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decision_audit_payloads",
        sa.Column("payload_fingerprint", sa.String(64), primary_key=True),
        sa.Column("payload_type", sa.String(30), nullable=False),
        sa.Column("schema_version", sa.String(30), nullable=False),
        sa.Column("compression", sa.String(20), nullable=False),
        sa.Column("payload_bytes", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_decision_audit_payloads_payload_type",
        "decision_audit_payloads",
        ["payload_type"],
    )
    op.create_table(
        "decision_audit_contexts",
        sa.Column(
            "account_id",
            sa.String(36),
            sa.ForeignKey("paper_accounts.account_id"),
            primary_key=True,
        ),
        sa.Column("experiment_id", sa.String(36), nullable=True),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("member_id", sa.String(100), nullable=True),
        sa.Column("strategy_config_fingerprint", sa.String(64), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(64), nullable=True),
        sa.Column("dataset_manifest_fingerprint", sa.String(64), nullable=True),
        sa.Column(
            "policy_payload_fingerprint",
            sa.String(64),
            sa.ForeignKey("decision_audit_payloads.payload_fingerprint"),
            nullable=False,
        ),
        sa.Column("context_fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_decision_audit_contexts_experiment_id",
        "decision_audit_contexts",
        ["experiment_id"],
    )
    op.create_index(
        "ix_decision_audit_contexts_run_id",
        "decision_audit_contexts",
        ["run_id"],
    )
    op.create_table(
        "decision_audit_outcomes",
        sa.Column("decision_id", sa.String(36), primary_key=True),
        sa.Column("account_id", sa.String(36), primary_key=True),
        sa.Column("risk_decision_id", sa.String(36), nullable=True),
        sa.Column("risk_status", sa.String(20), nullable=True),
        sa.Column("approved_notional_rub", sa.Numeric(38, 18), nullable=True),
        sa.Column("paper_transaction_id", sa.String(100), nullable=True),
        sa.Column("position_id", sa.String(36), nullable=True),
        sa.Column("execution_status", sa.String(30), nullable=False),
        sa.Column("execution_error", sa.String(500), nullable=True),
        sa.Column("outcome_payload", sa.LargeBinary(), nullable=False),
        sa.Column("outcome_fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_decision_audit_outcomes_account_id",
        "decision_audit_outcomes",
        ["account_id"],
    )
    op.create_index(
        "ix_decision_audit_outcomes_position_id",
        "decision_audit_outcomes",
        ["position_id"],
    )
    op.create_table(
        "decision_audit_corrections",
        sa.Column("correction_id", sa.String(36), primary_key=True),
        sa.Column("decision_id", sa.String(36), nullable=False),
        sa.Column("account_id", sa.String(36), nullable=False),
        sa.Column("supersedes_correction_id", sa.String(36), nullable=True),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("correction_payload", sa.JSON(), nullable=False),
        sa.Column("correction_fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_decision_audit_corrections_decision_id",
        "decision_audit_corrections",
        ["decision_id"],
    )
    op.create_index(
        "ix_decision_audit_corrections_account_id",
        "decision_audit_corrections",
        ["account_id"],
    )
    with op.batch_alter_table("decision_audits") as batch:
        batch.alter_column("decision_payload", existing_type=sa.JSON(), nullable=True)
        batch.add_column(
            sa.Column(
                "audit_schema_version",
                sa.String(30),
                nullable=False,
                server_default="legacy-v1",
            )
        )
        batch.add_column(sa.Column("policy_payload_fingerprint", sa.String(64)))
        batch.add_column(sa.Column("market_payload_fingerprint", sa.String(64)))
        batch.add_column(sa.Column("feature_snapshot_fingerprint", sa.String(64)))
        batch.add_column(sa.Column("scanner_snapshot_fingerprint", sa.String(64)))
        batch.add_column(sa.Column("context_fingerprint", sa.String(64)))
        batch.add_column(sa.Column("context_payload", sa.LargeBinary()))
        batch.add_column(sa.Column("invalidation", sa.String(200)))
        batch.add_column(sa.Column("stop_reference", sa.Numeric(38, 18)))
        batch.add_column(sa.Column("take_profit_reference", sa.Numeric(38, 18)))
        batch.add_column(sa.Column("max_holding_seconds", sa.Integer()))
        batch.add_column(
            sa.Column(
                "integrity_state",
                sa.String(20),
                nullable=False,
                server_default="VALID",
            )
        )
        batch.create_foreign_key(
            "fk_decision_audits_policy_payload",
            "decision_audit_payloads",
            ["policy_payload_fingerprint"],
            ["payload_fingerprint"],
        )
        batch.create_foreign_key(
            "fk_decision_audits_market_payload",
            "decision_audit_payloads",
            ["market_payload_fingerprint"],
            ["payload_fingerprint"],
        )
    op.create_index(
        "ix_decision_audits_compact_history",
        "decision_audits",
        ["account_id", "as_of", "symbol"],
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            CREATE FUNCTION monster_reject_compact_audit_mutation()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF TG_OP = 'DELETE' OR OLD.audit_schema_version = 'compact-v1' THEN
                RAISE EXCEPTION 'compact decision audit is immutable';
              END IF;
              RETURN OLD;
            END $$
            """
        )
        op.execute(
            """
            CREATE TRIGGER trg_decision_audits_immutable
            BEFORE UPDATE OR DELETE ON decision_audits
            FOR EACH ROW EXECUTE FUNCTION monster_reject_compact_audit_mutation()
            """
        )
        op.execute(
            """
            CREATE FUNCTION monster_reject_immutable_audit_mutation()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              RAISE EXCEPTION 'immutable audit storage cannot be updated or deleted';
            END $$
            """
        )
        for table_name in (
            "decision_audit_payloads",
            "decision_audit_contexts",
            "decision_audit_outcomes",
            "decision_audit_corrections",
        ):
            op.execute(
                f"""
                CREATE TRIGGER trg_{table_name}_immutable
                BEFORE UPDATE OR DELETE ON {table_name}
                FOR EACH ROW EXECUTE FUNCTION monster_reject_immutable_audit_mutation()
                """
            )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table_name in (
            "decision_audit_corrections",
            "decision_audit_outcomes",
            "decision_audit_contexts",
            "decision_audit_payloads",
        ):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_immutable ON {table_name}")
        op.execute("DROP FUNCTION IF EXISTS monster_reject_immutable_audit_mutation()")
        op.execute("DROP TRIGGER IF EXISTS trg_decision_audits_immutable ON decision_audits")
        op.execute("DROP FUNCTION IF EXISTS monster_reject_compact_audit_mutation()")
    op.drop_index("ix_decision_audits_compact_history", table_name="decision_audits")
    with op.batch_alter_table("decision_audits") as batch:
        batch.drop_constraint("fk_decision_audits_market_payload", type_="foreignkey")
        batch.drop_constraint("fk_decision_audits_policy_payload", type_="foreignkey")
        for column in (
            "integrity_state",
            "max_holding_seconds",
            "take_profit_reference",
            "stop_reference",
            "invalidation",
            "context_payload",
            "context_fingerprint",
            "scanner_snapshot_fingerprint",
            "feature_snapshot_fingerprint",
            "market_payload_fingerprint",
            "policy_payload_fingerprint",
            "audit_schema_version",
        ):
            batch.drop_column(column)
        batch.alter_column("decision_payload", existing_type=sa.JSON(), nullable=False)
    op.drop_table("decision_audit_corrections")
    op.drop_table("decision_audit_outcomes")
    op.drop_table("decision_audit_contexts")
    op.drop_table("decision_audit_payloads")
