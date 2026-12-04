from __future__ import annotations

import pytest

from unifood.logic_rules.order_rules import (
    OrderStatus,
    can_validate_pickup,
    transition_order,
)


def test_pending_payment_becomes_enabled_only_after_confirmed_payment_and_live_reservation() -> None:
    assert transition_order(
        current_status="pending_payment",
        next_status="enabled",
        payment_status="confirmed",
        reservation_active=True,
    ) is OrderStatus.ENABLED

    with pytest.raises(ValueError, match="pago confirmado"):
        transition_order(
            current_status="pending_payment",
            next_status="enabled",
            payment_status="pending",
            reservation_active=True,
        )

    with pytest.raises(ValueError, match="reserva vigente"):
        transition_order(
            current_status="pending_payment",
            next_status="enabled",
            payment_status="confirmed",
            reservation_active=False,
        )


def test_enabled_order_enters_preparation_only_with_confirmed_payment() -> None:
    assert transition_order(
        current_status="enabled",
        next_status="in_preparation",
        payment_status="confirmed",
        reservation_active=False,
    ) is OrderStatus.IN_PREPARATION

    with pytest.raises(ValueError, match="pago confirmado"):
        transition_order(
            current_status="enabled",
            next_status="in_preparation",
            payment_status="rejected",
            reservation_active=False,
        )


def test_ready_order_is_delivered_only_with_valid_pickup_credential() -> None:
    assert transition_order(
        current_status="ready",
        next_status="delivered",
        payment_status="confirmed",
        pickup_credential_valid=True,
    ) is OrderStatus.DELIVERED

    with pytest.raises(ValueError, match="credencial"):
        transition_order(
            current_status="ready",
            next_status="delivered",
            payment_status="confirmed",
            pickup_credential_valid=False,
        )


def test_pickup_credential_must_be_unexpired_and_unused() -> None:
    assert can_validate_pickup(
        order_status="ready",
        credential_valid=True,
        already_delivered=False,
        credential_unexpired=True,
        credential_unused=True,
    )
    assert not can_validate_pickup(
        order_status="ready",
        credential_valid=True,
        already_delivered=False,
        credential_unexpired=False,
        credential_unused=True,
    )
    assert not can_validate_pickup(
        order_status="ready",
        credential_valid=True,
        already_delivered=False,
        credential_unexpired=True,
        credential_unused=False,
    )


def test_unpaid_ready_order_cannot_be_delivered_even_with_valid_credential() -> None:
    with pytest.raises(ValueError, match="pago confirmado"):
        transition_order(
            current_status="ready",
            next_status="delivered",
            payment_status="pending",
            pickup_credential_valid=True,
        )


def test_cancellation_requires_pending_payment_and_active_reservation() -> None:
    with pytest.raises(ValueError, match="pago pendiente"):
        transition_order(
            current_status="pending_payment",
            next_status="cancelled",
            payment_status="confirmed",
            reservation_active=True,
        )

    with pytest.raises(ValueError, match="reserva activa"):
        transition_order(
            current_status="pending_payment",
            next_status="cancelled",
            payment_status="pending",
            reservation_active=False,
        )

    assert transition_order(
        current_status="pending_payment",
        next_status="cancelled",
        payment_status="pending",
        reservation_active=True,
    ) is OrderStatus.CANCELLED


def test_order_cannot_skip_preparation_states() -> None:
    with pytest.raises(ValueError, match="transición"):
        transition_order(
            current_status="pending_payment",
            next_status="ready",
            payment_status="confirmed",
            reservation_active=True,
        )
