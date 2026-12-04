from __future__ import annotations

import pytest

from unifood.logic_rules.order_rules import (
    can_enqueue_for_preparation,
    can_validate_pickup,
    reserve_quantity,
)


def test_reserve_quantity_decrements_only_the_requested_available_amount() -> None:
    assert reserve_quantity(available=10, requested=7) == 3


def test_reserve_quantity_rejects_overselling() -> None:
    with pytest.raises(ValueError, match="disponibilidad"):
        reserve_quantity(available=2, requested=3)


def test_reserve_quantity_rejects_zero_or_negative_quantities() -> None:
    with pytest.raises(ValueError, match="mayor que cero"):
        reserve_quantity(available=8, requested=0)

    with pytest.raises(ValueError, match="mayor que cero"):
        reserve_quantity(available=8, requested=-1)


def test_order_enters_preparation_only_after_payment_and_live_reservation() -> None:
    assert can_enqueue_for_preparation(
        payment_status="confirmed", reservation_active=True
    ) is True
    assert can_enqueue_for_preparation(
        payment_status="pending", reservation_active=True
    ) is False
    assert can_enqueue_for_preparation(
        payment_status="confirmed", reservation_active=False
    ) is False


def test_pickup_requires_ready_order_and_single_valid_credential() -> None:
    assert can_validate_pickup(
        order_status="ready", credential_valid=True, already_delivered=False
    ) is True
    assert can_validate_pickup(
        order_status="in_preparation", credential_valid=True, already_delivered=False
    ) is False
    assert can_validate_pickup(
        order_status="ready", credential_valid=False, already_delivered=False
    ) is False
    assert can_validate_pickup(
        order_status="ready", credential_valid=True, already_delivered=True
    ) is False
