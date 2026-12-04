from __future__ import annotations

from unifood.persistence.models import Base


def test_schema_contains_current_multitenant_identity_entities() -> None:
    expected_tables = {
        "users",
        "tenants",
        "campuses",
        "establishments",
        "user_memberships",
        "roles",
        "permissions",
        "role_permissions",
        "membership_roles",
        "establishment_memberships",
        "saas_admin_grants",
    }
    assert expected_tables <= set(Base.metadata.tables)


def test_memberships_and_establishments_have_tenant_scoped_keys() -> None:
    membership = Base.metadata.tables["user_memberships"]
    establishment = Base.metadata.tables["establishments"]

    assert {
        "tenant_id",
        "user_id",
        "establishment_id",
        "role",
        "is_active",
    } <= set(membership.c.keys())
    assert {"tenant_id", "id", "site_id", "is_active"} <= set(establishment.c.keys())

    membership_foreign_keys = {
        (
            tuple(column.name for column in constraint.columns),
            tuple(element.column.name for element in constraint.elements),
            constraint.referred_table.name,
        )
        for constraint in membership.foreign_key_constraints
    }
    assert (
        ("tenant_id", "establishment_id"),
        ("tenant_id", "id"),
        "establishments",
    ) in membership_foreign_keys
