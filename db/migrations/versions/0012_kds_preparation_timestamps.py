"""Persist KDS preparation lifecycle timestamps.

Revision ID: 0012_kds_preparation_timestamps
Revises: 0011_fail_closed_rls_claims
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_kds_preparation_timestamps"
down_revision = "0011_fail_closed_rls_claims"
branch_labels = None
depends_on = None


def _add_column_if_missing(bind, column: sa.Column) -> None:
    existing_columns = {
        item["name"] for item in sa.inspect(bind).get_columns("orders", schema="public")
    }
    if column.name not in existing_columns:
        op.add_column("orders", column, schema="public")


def upgrade() -> None:
    bind = op.get_bind()
    _add_column_if_missing(
        bind,
        sa.Column("preparation_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    _add_column_if_missing(
        bind,
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    raise RuntimeError(
        "No se permite eliminar los hitos de preparación que forman parte del historial KDS."
    )
