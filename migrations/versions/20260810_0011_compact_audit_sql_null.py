"""Store absent compact legacy JSON as SQL NULL.

Revision ID: 20260810_0011
Revises: 20260810_0010
Create Date: 2026-08-10
"""

from alembic import op


revision = "20260810_0011"
down_revision = "20260810_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER trg_decision_audits_immutable ON decision_audits")
    op.execute(
        """
        UPDATE decision_audits
        SET decision_payload = NULL
        WHERE audit_schema_version = 'compact-v1'
          AND json_typeof(decision_payload) = 'null'
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_decision_audits_immutable
        BEFORE UPDATE OR DELETE ON decision_audits
        FOR EACH ROW EXECUTE FUNCTION monster_reject_compact_audit_mutation()
        """
    )


def downgrade() -> None:
    # SQL NULL and JSON null both deserialize to Python None. Reintroducing a JSON
    # scalar would add bytes without restoring any semantic information.
    pass
