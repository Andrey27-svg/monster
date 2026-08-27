"""Remove DecisionAudit index duplicated by the composite primary key.

Revision ID: 20260810_0012
Revises: 20260810_0011
Create Date: 2026-08-10
"""

from alembic import op


revision = "20260810_0012"
down_revision = "20260810_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_decision_audits_decision_id", table_name="decision_audits")


def downgrade() -> None:
    op.create_index(
        "ix_decision_audits_decision_id",
        "decision_audits",
        ["decision_id"],
    )
