from __future__ import annotations

import pytest

from unifood.logic_rules.catalog_rules import (
    can_manage_establishment,
    is_sellable,
    validate_opening_hours,
    validate_photo_url,
    validate_quantity,
)


def test_tenant_admin_can_manage_only_establishments_in_its_tenant() -> None:
    assert can_manage_establishment(
        role="tenant_admin",
        principal_tenant_id="tenant-a",
        target_tenant_id="tenant-a",
        target_establishment_id="cafe-a",
        authorized_establishment_ids=(),
    )
    assert not can_manage_establishment(
        role="tenant_admin",
        principal_tenant_id="tenant-a",
        target_tenant_id="tenant-b",
        target_establishment_id="cafe-b",
        authorized_establishment_ids=(),
    )


def test_establishment_admin_cannot_manage_sibling_or_foreign_establishment() -> None:
    assert can_manage_establishment(
        role="establishment_admin",
        principal_tenant_id="tenant-a",
        target_tenant_id="tenant-a",
        target_establishment_id="cafe-a1",
        authorized_establishment_ids=("cafe-a1",),
    )
    assert not can_manage_establishment(
        role="establishment_admin",
        principal_tenant_id="tenant-a",
        target_tenant_id="tenant-a",
        target_establishment_id="cafe-a2",
        authorized_establishment_ids=("cafe-a1",),
    )
    assert not can_manage_establishment(
        role="establishment_admin",
        principal_tenant_id="tenant-a",
        target_tenant_id="tenant-b",
        target_establishment_id="cafe-b1",
        authorized_establishment_ids=("cafe-b1",),
    )


def test_operational_roles_cannot_manage_catalog() -> None:
    assert not can_manage_establishment(
        role="cashier",
        principal_tenant_id="tenant-a",
        target_tenant_id="tenant-a",
        target_establishment_id="cafe-a1",
        authorized_establishment_ids=("cafe-a1",),
    )


def test_negative_inventory_is_rejected_and_zero_is_allowed_for_an_empty_slot() -> None:
    assert validate_quantity(0) == 0
    with pytest.raises(ValueError, match="no puede ser negativa"):
        validate_quantity(-1)


def test_disabled_product_or_batch_is_never_sellable() -> None:
    assert is_sellable(product_active=True, product_available=True, batch_active=True, quantity=2)
    assert not is_sellable(product_active=False, product_available=True, batch_active=True, quantity=2)
    assert not is_sellable(product_active=True, product_available=False, batch_active=True, quantity=2)
    assert not is_sellable(product_active=True, product_available=True, batch_active=False, quantity=2)
    assert not is_sellable(product_active=True, product_available=True, batch_active=True, quantity=0)


def test_opening_hours_reject_invalid_or_overlapping_periods() -> None:
    valid = {"0": [{"opens": "08:00", "closes": "12:00"}, {"opens": "13:00", "closes": "17:00"}]}
    assert validate_opening_hours(valid) == valid
    with pytest.raises(ValueError, match="horario"):
        validate_opening_hours({"7": [{"opens": "08:00", "closes": "12:00"}]})
    with pytest.raises(ValueError, match="solap"):
        validate_opening_hours({"1": [{"opens": "08:00", "closes": "12:00"}, {"opens": "11:30", "closes": "14:00"}]})


def test_photo_url_accepts_https_and_rejects_insecure_or_non_web_schemes() -> None:
    assert validate_photo_url("https://images.example.test/menu/sopa.webp") == "https://images.example.test/menu/sopa.webp"
    assert validate_photo_url(None) is None
    with pytest.raises(ValueError, match="HTTPS"):
        validate_photo_url("http://images.example.test/sopa.webp")
    with pytest.raises(ValueError, match="HTTPS"):
        validate_photo_url("javascript:alert(1)")
