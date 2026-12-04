"""Initial schema for the UniFood Campus local pilot.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-01
"""
from __future__ import annotations

from alembic import op

from unifood.persistence.models import Base
from unifood.persistence.rls import apply_rls

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)
    apply_rls(bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind, checkfirst=True)
