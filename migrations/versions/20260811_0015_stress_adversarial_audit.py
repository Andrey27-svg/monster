"""Add immutable Stress and Adversarial Lab audit.

Revision ID: 20260811_0015
Revises: 20260811_0014
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0015"
down_revision = "20260811_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stress_adversarial_audits",
        sa.Column("result_fingerprint", sa.String(64), primary_key=True),
        sa.Column("scenario_id", sa.String(100), nullable=False),
        sa.Column("scenario_fingerprint", sa.String(64), nullable=False),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("violation_codes", sa.JSON(), nullable=False),
        sa.Column("fix_version", sa.String(80), nullable=True),
        sa.Column("compression", sa.String(20), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_stress_audits_scenario", "stress_adversarial_audits", ["scenario_id", "created_at"])
    op.create_index("ix_stress_audits_status_severity", "stress_adversarial_audits", ["status", "severity"])
    op.create_index("ix_stress_adversarial_audits_scenario_fingerprint", "stress_adversarial_audits", ["scenario_fingerprint"])
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_stress_audit_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'stress/adversarial audit rows are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_stress_audit_immutable
        BEFORE UPDATE OR DELETE ON stress_adversarial_audits
        FOR EACH ROW EXECUTE FUNCTION reject_stress_audit_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_stress_audit_immutable ON stress_adversarial_audits")
    op.execute("DROP FUNCTION IF EXISTS reject_stress_audit_mutation")
    op.drop_index("ix_stress_adversarial_audits_scenario_fingerprint", table_name="stress_adversarial_audits")
    op.drop_index("ix_stress_audits_status_severity", table_name="stress_adversarial_audits")
    op.drop_index("ix_stress_audits_scenario", table_name="stress_adversarial_audits")
    op.drop_table("stress_adversarial_audits")
