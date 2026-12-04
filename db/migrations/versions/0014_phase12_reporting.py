"""Add reporting indexes and narrowly scoped SaaS reporting RLS access.

Revision ID: 0014_phase12_reporting
Revises: 0013_pickup_credential_lifecycle
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from unifood.persistence.rls import apply_rls

revision = "0014_phase12_reporting"
down_revision = "0013_pickup_credential_lifecycle"
branch_labels = None
depends_on = None


_REPORT_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "ix_orders_report_scope",
        "orders",
        ("tenant_id", "establishment_id", "created_at", "status", "payment_status"),
    ),
    ("ix_order_lines_report_order", "order_lines", ("tenant_id", "order_id")),
    (
        "ix_order_lines_report_product",
        "order_lines",
        ("tenant_id", "product_id", "order_id"),
    ),
    ("ix_batches_report_close", "batches", ("tenant_id", "ends_at", "establishment_id")),
    (
        "ix_order_incidents_status_created",
        "order_incidents",
        ("tenant_id", "status", "created_at"),
    ),
    ("ix_audit_events_global_time", "audit_events", ("created_at", "action")),
)


def _existing_indexes(bind, table: str) -> set[str]:
    return {
        item["name"]
        for item in sa.inspect(bind).get_indexes(table, schema="public")
    }


def upgrade() -> None:
    bind = op.get_bind()
    for name, table, columns in _REPORT_INDEXES:
        if name not in _existing_indexes(bind, table):
            op.create_index(name, table, list(columns), schema="public")
    apply_rls(bind, include_saas_reporting=True)


def downgrade() -> None:
    bind = op.get_bind()
    # Restore the pre-report policies before dropping the permission function they use.
    apply_rls(bind, include_saas_reporting=False)
    for name, table, _columns in reversed(_REPORT_INDEXES):
        if name in _existing_indexes(bind, table):
            op.drop_index(name, table_name=table, schema="public")
