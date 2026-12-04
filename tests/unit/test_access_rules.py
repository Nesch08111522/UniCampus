from __future__ import annotations

from unifood.logic_rules.access_rules import Role, can_access_tenant, has_permission


def test_student_can_browse_and_create_orders_but_not_manage_products() -> None:
    assert has_permission(Role.STUDENT, "catalog:read") is True
    assert has_permission(Role.STUDENT, "orders:create") is True
    assert has_permission(Role.STUDENT, "catalog:manage") is False


def test_kitchen_can_advance_preparation_but_cannot_confirm_payments() -> None:
    assert has_permission(Role.KITCHEN, "kds:read") is True
    assert has_permission(Role.KITCHEN, "orders:read") is True
    assert has_permission(Role.KITCHEN, "orders:advance_preparation") is True
    assert has_permission(Role.KITCHEN, "payments:confirm") is False


def test_cashier_can_register_assisted_orders_and_confirm_manual_payments() -> None:
    assert has_permission(Role.CASHIER, "orders:assisted_create") is True
    assert has_permission(Role.CASHIER, "payments:confirm") is True
    assert has_permission(Role.CASHIER, "payments:read") is True
    assert has_permission(Role.CASHIER, "payments:reject") is True
    assert has_permission(Role.CASHIER, "refunds:request") is True
    assert has_permission(Role.CASHIER, "payments:reconcile") is False
    assert has_permission(Role.CASHIER, "tenants:manage") is False


def test_establishment_admin_can_reconcile_but_student_cannot() -> None:
    assert has_permission(Role.ESTABLISHMENT_ADMIN, "payments:read") is True
    assert has_permission(Role.ESTABLISHMENT_ADMIN, "payments:reconcile") is True
    assert has_permission(Role.ESTABLISHMENT_ADMIN, "refunds:request") is True
    assert has_permission(Role.STUDENT, "payments:read") is False
    assert has_permission(Role.STUDENT, "payments:reconcile") is False


def test_tenant_scope_denies_cross_tenant_access_without_membership_or_saas_grant() -> None:
    assert can_access_tenant(Role.TENANT_ADMIN, {"tenant-a"}, "tenant-a") is True
    assert can_access_tenant(Role.TENANT_ADMIN, {"tenant-a"}, "tenant-b") is False
    assert can_access_tenant(Role.SAAS_ADMIN, set(), "tenant-b") is False
    assert (
        can_access_tenant(
            Role.SAAS_ADMIN, set(), "tenant-b", has_saas_admin_grant=True
        )
        is True
    )
