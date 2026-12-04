from __future__ import annotations

from enum import StrEnum
from collections.abc import Collection


class Role(StrEnum):
    SAAS_ADMIN = "saas_admin"
    TENANT_ADMIN = "tenant_admin"
    ESTABLISHMENT_ADMIN = "establishment_admin"
    CASHIER = "cashier"
    KITCHEN = "kitchen"
    DELIVERY = "delivery"
    STUDENT = "student"


_ROLE_PERMISSIONS: dict[Role, frozenset[str]] = {
    Role.SAAS_ADMIN: frozenset(
        {"tenants:manage", "campuses:manage", "support:manage", "metrics:read"}
    ),
    Role.TENANT_ADMIN: frozenset(
        {
            "tenant:read",
            "establishments:manage",
            "catalog:read",
            "catalog:manage",
            "batches:manage",
            "staff:manage",
            "orders:read",
            "reports:read",
            "incidents:manage",
            "payments:read",
            "payments:reconcile",
            "refunds:request",
        }
    ),
    Role.ESTABLISHMENT_ADMIN: frozenset(
        {
            "establishment:manage",
            "catalog:read",
            "catalog:manage",
            "batches:manage",
            "staff:manage",
            "orders:read",
            "reports:read",
            "incidents:manage",
            "payments:read",
            "payments:reconcile",
            "refunds:request",
        }
    ),
    Role.CASHIER: frozenset(
        {
            "catalog:read",
            "orders:read",
            "orders:assisted_create",
            "payments:read",
            "payments:confirm",
            "payments:reject",
            "refunds:request",
            "incidents:create",
        }
    ),
    Role.KITCHEN: frozenset(
        {"catalog:read", "kds:read", "orders:read", "orders:advance_preparation", "incidents:create"}
    ),
    Role.DELIVERY: frozenset({"orders:read", "pickup:validate"}),
    Role.STUDENT: frozenset(
        {"catalog:read", "orders:create", "orders:read_own", "orders:cancel_own"}
    ),
}


def has_permission(role: Role | str, permission: str) -> bool:
    """Return whether a recognized role grants a specific action."""
    try:
        normalized_role = Role(role)
    except ValueError:
        return False
    return permission in _ROLE_PERMISSIONS[normalized_role]


def permissions_for_role(role: Role | str) -> frozenset[str]:
    """Return the declared permission set for a recognized system role."""
    try:
        normalized_role = Role(role)
    except ValueError:
        return frozenset()
    return _ROLE_PERMISSIONS[normalized_role]


def can_access_tenant(
    role: Role | str,
    authorized_tenant_ids: Collection[str],
    target_tenant_id: str,
    *,
    has_saas_admin_grant: bool = False,
) -> bool:
    """Allow membership access; SaaS cross-tenant access needs an explicit grant."""
    try:
        normalized_role = Role(role)
    except ValueError:
        return False
    if normalized_role is Role.SAAS_ADMIN:
        return has_saas_admin_grant
    return target_tenant_id in authorized_tenant_ids


_ROLE_DASHBOARDS: dict[Role, str] = {
    Role.SAAS_ADMIN: "/platform/dashboard",
    Role.TENANT_ADMIN: "/business/dashboard",
    Role.ESTABLISHMENT_ADMIN: "/business/dashboard",
    Role.CASHIER: "/cashier/dashboard",
    Role.KITCHEN: "/kitchen/dashboard",
    Role.DELIVERY: "/delivery/dashboard",
    Role.STUDENT: "/student/dashboard",
}


def dashboard_path(role: Role | str | None) -> str:
    """Return the server-defined landing page for a recognized role."""
    if role is None:
        return "/context/select"
    try:
        normalized_role = Role(role)
    except ValueError:
        return "/forbidden"
    return _ROLE_DASHBOARDS[normalized_role]
