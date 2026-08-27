"""Create the foundation schema marker.

Revision ID: 20260809_0001
Revises:
Create Date: 2026-08-09
"""

revision = "20260809_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Market persistence is deliberately deferred until the next Phase 1 slice.
    pass


def downgrade() -> None:
    pass

