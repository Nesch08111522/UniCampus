"""Add scoped catalog administration, categories, hours, media and batch limits.

Revision ID: 0005_catalog_administration
Revises: 0004_dashboard_role_permissions
Create Date: 2026-12-02
"""
from __future__ import annotations

from uuid import uuid4

from alembic import op
import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from unifood.persistence.models import Permission, Role, RolePermission
from unifood.persistence.rls import apply_rls

revision = "0005_catalog_administration"
down_revision = "0004_dashboard_role_permissions"
branch_labels = None
depends_on = None


def _add_column_if_missing(bind, table: str, column: sa.Column) -> None:
    columns = {
        item["name"] for item in sa.inspect(bind).get_columns(table, schema="public")
    }
    if column.name not in columns:
        op.add_column(table, column, schema="public")


def _create_foreign_key_if_missing(
    bind,
    name: str,
    source_table: str,
    referent_table: str,
    local_columns: list[str],
    remote_columns: list[str],
) -> None:
    foreign_keys = sa.inspect(bind).get_foreign_keys(source_table, schema="public")
    if any(
        item.get("name") == name
        or (
            item.get("constrained_columns") == local_columns
            and item.get("referred_table") == referent_table
            and item.get("referred_columns") == remote_columns
        )
        for item in foreign_keys
    ):
        return
    op.create_foreign_key(
        name,
        source_table,
        referent_table,
        local_columns,
        remote_columns,
        source_schema="public",
        referent_schema="public",
        ondelete="RESTRICT",
    )


def _create_check_if_missing(bind, name: str, table: str, condition: str) -> None:
    checks = sa.inspect(bind).get_check_constraints(table, schema="public")
    if not any(item.get("name") == name for item in checks):
        op.create_check_constraint(name, table, condition, schema="public")


def _ensure_products_index(bind) -> None:
    name = "ix_products_establishment_active"
    columns = ["tenant_id", "establishment_id", "is_active", "is_available"]
    indexes = sa.inspect(bind).get_indexes("products", schema="public")
    existing = next((item for item in indexes if item.get("name") == name), None)
    if existing and existing.get("column_names") == columns:
        return
    if existing:
        op.drop_index(name, table_name="products", schema="public")
    op.create_index(name, "products", columns, schema="public")


def upgrade() -> None:
    bind = op.get_bind()

    _add_column_if_missing(
        bind,
        "establishments",
        sa.Column("description", sa.String(length=1200), nullable=False, server_default=""),
    )
    _add_column_if_missing(
        bind, "establishments", sa.Column("contact_email", sa.String(length=254), nullable=True)
    )
    _add_column_if_missing(
        bind, "establishments", sa.Column("phone", sa.String(length=32), nullable=True)
    )
    _add_column_if_missing(
        bind,
        "establishments",
        sa.Column("address", sa.String(length=300), nullable=False, server_default=""),
    )
    _add_column_if_missing(
        bind,
        "establishments",
        sa.Column(
            "opening_hours",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'::json"),
        ),
    )
    op.alter_column("establishments", "description", server_default=None, schema="public")
    op.alter_column("establishments", "address", server_default=None, schema="public")
    op.alter_column("establishments", "opening_hours", server_default=None, schema="public")

    if not sa.inspect(bind).has_table("product_categories", schema="public"):
        op.create_table(
            "product_categories",
            sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
            sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
            sa.Column("establishment_id", sa.Uuid(as_uuid=True), nullable=False),
            sa.Column("name", sa.String(length=80), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.PrimaryKeyConstraint("id", name="pk_product_categories"),
            sa.UniqueConstraint(
                "tenant_id", "establishment_id", "id", name="uq_product_categories_scope_id"
            ),
            sa.UniqueConstraint(
                "tenant_id", "establishment_id", "name", name="uq_product_categories_scope_name"
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "establishment_id"],
                ["public.establishments.tenant_id", "public.establishments.id"],
                name="fk_product_categories_establishment_scope",
                ondelete="CASCADE",
            ),
            schema="public",
        )
        op.create_index(
            "ix_product_categories_establishment_active",
            "product_categories",
            ["tenant_id", "establishment_id", "is_active"],
            schema="public",
        )

    _add_column_if_missing(
        bind, "products", sa.Column("category_id", sa.Uuid(as_uuid=True), nullable=True)
    )
    _add_column_if_missing(
        bind, "products", sa.Column("photo_url", sa.String(length=1000), nullable=True)
    )
    _add_column_if_missing(
        bind,
        "products",
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    _add_column_if_missing(
        bind,
        "products",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.alter_column("products", "is_available", server_default=None, schema="public")
    _create_foreign_key_if_missing(
        bind,
        "fk_products_category_scope",
        "products",
        "product_categories",
        ["tenant_id", "establishment_id", "category_id"],
        ["tenant_id", "establishment_id", "id"],
    )
    _ensure_products_index(bind)

    _add_column_if_missing(bind, "batches", sa.Column("max_orders", sa.Integer(), nullable=True))
    _create_check_if_missing(
        bind, "ck_batches_max_orders_positive", "batches", "max_orders IS NULL OR max_orders > 0"
    )
    _create_check_if_missing(
        bind, "ck_batches_end_after_start", "batches", "ends_at > starts_at"
    )

    permission_id = uuid4()
    bind.execute(
        pg_insert(Permission.__table__)
        .values(id=permission_id, code="campuses:manage", description="Administrar campus compartidos")
        .on_conflict_do_nothing(index_elements=["code"])
    )
    actual_permission_id = bind.execute(
        select(Permission.id).where(Permission.code == "campuses:manage")
    ).scalar_one()
    saas_role_id = bind.execute(
        select(Role.id).where(Role.code == "saas_admin")
    ).scalar_one_or_none()
    if saas_role_id is None:
        raise RuntimeError("La revisión RBAC debe sembrar el rol saas_admin antes de Fase 5.")
    bind.execute(
        pg_insert(RolePermission.__table__)
        .values(role_id=saas_role_id, permission_id=actual_permission_id)
        .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
    )

    apply_rls(bind)


def downgrade() -> None:
    raise RuntimeError(
        "No se revierte Fase 5 automáticamente: las categorías y asignaciones de catálogo "
        "requieren una migración correctiva que preserve los datos operativos."
    )
