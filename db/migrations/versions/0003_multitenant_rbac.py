"""Normalize tenant memberships and add persisted RBAC grants.

Revision ID: 0003_multitenant_rbac
Revises: 0002_auth_security
Create Date: 2026-12-01
"""
from __future__ import annotations

from uuid import UUID, uuid5

from alembic import op
from sqlalchemy import inspect, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from unifood.logic_rules.access_rules import Role as AccessRole, permissions_for_role
from unifood.persistence.models import (
    AuthAuditEvent,
    Base,
    CampusSite,
    EstablishmentMembership,
    Membership,
    MembershipRole,
    Permission,
    Role,
    RolePermission,
    SaasAdminGrant,
    SessionRecord,
    User,
)
from unifood.persistence.rls import apply_rls

revision = "0003_multitenant_rbac"
down_revision = "0002_auth_security"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("a84cb4aa-4bca-4bb3-9c29-10e81bf81b38")
_ROLE_NAMES = {
    AccessRole.SAAS_ADMIN: "Administrador SaaS",
    AccessRole.TENANT_ADMIN: "Administrador del concesionario",
    AccessRole.ESTABLISHMENT_ADMIN: "Administrador del establecimiento",
    AccessRole.CASHIER: "Caja",
    AccessRole.KITCHEN: "Cocina",
    AccessRole.DELIVERY: "Entrega",
    AccessRole.STUDENT: "Estudiante",
}


def _rename_legacy_table(bind, old_name: str, new_name: str) -> None:
    inspector = inspect(bind)
    tables = set(inspector.get_table_names(schema="public"))
    if old_name in tables and new_name in tables:
        raise RuntimeError(
            f"Ambiguous schema: both {old_name} and {new_name} exist; reconcile data before upgrade."
        )
    if old_name in tables and new_name not in tables:
        op.rename_table(old_name, new_name, schema="public")


def _ensure_membership_unique_key(bind) -> None:
    inspector = inspect(bind)
    constraints = inspector.get_unique_constraints("user_memberships", schema="public")
    required_columns = {"tenant_id", "id", "user_id"}
    if not any(set(item.get("column_names") or ()) == required_columns for item in constraints):
        op.create_unique_constraint(
            "uq_user_memberships_tenant_user_id",
            "user_memberships",
            ["tenant_id", "id", "user_id"],
            schema="public",
        )


def _seed_role_definitions(bind) -> tuple[dict[str, UUID], dict[str, UUID]]:
    role_table = Role.__table__
    permission_table = Permission.__table__
    role_ids = {
        role.value: uuid5(_NAMESPACE, f"role:{role.value}")
        for role in AccessRole
    }
    permission_codes = sorted(
        {permission for role in AccessRole for permission in permissions_for_role(role)}
    )
    permission_ids = {
        code: uuid5(_NAMESPACE, f"permission:{code}") for code in permission_codes
    }

    bind.execute(
        pg_insert(role_table)
        .values(
            [
                {
                    "id": role_ids[role.value],
                    "code": role.value,
                    "name": _ROLE_NAMES[role],
                    "scope": "platform" if role is AccessRole.SAAS_ADMIN else "tenant",
                    "is_system": True,
                }
                for role in AccessRole
            ]
        )
        .on_conflict_do_nothing(index_elements=["code"])
    )
    bind.execute(
        pg_insert(permission_table)
        .values(
            [
                {"id": permission_ids[code], "code": code, "description": code}
                for code in permission_codes
            ]
        )
        .on_conflict_do_nothing(index_elements=["code"])
    )

    actual_role_ids = dict(bind.execute(select(role_table.c.code, role_table.c.id)).all())
    actual_permission_ids = dict(
        bind.execute(select(permission_table.c.code, permission_table.c.id)).all()
    )
    assignments = []
    for role in AccessRole:
        for permission in permissions_for_role(role):
            assignments.append(
                {
                    "role_id": actual_role_ids[role.value],
                    "permission_id": actual_permission_ids[permission],
                }
            )
    if assignments:
        bind.execute(
            pg_insert(RolePermission.__table__)
            .values(assignments)
            .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
        )
    return actual_role_ids, actual_permission_ids


