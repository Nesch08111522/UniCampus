from __future__ import annotations

from enum import StrEnum


class OrderStatus(StrEnum):
    RESERVED = "reserved"
    PENDING_PAYMENT = "pending_payment"
    ENABLED = "enabled"
    IN_PREPARATION = "in_preparation"
    READY = "ready"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class PaymentStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    RECONCILIATION = "reconciliation"
    REFUND_PENDING = "refund_pending"
    REFUNDED = "refunded"


def reserve_quantity(*, available: int, requested: int) -> int:
    """Return the remaining stock or reject an invalid/oversold reservation."""
    if requested <= 0:
        raise ValueError("La cantidad solicitada debe ser mayor que cero.")
    if available < 0:
        raise ValueError("La disponibilidad no puede ser negativa.")
    if requested > available:
        raise ValueError("La cantidad solicitada excede la disponibilidad vigente.")
    return available - requested


def can_enqueue_for_preparation(
    *, payment_status: str | PaymentStatus, reservation_active: bool
) -> bool:
    """Only paid, still-reserved orders can enter the kitchen queue."""
    payment_value = str(payment_status)
    return payment_value == PaymentStatus.CONFIRMED.value and reservation_active


def can_validate_pickup(
    *,
    order_status: str | OrderStatus,
    credential_valid: bool,
    already_delivered: bool,
    credential_unexpired: bool = True,
    credential_unused: bool = True,
) -> bool:
    """Public pickup is a one-time action, and only after preparation is complete."""
    return (
        str(order_status) == OrderStatus.READY.value
        and credential_valid
        and not already_delivered
        and credential_unexpired
        and credential_unused
    )

_ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.RESERVED: frozenset(
        {OrderStatus.PENDING_PAYMENT, OrderStatus.CANCELLED, OrderStatus.EXPIRED}
    ),
    OrderStatus.PENDING_PAYMENT: frozenset(
        {OrderStatus.ENABLED, OrderStatus.CANCELLED, OrderStatus.EXPIRED}
    ),
    OrderStatus.ENABLED: frozenset(
        {OrderStatus.IN_PREPARATION, OrderStatus.CANCELLED}
    ),
    OrderStatus.IN_PREPARATION: frozenset({OrderStatus.READY}),
    OrderStatus.READY: frozenset({OrderStatus.DELIVERED}),
    OrderStatus.DELIVERED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
    OrderStatus.EXPIRED: frozenset(),
}


def transition_order(
    *,
    current_status: str | OrderStatus,
    next_status: str | OrderStatus,
    payment_status: str | PaymentStatus,
    reservation_active: bool = False,
    pickup_credential_valid: bool = False,
) -> OrderStatus:
    """Validate one order-state transition without mutating persistence."""
    try:
        current = OrderStatus(current_status)
        target = OrderStatus(next_status)
    except ValueError as exc:
        raise ValueError("Estado de pedido desconocido.") from exc

    if target not in _ALLOWED_TRANSITIONS[current]:
        raise ValueError("transición de pedido no permitida.")

    payment_value = str(payment_status)
    if target is OrderStatus.CANCELLED:
        if payment_value != PaymentStatus.PENDING.value:
            raise ValueError("Se requiere pago pendiente para cancelar el pedido.")
        if not reservation_active:
            raise ValueError("Se requiere una reserva activa para cancelar el pedido.")

    if current is OrderStatus.PENDING_PAYMENT and target is OrderStatus.ENABLED:
        if payment_value != PaymentStatus.CONFIRMED.value:
            raise ValueError("Se requiere pago confirmado para habilitar el pedido.")
        if not reservation_active:
            raise ValueError("Se requiere una reserva vigente para habilitar el pedido.")

    if current is OrderStatus.ENABLED and target is OrderStatus.IN_PREPARATION:
        if payment_value != PaymentStatus.CONFIRMED.value:
            raise ValueError("Se requiere pago confirmado antes de iniciar preparación.")

    if target is OrderStatus.READY and payment_value != PaymentStatus.CONFIRMED.value:
        raise ValueError("Se requiere pago confirmado para marcar el pedido listo.")

    if current is OrderStatus.READY and target is OrderStatus.DELIVERED:
        if payment_value != PaymentStatus.CONFIRMED.value:
            raise ValueError("Se requiere pago confirmado para registrar la entrega.")
        if not pickup_credential_valid:
            raise ValueError("Se requiere una credencial de recojo válida.")

    return target
