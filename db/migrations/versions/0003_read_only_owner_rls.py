"""Restrict owner-based order and membership access to SELECT only.

Revision ID: 0003_read_only_owner_rls
Revises: 0002_active_membership_context
"""
from __future__ import annotations

from alembic import op

from unifood.persistence.rls import apply_rls

revision = "0003_read_only_owner_rls"
down_revision = "0002_active_membership_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    apply_rls(op.get_bind())


def downgrade() -> None:
    raise RuntimeError(
        "No se revierte una política de seguridad a permisos de propietario más amplios."
    )
