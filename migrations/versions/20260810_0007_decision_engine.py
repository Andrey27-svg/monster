"""Add deterministic decision and thesis audit.

Revision ID: 20260810_0007
Revises: 20260810_0006
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260810_0007"
down_revision = "20260810_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decision_audits",
        sa.Column("decision_id", sa.String(36), primary_key=True),
        sa.Column(
            "account_id",
            sa.String(36),
            sa.ForeignKey("paper_accounts.account_id"),
            nullable=False,
            primary_key=True,
        ),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("confidence", sa.Numeric(38, 18), nullable=False),
        sa.Column("thesis_id", sa.String(100), nullable=True),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("decision_version", sa.String(50), nullable=False),
        sa.Column("input_fingerprint", sa.String(64), nullable=False),
        sa.Column("decision_payload", sa.JSON(), nullable=False),
        sa.Column("risk_decision_id", sa.String(36), nullable=True),
        sa.Column("risk_status", sa.String(20), nullable=True),
        sa.Column("approved_notional_rub", sa.Numeric(38, 18), nullable=True),
        sa.Column("paper_transaction_id", sa.String(100), nullable=True),
        sa.Column("position_id", sa.String(36), nullable=True),
        sa.Column("execution_status", sa.String(30), nullable=False),
        sa.Column("execution_error", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_decision_audits_account_id", "decision_audits", ["account_id"])
    op.create_index("ix_decision_audits_decision_id", "decision_audits", ["decision_id"])
    op.create_index("ix_decision_audits_symbol", "decision_audits", ["symbol"])
    op.create_index("ix_decision_audits_as_of", "decision_audits", ["as_of"])
    op.create_index("ix_decision_audits_action", "decision_audits", ["action"])
    op.create_index("ix_decision_audits_thesis_id", "decision_audits", ["thesis_id"])
    op.create_index(
        "ix_decision_audits_input_fingerprint",
        "decision_audits",
        ["input_fingerprint"],
    )
    op.create_index("ix_decision_audits_position_id", "decision_audits", ["position_id"])
    op.create_table(
        "decision_theses",
        sa.Column("thesis_id", sa.String(100), primary_key=True),
        sa.Column(
            "account_id",
            sa.String(36),
            sa.ForeignKey("paper_accounts.account_id"),
            nullable=False,
            primary_key=True,
        ),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decision_version", sa.String(50), nullable=False),
        sa.Column(
            "originating_decision_id",
            sa.String(36),
            nullable=False,
        ),
        sa.Column("thesis_payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint(
            "account_id",
            "originating_decision_id",
            name="uq_decision_thesis_origin",
        ),
    )
    op.create_index("ix_decision_theses_account_id", "decision_theses", ["account_id"])
    op.create_index("ix_decision_theses_symbol", "decision_theses", ["symbol"])
    op.create_index("ix_decision_theses_thesis_id", "decision_theses", ["thesis_id"])


def downgrade() -> None:
    op.drop_index("ix_decision_theses_thesis_id", table_name="decision_theses")
    op.drop_index("ix_decision_theses_symbol", table_name="decision_theses")
    op.drop_index("ix_decision_theses_account_id", table_name="decision_theses")
    op.drop_table("decision_theses")
    for name in (
        "ix_decision_audits_position_id",
        "ix_decision_audits_input_fingerprint",
        "ix_decision_audits_thesis_id",
        "ix_decision_audits_action",
        "ix_decision_audits_as_of",
        "ix_decision_audits_symbol",
        "ix_decision_audits_account_id",
        "ix_decision_audits_decision_id",
    ):
        op.drop_index(name, table_name="decision_audits")
    op.drop_table("decision_audits")
