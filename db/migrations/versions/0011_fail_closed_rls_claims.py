"""Reject malformed or incomplete signed RLS context claims.

Revision ID: 0011_fail_closed_rls_claims
Revises: 0010_signed_rls_context
Create Date: 2026-12-03
"""
from __future__ import annotations

from alembic import op

from unifood.persistence.rls import apply_rls

revision = "0011_fail_closed_rls_claims"
down_revision = "0010_signed_rls_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    apply_rls(op.get_bind())


def downgrade() -> None:
    raise RuntimeError(
        "No se permite volver a un verificador de claims firmado menos estricto."
    )
