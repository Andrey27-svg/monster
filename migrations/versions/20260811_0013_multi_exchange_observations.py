"""Add bounded content-addressed cross-exchange observation audit.

Revision ID: 20260811_0013
Revises: 20260810_0012
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0013"
down_revision = "20260810_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cross_exchange_observations",
        sa.Column("snapshot_fingerprint", sa.String(64), primary_key=True),
        sa.Column("snapshot_version", sa.String(40), nullable=False),
        sa.Column("config_version", sa.String(40), nullable=False),
        sa.Column("config_fingerprint", sa.String(64), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consensus_state", sa.String(40), nullable=False),
        sa.Column("anomaly_state", sa.String(40), nullable=False),
        sa.Column("source_fingerprints", sa.JSON(), nullable=False),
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
        "ix_cross_exchange_observations_symbol_as_of",
        "cross_exchange_observations",
        ["symbol", "as_of"],
    )
    op.create_index(
        "ix_cross_exchange_observations_config_fingerprint",
        "cross_exchange_observations",
        ["config_fingerprint"],
    )
    op.create_index(
        "ix_cross_exchange_observations_consensus_state",
        "cross_exchange_observations",
        ["consensus_state"],
    )
    op.create_index(
        "ix_cross_exchange_observations_anomaly_state",
        "cross_exchange_observations",
        ["anomaly_state"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_cross_exchange_observations_anomaly_state",
        table_name="cross_exchange_observations",
    )
    op.drop_index(
        "ix_cross_exchange_observations_consensus_state",
        table_name="cross_exchange_observations",
    )
    op.drop_index(
        "ix_cross_exchange_observations_config_fingerprint",
        table_name="cross_exchange_observations",
    )
    op.drop_index(
        "ix_cross_exchange_observations_symbol_as_of",
        table_name="cross_exchange_observations",
    )
    op.drop_table("cross_exchange_observations")
