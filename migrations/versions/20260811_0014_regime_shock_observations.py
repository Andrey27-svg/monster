"""Add immutable market regime and systemic shock observations.

Revision ID: 20260811_0014
Revises: 20260811_0013
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0014"
down_revision = "20260811_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "regime_shock_observations",
        sa.Column("observation_fingerprint", sa.String(64), primary_key=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("regime_version", sa.String(40), nullable=False),
        sa.Column("shock_version", sa.String(40), nullable=False),
        sa.Column("config_fingerprint", sa.String(64), nullable=False),
        sa.Column("regime_fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("shock_fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("regime_state", sa.String(40), nullable=False),
        sa.Column("shock_state", sa.String(40), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(64), nullable=True),
        sa.Column("manifest_fingerprint", sa.String(64), nullable=True),
        sa.Column("compression", sa.String(20), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("uncompressed_bytes", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_regime_shock_observations_as_of",
        "regime_shock_observations",
        ["as_of"],
    )
    op.create_index(
        "ix_regime_shock_observations_states",
        "regime_shock_observations",
        ["regime_state", "shock_state"],
    )
    op.create_index(
        "ix_regime_shock_observations_config_fingerprint",
        "regime_shock_observations",
        ["config_fingerprint"],
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_regime_shock_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'regime/shock audit rows are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_regime_shock_immutable
        BEFORE UPDATE OR DELETE ON regime_shock_observations
        FOR EACH ROW EXECUTE FUNCTION reject_regime_shock_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_regime_shock_immutable ON regime_shock_observations")
    op.execute("DROP FUNCTION IF EXISTS reject_regime_shock_mutation")
    op.drop_index(
        "ix_regime_shock_observations_config_fingerprint",
        table_name="regime_shock_observations",
    )
    op.drop_index(
        "ix_regime_shock_observations_states",
        table_name="regime_shock_observations",
    )
    op.drop_index(
        "ix_regime_shock_observations_as_of",
        table_name="regime_shock_observations",
    )
    op.drop_table("regime_shock_observations")
