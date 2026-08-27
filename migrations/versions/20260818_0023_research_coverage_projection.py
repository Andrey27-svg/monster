"""Add compact query projection to research symbol snapshots only.

Revision ID: 20260818_0023
Revises: 20260818_0022
"""
from alembic import op
import sqlalchemy as sa

revision = "20260818_0023"
down_revision = "20260818_0022"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("research_symbol_snapshots", sa.Column(
        "coverage_flags", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")))
    op.add_column("research_symbol_snapshots", sa.Column(
        "quality_flags", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")))
    op.add_column("research_symbol_snapshots", sa.Column(
        "provenance_breakdown", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")))
    for name in ("coverage_flags", "quality_flags", "provenance_breakdown"):
        op.alter_column("research_symbol_snapshots", name, server_default=None)

def downgrade():
    for name in ("provenance_breakdown", "quality_flags", "coverage_flags"):
        op.drop_column("research_symbol_snapshots", name)
