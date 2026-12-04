"""Add manual payment history, reconciliation and refund requests.

Revision ID: 0009_manual_payments
Revises: 0008_order_incidents
Create Date: 2026-12-03
"""
from __future__ import annotations

import re
from uuid import UUID, uuid5

from alembic import op
import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from unifood.persistence.models import Permission, RefundRequest, Role, RolePermission
from unifood.persistence.rls import apply_rls

revision = "0009_manual_payments"
down_revision = "0008_order_incidents"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("a84cb4aa-4bca-4bb3-9c29-10e81bf81b38")
_PAYMENT_STATUSES = ("pending", "confirmed", "rejected", "reconciliation", "refund_pending")


def _create_permissions(bind) -> None:
    permission_table = Permission.__table__
    descriptions = {
        "payments:read": "Consultar historial de pagos del ámbito autorizado",
        "payments:confirm": "Confirmar pagos manuales en caja",
        "payments:reject": "Registrar rechazos de pagos manuales en caja",
        "payments:reconcile": "Resolver conciliaciones de pagos manuales tardíos",
        "refunds:request": "Solicitar devoluciones manuales sin transferir fondos",
    }
    for code, description in descriptions.items():
        bind.execute(
            pg_insert(permission_table)
            .values(
                id=uuid5(_NAMESPACE, f"permission:{code}"),
                code=code,
                description=description,
            )
            .on_conflict_do_nothing(index_elements=["code"])
        )

    permission_ids = {
        code: bind.execute(
            select(permission_table.c.id).where(permission_table.c.code == code)
        ).scalar_one()
        for code in descriptions
    }
    role_permissions = {
        "cashier": (
            "payments:read",
            "payments:confirm",
            "payments:reject",
            "refunds:request",
        ),
        "tenant_admin": ("payments:read", "payments:reconcile", "refunds:request"),
        "establishment_admin": (
            "payments:read",
            "payments:reconcile",
            "refunds:request",
        ),
    }
    assignments: list[dict[str, UUID]] = []
    for role_code, permission_codes in role_permissions.items():
        role_id = bind.execute(
            select(Role.id).where(Role.code == role_code)
        ).scalar_one_or_none()
        if role_id is None:
            raise RuntimeError(f"No existe el rol requerido para pagos: {role_code}.")
        assignments.extend(
            {"role_id": role_id, "permission_id": permission_ids[code]}
            for code in permission_codes
        )
    bind.execute(
        pg_insert(RolePermission.__table__)
        .values(assignments)
        .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
    )


def _ensure_payment_attempt_schema(bind) -> None:
    inspector = sa.inspect(bind)
    columns = {
        column["name"]
        for column in inspector.get_columns("payment_attempts", schema="public")
    }
    if "recorded_by" not in columns:
        op.add_column(
            "payment_attempts",
            sa.Column("recorded_by", sa.Uuid(as_uuid=True), nullable=True),
            schema="public",
        )
    if "rejection_reason" not in columns:
        op.add_column(
            "payment_attempts",
            sa.Column("rejection_reason", sa.String(length=500), nullable=True),
            schema="public",
        )

    inspector = sa.inspect(bind)
    has_recorder_fk = any(
        foreign_key.get("constrained_columns") == ["recorded_by"]
        and foreign_key.get("referred_table") == "users"
        and foreign_key.get("referred_columns") == ["id"]
        for foreign_key in inspector.get_foreign_keys("payment_attempts", schema="public")
    )
    if not has_recorder_fk:
        op.create_foreign_key(
            "fk_payment_attempts_recorded_by_users",
            "payment_attempts",
            "users",
            ["recorded_by"],
            ["id"],
            source_schema="public",
            referent_schema="public",
            ondelete="SET NULL",
        )

    bind.execute(
        sa.text(
            "UPDATE public.payment_attempts SET recorded_by = confirmed_by "
            "WHERE recorded_by IS NULL AND confirmed_by IS NOT NULL"
        )
    )

    inspector = sa.inspect(bind)
    scoped_unique = next(
        (
            constraint
            for constraint in inspector.get_unique_constraints(
                "payment_attempts", schema="public"
            )
            if constraint.get("name") == "uq_payment_attempts_scope_id"
        ),
        None,
    )
    if scoped_unique is None:
        op.create_unique_constraint(
            "uq_payment_attempts_scope_id",
            "payment_attempts",
            ["tenant_id", "order_id", "id"],
            schema="public",
        )
    elif scoped_unique.get("column_names") != ["tenant_id", "order_id", "id"]:
        raise RuntimeError("La constraint uq_payment_attempts_scope_id tiene columnas inesperadas.")

    inspector = sa.inspect(bind)
    for check in inspector.get_check_constraints("payment_attempts", schema="public"):
        if re.search(r"\bstatus\b", check.get("sqltext", ""), re.IGNORECASE):
            if check.get("name"):
                op.drop_constraint(
                    check["name"], "payment_attempts", type_="check", schema="public"
                )
    op.create_check_constraint(
        "ck_payment_attempt_status",
        "payment_attempts",
        "status IN ('pending', 'confirmed', 'rejected', 'reconciliation', 'refund_pending')",
        schema="public",
    )

    index_names = {
        index.get("name")
        for index in sa.inspect(bind).get_indexes("payment_attempts", schema="public")
    }
    if "uq_payment_attempts_one_confirmed_order" not in index_names:
        op.create_index(
            "uq_payment_attempts_one_confirmed_order",
            "payment_attempts",
            ["tenant_id", "order_id"],
            unique=True,
            schema="public",
            postgresql_where=sa.text("status = 'confirmed'"),
        )


def upgrade() -> None:
    bind = op.get_bind()
    invalid_status_count = bind.execute(
        select(func.count())
        .select_from(sa.table("payment_attempts", sa.column("status", sa.String())))
        .where(sa.column("status", sa.String()).not_in(_PAYMENT_STATUSES))
    ).scalar_one()
    if invalid_status_count:
        raise RuntimeError(
            "Hay intentos de pago con estados desconocidos; resuélvalos antes de aplicar 0009."
        )

    duplicate_confirmed = bind.execute(
        sa.text(
            "SELECT count(*) FROM ("
            "SELECT tenant_id, order_id FROM public.payment_attempts "
            "WHERE status = 'confirmed' GROUP BY tenant_id, order_id HAVING count(*) > 1"
            ") AS duplicated"
        )
    ).scalar_one()
    if duplicate_confirmed:
        raise RuntimeError(
            "Hay pedidos con más de un intento confirmado; concílielos antes de aplicar 0009."
        )

    _ensure_payment_attempt_schema(bind)
    RefundRequest.__table__.create(bind=bind, checkfirst=True)
    op.execute("GRANT SELECT, INSERT ON TABLE public.refund_requests TO unifood_app")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON TABLE public.refund_requests TO unifood_migrator"
    )
    _create_permissions(bind)
    apply_rls(bind)


def downgrade() -> None:
    raise RuntimeError(
        "No se eliminan historiales de pago, conciliaciones ni solicitudes de devolución; "
        "use una migración correctiva que preserve los registros."
    )