def _backfill_legacy_assignments(bind, role_ids: dict[str, UUID]) -> None:
    membership_table = Membership.__table__
    role_table = MembershipRole.__table__
    establishment_table = EstablishmentMembership.__table__
    rows = bind.execute(
        select(
            membership_table.c.id,
            membership_table.c.tenant_id,
            membership_table.c.user_id,
            membership_table.c.establishment_id,
            membership_table.c.role,
            membership_table.c.is_active,
        )
    ).mappings()
    role_rows = []
    establishment_rows = []
    for row in rows:
        role_id = role_ids.get(row["role"])
        if role_id is None:
            continue
        role_rows.append(
            {
                "id": uuid5(_NAMESPACE, f"membership-role:{row['id']}:{row['role']}"),
                "tenant_id": row["tenant_id"],
                "membership_id": row["id"],
                "user_id": row["user_id"],
                "role_id": role_id,
            }
        )
        if row["establishment_id"] is not None:
            establishment_rows.append(
                {
                    "id": uuid5(
                        _NAMESPACE,
                        f"establishment-membership:{row['id']}:{row['establishment_id']}",
                    ),
                    "tenant_id": row["tenant_id"],
                    "user_id": row["user_id"],
                    "membership_id": row["id"],
                    "establishment_id": row["establishment_id"],
                    "is_active": row["is_active"],
                }
            )
    if role_rows:
        bind.execute(
            pg_insert(role_table)
            .values(role_rows)
            .on_conflict_do_nothing(index_elements=["membership_id", "role_id"])
        )
    if establishment_rows:
        bind.execute(
            pg_insert(establishment_table)
            .values(establishment_rows)
            .on_conflict_do_nothing(index_elements=["membership_id", "establishment_id"])
        )


def _backfill_saas_grants(bind) -> None:
    user_table = User.__table__
    grant_table = SaasAdminGrant.__table__
    audit_table = AuthAuditEvent.__table__
    legacy_admins = bind.execute(
        select(user_table.c.id).where(user_table.c.is_saas_admin.is_(True))
    ).scalars()
    for user_id in legacy_admins:
        bind.execute(
            pg_insert(grant_table)
            .values(
                user_id=user_id,
                granted_by_user_id=None,
                reason="Grant heredado de users.is_saas_admin; revisión requerida por operador.",
            )
            .on_conflict_do_nothing(index_elements=["user_id"])
        )
        bind.execute(
            pg_insert(audit_table).values(
                actor_user_id=user_id,
                action="authorization.saas_admin_grant_backfilled",
                subject_hash=None,
                details={"source": "users.is_saas_admin", "review_required": True},
            )
        )
    bind.execute(user_table.update().values(is_saas_admin=False))


def upgrade() -> None:
    bind = op.get_bind()
    _rename_legacy_table(bind, "campus_sites", "campuses")
    _rename_legacy_table(bind, "memberships", "user_memberships")
    _ensure_membership_unique_key(bind)
    bind.execute(
        text(
            "ALTER TABLE public.sessions ADD COLUMN IF NOT EXISTS "
            "active_establishment_id uuid NULL REFERENCES public.establishments(id) ON DELETE SET NULL"
        )
    )
    # La tabla de devoluciones pertenece a 0009 y requiere la clave compuesta
    # que esa revisión agrega a payment_attempts para instalaciones legado.
    Base.metadata.create_all(
        bind=bind,
        checkfirst=True,
        tables=[
            table for table in Base.metadata.sorted_tables if table.name != "refund_requests"
        ],
    )
    apply_rls(bind)
    role_ids, _ = _seed_role_definitions(bind)
    _backfill_legacy_assignments(bind, role_ids)
    _backfill_saas_grants(bind)


def downgrade() -> None:
    raise RuntimeError(
        "No se revierte la normalización RBAC: el downgrade eliminaría asignaciones y ámbitos. "
        "Use una migración correctiva explícita que preserve los datos."
    )
