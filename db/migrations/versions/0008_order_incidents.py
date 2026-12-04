"""Persist order incidents and enable their scoped row-level security.

Revision ID: 0008_order_incidents
Revises: 0007_inventory_ledger
Create Date: 2026-12-02
"""
from __future__ import annotations

from uuid import UUID, uuid5

from alembic import op
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from unifood.persistence.models import OrderIncident, Permission, Role, RolePermission
from unifood.persistence.rls import apply_rls

revision = "0008_order_incidents"
down_revision = "0007_inventory_ledger"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("a84cb4aa-4bca-4bb3-9c29-10e81bf81b38")


def upgrade() -> None:
    bind = op.get_bind()
    OrderIncident.__table__.create(bind=bind, checkfirst=True)

    permission_table = Permission.__table__
    bind.execute(
        pg_insert(permission_table)
        .values(
            id=uuid5(_NAMESPACE, "permission:incidents:create"),
            code="incidents:create",
            description="Registrar incidencias de pedido",
        )
        .on_conflict_do_nothing(index_elements=["code"])
    )
    permission_id = bind.execute(
        select(permission_table.c.id).where(permission_table.c.code == "incidents:create")
    ).scalar_one()

    role_table = Role.__table__
    role_ids = bind.execute(
        select(role_table.c.id).where(role_table.c.code.in_(("cashier", "kitchen")))
    ).scalars()
    assignments = [
        {"role_id": role_id, "permission_id": permission_id} for role_id in role_ids
    ]
    if assignments:
        bind.execute(
            pg_insert(RolePermission.__table__)
            .values(assignments)
            .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
        )

    apply_rls(bind)


def downgrade() -> None:
    raise RuntimeError(
        "No se eliminan incidencias ni permisos automáticamente; use una migración correctiva "
        "que preserve los registros históricos."
    )
