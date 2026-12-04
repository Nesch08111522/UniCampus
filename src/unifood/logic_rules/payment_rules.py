from __future__ import annotations

from enum import StrEnum


class PaymentAttemptStatus(StrEnum):
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    RECONCILIATION = "reconciliation"


PAYMENT_METHODS = frozenset({"cash", "card_terminal", "other"})
_MAX_REFERENCE_LENGTH = 160
_MAX_REASON_LENGTH = 500


def normalize_payment_details(
    *, method: str, external_reference: str | None
) -> tuple[str, str | None]:
    """Allow only configured pilot methods and normalize optional references."""
    if method not in PAYMENT_METHODS:
        raise ValueError("El medio de pago no está habilitado para el piloto.")
    reference = external_reference.strip() if external_reference else ""
    if len(reference) > _MAX_REFERENCE_LENGTH:
        raise ValueError("La referencia de pago excede el límite permitido.")
    if method == "card_terminal" and not reference:
        raise ValueError("Se requiere la referencia del terminal verificado.")
    return method, reference or None


def amount_matches_order(*, amount_cents: int, total_cents: int) -> bool:
    """Compare the received amount to the server-calculated total in integer cents."""
    return amount_cents >= 0 and total_cents >= 0 and amount_cents == total_cents


def normalize_rejection_reason(reason: str) -> str:
    normalized = reason.strip()
    if not normalized or len(normalized) > _MAX_REASON_LENGTH:
        raise ValueError("El motivo de rechazo debe tener entre 1 y 500 caracteres.")
    return normalized
