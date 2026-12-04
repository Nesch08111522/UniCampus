from __future__ import annotations

import pytest

from unifood.logic_rules.payment_rules import (
    PaymentAttemptStatus,
    amount_matches_order,
    normalize_payment_details,
    normalize_rejection_reason,
)


def test_manual_payment_methods_are_allowlisted_and_reference_is_normalized() -> None:
    assert normalize_payment_details(
        method="cash", external_reference="   "
    ) == ("cash", None)
    assert normalize_payment_details(
        method="card_terminal", external_reference="  POS-12345  "
    ) == ("card_terminal", "POS-12345")

    with pytest.raises(ValueError, match="medio de pago"):
        normalize_payment_details(method="crypto", external_reference=None)
    with pytest.raises(ValueError, match="referencia"):
        normalize_payment_details(method="card_terminal", external_reference="  ")


def test_manual_amount_must_match_server_calculated_order_total_exactly() -> None:
    assert amount_matches_order(amount_cents=2450, total_cents=2450) is True
    assert amount_matches_order(amount_cents=2449, total_cents=2450) is False
    assert amount_matches_order(amount_cents=2451, total_cents=2450) is False


def test_rejection_reason_is_trimmed_and_bounded() -> None:
    assert normalize_rejection_reason("  No se recibió pago.  ") == "No se recibió pago."
    with pytest.raises(ValueError, match="motivo"):
        normalize_rejection_reason("   ")
    with pytest.raises(ValueError, match="motivo"):
        normalize_rejection_reason("x" * 501)


def test_payment_attempt_statuses_cover_confirmation_rejection_and_reconciliation() -> None:
    assert PaymentAttemptStatus.CONFIRMED.value == "confirmed"
    assert PaymentAttemptStatus.REJECTED.value == "rejected"
    assert PaymentAttemptStatus.RECONCILIATION.value == "reconciliation"
