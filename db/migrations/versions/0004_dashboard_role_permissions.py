"""Allow kitchen to read its scoped KDS queue.

Revision ID: 0004_dashboard_role_permissions
Revises: 0003_multitenant_rbac
Create Date: 2026-12-01
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from unifood.persistence.models import Permission, Role, RolePermission

revision = "0004_dashboard_role_permissions"
down_revision = "0003_multitenant_rbac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    kitchen_id = bind.execute(
        select(Role.id).where(Role.code == "kitchen")
    ).scalar_one_or_none()
    read_permission_id = bind.execute(
        select(Permission.id).where(Permission.code == "orders:read")
    ).scalar_one_or_none()
    if kitchen_id is None or read_permission_id is None:
        raise RuntimeError("La revisión RBAC debe crear kitchen y orders:read antes de esta migración.")
    bind.execute(
        pg_insert(RolePermission.__table__)
        .values(role_id=kitchen_id, permission_id=read_permission_id)
        .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
    )


def downgrade() -> None:
    bind = op.get_bind()
    kitchen_id = bind.execute(
        select(Role.id).where(Role.code == "kitchen")
    ).scalar_one_or_none()
    read_permission_id = bind.execute(
        select(Permission.id).where(Permission.code == "orders:read")
    ).scalar_one_or_none()
    if kitchen_id is not None and read_permission_id is not None:
        bind.execute(
            delete(RolePermission.__table__).where(
                RolePermission.role_id == kitchen_id,
                RolePermission.permission_id == read_permission_id,
            )
        )
