from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role
from unifood.logic_rules.order_rules import OrderStatus, PaymentStatus, transition_order
from unifood.logic_rules.payment_rules import (
    PaymentAttemptStatus,
    amount_matches_order,
    normalize_payment_details,
    normalize_rejection_reason,
)
from unifood.persistence.models import Order, OutboxEvent, PaymentAttempt, RefundRequest, Reservation
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.dashboard_service import (
    DashboardAuthorizationError,
    DashboardConflict,
    DashboardNotFound,
    _as_utc,
    _authorized_context,
    _record_operation,
    _scoped_order,
    _assert_operation,
)
from unifood.processor.order_service import expire_due_reservations


_PAYMENT_ADMINS = {Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value}
_PAYMENT_READERS = _PAYMENT_ADMINS | {Role.CASHIER.value}


def _assert_payment_roles(
    principal: AuthenticatedPrincipal,
    *,
    permission: str,
    allowed_roles: set[str],
) -> None:
    if principal.role not in allowed_roles or not principal.has_permission(permission):
        raise DashboardAuthorizationError("No tienes permiso para realizar esta acción de pagos.")


def _normalized_method_details(method: str, external_reference: str | None) -> tuple[str, str | None]:
    try:
        return normalize_payment_details(
            method=method,
            external_reference=external_reference,
        )
    except ValueError as exc:
        raise DashboardConflict(str(exc)) from exc


def _payment_attempt_response(attempt: PaymentAttempt) -> dict[str, Any]:
    return {
        "id": str(attempt.id),
        "amount_cents": attempt.amount_cents,
        "method": attempt.method,
        "status": attempt.status,
        "recorded_by": str(attempt.recorded_by) if attempt.recorded_by else None,
        "confirmed_by": str(attempt.confirmed_by) if attempt.confirmed_by else None,
        "external_reference": attempt.external_reference,
        "rejection_reason": attempt.rejection_reason,
        "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
    }


def confirm_manual_payment(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    method: str,
    amount_cents: int | None = None,
    external_reference: str | None = None,
) -> dict[str, Any]:
    _assert_operation(principal, Role.CASHIER, "payments:confirm")
    method, reference = _normalized_method_details(method, external_reference)
    if amount_cents is not None and amount_cents < 0:
        raise DashboardConflict("El importe no puede ser negativo.")

    amount_conflict: str | None = None
    result: dict[str, Any] | None = None
    with session.begin():
        context = _authorized_context(session, principal)
        if context.establishment_id is None:
            raise DashboardAuthorizationError("Caja requiere un establecimiento activo.")
        order = _scoped_order(session, context, order_id)

        if order.payment_status == PaymentStatus.CONFIRMED.value:
            confirmed_attempt = session.scalar(
                select(PaymentAttempt)
                .where(
                    PaymentAttempt.tenant_id == order.tenant_id,
                    PaymentAttempt.order_id == order.id,
                    PaymentAttempt.status == PaymentAttemptStatus.CONFIRMED.value,
                )
                .order_by(PaymentAttempt.created_at.desc())
            )
            return {
                "id": str(order.id),
                "status": order.status,
                "payment_status": order.payment_status,
                "payment_attempt_id": str(confirmed_attempt.id) if confirmed_attempt else None,
                "replayed": True,
            }

        if order.payment_status == PaymentStatus.RECONCILIATION.value:
            previous_attempt = session.scalar(
                select(PaymentAttempt).where(
                    PaymentAttempt.tenant_id == order.tenant_id,
                    PaymentAttempt.order_id == order.id,
                    PaymentAttempt.status == PaymentAttemptStatus.RECONCILIATION.value,
                )
            )
            if previous_attempt is not None and (
                previous_attempt.method == method
                and previous_attempt.amount_cents == amount_cents
                and previous_attempt.external_reference == reference
            ):
                return {
                    "id": str(order.id),
                    "status": order.status,
                    "payment_status": order.payment_status,
                    "payment_attempt_id": str(previous_attempt.id),
                    "attempt_status": previous_attempt.status,
                    "replayed": True,
                }
            raise DashboardConflict("El pago ya está en conciliación; no se debe duplicar el reporte.")

        if order.payment_status != PaymentStatus.PENDING.value:
            raise DashboardConflict("El pedido ya no espera confirmación manual de pago.")
        if order.status not in {
            OrderStatus.PENDING_PAYMENT.value,
            OrderStatus.EXPIRED.value,
        }:
            raise DashboardConflict("El pedido ya no admite un nuevo intento de pago.")

        now = datetime.now(UTC)
        reservation = session.scalar(
            select(Reservation)
            .where(Reservation.tenant_id == order.tenant_id, Reservation.order_id == order.id)
            .with_for_update()
        )
        reservation_active = bool(
            reservation
            and reservation.status == "active"
            and _as_utc(reservation.expires_at) > now
        )
        is_late = order.status == OrderStatus.EXPIRED.value or not reservation_active

        if amount_cents is None:
            if is_late:
                raise DashboardConflict("El pedido no tiene una reserva vigente para registrar el pago.")
            raise DashboardConflict("Se requiere registrar el importe recibido para confirmar el pago.")

        if is_late:
            if reservation is not None and reservation.status == "active":
                expire_due_reservations(session, tenant_id=order.tenant_id, now=now)
                session.flush()
                session.refresh(order)
                session.refresh(reservation)
            if order.status == OrderStatus.PENDING_PAYMENT.value:
                order.status = transition_order(
                    current_status=order.status,
                    next_status=OrderStatus.EXPIRED,
                    payment_status=PaymentStatus.PENDING,
                ).value
                order.updated_at = now
            attempt = PaymentAttempt(
                id=uuid4(),
                tenant_id=order.tenant_id,
                order_id=order.id,
                amount_cents=amount_cents,
                method=method,
                status=PaymentAttemptStatus.RECONCILIATION.value,
                recorded_by=principal.user.id,
                external_reference=reference,
                created_at=now,
            )
            session.add(attempt)
            order.payment_status = PaymentStatus.RECONCILIATION.value
            session.flush()
            _record_operation(
                session,
                tenant_id=order.tenant_id,
                actor_user_id=principal.user.id,
                order=order,
                action="payment.manual_reconciliation_required",
                event_type="order.payment_reconciliation_required",
                details={
                    "payment_attempt_id": str(attempt.id),
                    "method": method,
                    "amount_cents": amount_cents,
                    "expected_amount_cents": order.total_cents,
                    "amount_matches_order": amount_matches_order(
                        amount_cents=amount_cents,
                        total_cents=order.total_cents,
                    ),
                    "external_reference": reference,
                },
            )
            return {
                "id": str(order.id),
                "status": order.status,
                "payment_status": order.payment_status,
                "payment_attempt_id": str(attempt.id),
                "attempt_status": attempt.status,
                "replayed": False,
            }

        if not amount_matches_order(amount_cents=amount_cents, total_cents=order.total_cents):
            reason = (
                f"El importe reportado {amount_cents} no coincide con el total del pedido "
                f"{order.total_cents} centavos."
            )
            attempt = PaymentAttempt(
                id=uuid4(),
                tenant_id=order.tenant_id,
                order_id=order.id,
                amount_cents=amount_cents,
                method=method,
                status=PaymentAttemptStatus.REJECTED.value,
                recorded_by=principal.user.id,
                external_reference=reference,
                rejection_reason=reason,
                created_at=now,
            )
            session.add(attempt)
            session.flush()
            _record_operation(
                session,
                tenant_id=order.tenant_id,
                actor_user_id=principal.user.id,
                order=order,
                action="payment.manual_rejected",
                event_type="order.payment_rejected",
                details={
                    "payment_attempt_id": str(attempt.id),
                    "method": method,
                    "amount_cents": amount_cents,
                    "expected_amount_cents": order.total_cents,
                    "reason": reason,
                },
            )
            amount_conflict = "El importe recibido no coincide con el total del pedido."
        else:
            try:
                next_status = transition_order(
                    current_status=order.status,
                    next_status=OrderStatus.ENABLED,
                    payment_status=PaymentStatus.CONFIRMED,
                    reservation_active=reservation_active,
                )
            except ValueError as exc:
                raise DashboardConflict(str(exc)) from exc

            attempt = PaymentAttempt(
                id=uuid4(),
                tenant_id=order.tenant_id,
                order_id=order.id,
                amount_cents=amount_cents,
                method=method,
                status=PaymentAttemptStatus.CONFIRMED.value,
                confirmed_by=principal.user.id,
                recorded_by=principal.user.id,
                external_reference=reference,
                created_at=now,
            )
            session.add(attempt)
            order.payment_status = PaymentStatus.CONFIRMED.value
            order.status = next_status.value
            order.updated_at = now
            session.flush()
            _record_operation(
                session,
                tenant_id=order.tenant_id,
                actor_user_id=principal.user.id,
                order=order,
                action="payment.manual_confirmed",
                event_type="order.payment_confirmed",
                details={
                    "payment_attempt_id": str(attempt.id),
                    "method": method,
                    "amount_cents": amount_cents,
                    "external_reference": reference,
                },
            )
            result = {
                "id": str(order.id),
                "status": order.status,
                "payment_status": order.payment_status,
                "payment_attempt_id": str(attempt.id),
                "replayed": False,
            }

    if amount_conflict is not None:
        raise DashboardConflict(amount_conflict)
    if result is None:
        raise DashboardConflict("No se pudo registrar el intento de pago.")
    return result


def reject_manual_payment(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    method: str,
    amount_cents: int,
    reason: str,
    external_reference: str | None = None,
) -> dict[str, Any]:
    _assert_operation(principal, Role.CASHIER, "payments:reject")
    method, reference = _normalized_method_details(method, external_reference)
    try:
        normalized_reason = normalize_rejection_reason(reason)
    except ValueError as exc:
        raise DashboardConflict(str(exc)) from exc
    if amount_cents < 0:
        raise DashboardConflict("El importe no puede ser negativo.")

    with session.begin():
        context = _authorized_context(session, principal)
        if context.establishment_id is None:
            raise DashboardAuthorizationError("Caja requiere un establecimiento activo.")
        order = _scoped_order(session, context, order_id)
        if (
            order.status != OrderStatus.PENDING_PAYMENT.value
            or order.payment_status != PaymentStatus.PENDING.value
        ):
            raise DashboardConflict("El pedido ya no admite un rechazo manual de pago.")
        now = datetime.now(UTC)
        reservation = session.scalar(
            select(Reservation)
            .where(Reservation.tenant_id == order.tenant_id, Reservation.order_id == order.id)
            .with_for_update()
        )
        if not (
            reservation
            and reservation.status == "active"
            and _as_utc(reservation.expires_at) > now
        ):
            raise DashboardConflict("La reserva venció; el intento debe enviarse a conciliación.")
        attempt = PaymentAttempt(
            id=uuid4(),
            tenant_id=order.tenant_id,
            order_id=order.id,
            amount_cents=amount_cents,
            method=method,
            status=PaymentAttemptStatus.REJECTED.value,
            recorded_by=principal.user.id,
            external_reference=reference,
            rejection_reason=normalized_reason,
            created_at=now,
        )
        session.add(attempt)
        session.flush()
        _record_operation(
            session,
            tenant_id=order.tenant_id,
            actor_user_id=principal.user.id,
            order=order,
            action="payment.manual_rejected",
            event_type="order.payment_rejected",
            details={
                "payment_attempt_id": str(attempt.id),
                "method": method,
                "amount_cents": amount_cents,
                "reason": normalized_reason,
                "external_reference": reference,
            },
        )
        return {
            "id": str(order.id),
            "payment_attempt_id": str(attempt.id),
            "attempt_status": attempt.status,
            "status": order.status,
            "payment_status": order.payment_status,
            "replayed": False,
        }


def get_payment_history(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
) -> dict[str, Any]:
    _assert_payment_roles(
        principal,
        permission="payments:read",
        allowed_roles=_PAYMENT_READERS,
    )
    with session.begin():
        context = _authorized_context(session, principal)
        order = _scoped_order(session, context, order_id, lock=False)
        attempts = session.scalars(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.tenant_id == order.tenant_id,
                PaymentAttempt.order_id == order.id,
            )
            .order_by(PaymentAttempt.created_at, PaymentAttempt.id)
        ).all()
        return {
            "order_id": str(order.id),
            "payment_status": order.payment_status,
            "attempts": [_payment_attempt_response(attempt) for attempt in attempts],
        }


def list_payment_reconciliations(
    session: Session,
    principal: AuthenticatedPrincipal,
) -> dict[str, Any]:
    _assert_payment_roles(
        principal,
        permission="payments:reconcile",
        allowed_roles=_PAYMENT_ADMINS,
    )
    with session.begin():
        context = _authorized_context(session, principal)
        statement = (
            select(Order, PaymentAttempt)
            .join(
                PaymentAttempt,
                (PaymentAttempt.tenant_id == Order.tenant_id)
                & (PaymentAttempt.order_id == Order.id),
            )
            .where(
                PaymentAttempt.status == PaymentAttemptStatus.RECONCILIATION.value,
                Order.payment_status == PaymentStatus.RECONCILIATION.value,
            )
        )
        if context.tenant_id is not None:
            statement = statement.where(Order.tenant_id == context.tenant_id)
        if context.establishment_id is not None:
            statement = statement.where(Order.establishment_id == context.establishment_id)
        rows = session.execute(statement.order_by(PaymentAttempt.created_at).limit(100)).all()
        return {
            "payments": [
                {
                    "order_id": str(order.id),
                    "payment_attempt_id": str(attempt.id),
                    "public_code": order.public_code,
                    "order_status": order.status,
                    "payment_status": order.payment_status,
                    "amount_cents": attempt.amount_cents,
                    "expected_amount_cents": order.total_cents,
                    "method": attempt.method,
                    "external_reference": attempt.external_reference,
                    "recorded_by": str(attempt.recorded_by) if attempt.recorded_by else None,
                    "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
                }
                for order, attempt in rows
            ]
        }


def request_manual_refund(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    reason: str,
) -> dict[str, Any]:
    _assert_payment_roles(
        principal,
        permission="refunds:request",
        allowed_roles=_PAYMENT_READERS,
    )
    try:
        normalized_reason = normalize_rejection_reason(reason)
    except ValueError as exc:
        raise DashboardConflict(str(exc)) from exc

    with session.begin():
        context = _authorized_context(session, principal)
        order = _scoped_order(session, context, order_id)
        if order.payment_status == PaymentStatus.REFUND_PENDING.value:
            existing = session.scalar(
                select(RefundRequest)
                .where(
                    RefundRequest.tenant_id == order.tenant_id,
                    RefundRequest.order_id == order.id,
                    RefundRequest.status == "requested",
                )
                .order_by(RefundRequest.requested_at.desc())
            )
            if existing is not None:
                return {
                    "id": str(existing.id),
                    "order_id": str(order.id),
                    "status": existing.status,
                    "payment_status": order.payment_status,
                    "replayed": True,
                }
        if order.payment_status != PaymentStatus.CONFIRMED.value:
            raise DashboardConflict("Solo se puede solicitar devolución de un pago confirmado.")
        attempt = session.scalar(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.tenant_id == order.tenant_id,
                PaymentAttempt.order_id == order.id,
                PaymentAttempt.status == PaymentAttemptStatus.CONFIRMED.value,
            )
            .order_by(PaymentAttempt.created_at.desc())
            .with_for_update()
        )
        if attempt is None:
            raise DashboardConflict("No existe un intento confirmado asociado al pedido.")
        now = datetime.now(UTC)
        refund = RefundRequest(
            id=uuid4(),
            tenant_id=order.tenant_id,
            order_id=order.id,
            payment_attempt_id=attempt.id,
            requested_by=principal.user.id,
            amount_cents=attempt.amount_cents,
            reason=normalized_reason,
            status="requested",
            requested_at=now,
        )
        session.add(refund)
        order.payment_status = PaymentStatus.REFUND_PENDING.value
        order.updated_at = now
        session.flush()
        _record_operation(
            session,
            tenant_id=order.tenant_id,
            actor_user_id=principal.user.id,
            order=order,
            action="payment.refund_requested",
            event_type="payment.refund_requested",
            details={
                "refund_request_id": str(refund.id),
                "payment_attempt_id": str(attempt.id),
                "amount_cents": refund.amount_cents,
                "reason": normalized_reason,
            },
        )
        return {
            "id": str(refund.id),
            "order_id": str(order.id),
            "status": refund.status,
            "payment_status": order.payment_status,
            "replayed": False,
        }


def reconcile_manual_payment(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    payment_attempt_id: UUID,
    outcome: str,
    reason: str,
) -> dict[str, Any]:
    _assert_payment_roles(
        principal,
        permission="payments:reconcile",
        allowed_roles=_PAYMENT_ADMINS,
    )
    try:
        normalized_reason = normalize_rejection_reason(reason)
    except ValueError as exc:
        raise DashboardConflict(str(exc)) from exc
    if outcome not in {"refund_required", "not_received"}:
        raise DashboardConflict("El resultado de conciliación no es válido.")

    with session.begin():
        context = _authorized_context(session, principal)
        order = _scoped_order(session, context, order_id)
        attempt = session.scalar(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.id == payment_attempt_id,
                PaymentAttempt.tenant_id == order.tenant_id,
                PaymentAttempt.order_id == order.id,
                PaymentAttempt.status.in_(
                    (
                        PaymentAttemptStatus.RECONCILIATION.value,
                        PaymentStatus.REFUND_PENDING.value,
                        PaymentAttemptStatus.REJECTED.value,
                    )
                ),
            )
            .with_for_update()
        )
        if attempt is None:
            raise DashboardNotFound("No se encontró el intento de pago pendiente de conciliación.")
        if order.status != OrderStatus.EXPIRED.value:
            raise DashboardConflict("La conciliación no puede reactivar ni cambiar el estado del pedido.")
        if (
            order.payment_status == PaymentStatus.REFUND_PENDING.value
            and attempt.status == PaymentStatus.REFUND_PENDING.value
            and outcome == "refund_required"
        ):
            refund = session.scalar(
                select(RefundRequest).where(
                    RefundRequest.payment_attempt_id == attempt.id,
                    RefundRequest.status == "requested",
                )
            )
            if refund is not None:
                return {
                    "id": str(order.id),
                    "payment_attempt_id": str(attempt.id),
                    "status": order.status,
                    "payment_status": order.payment_status,
                    "attempt_status": attempt.status,
                    "replayed": True,
                }
        if (
            order.payment_status == PaymentStatus.REJECTED.value
            and attempt.status == PaymentAttemptStatus.REJECTED.value
            and attempt.rejection_reason == normalized_reason
            and outcome == "not_received"
        ):
            return {
                "id": str(order.id),
                "payment_attempt_id": str(attempt.id),
                "status": order.status,
                "payment_status": order.payment_status,
                "attempt_status": attempt.status,
                "replayed": True,
            }
        if (
            order.payment_status != PaymentStatus.RECONCILIATION.value
            or attempt.status != PaymentAttemptStatus.RECONCILIATION.value
        ):
            raise DashboardConflict("El pedido o el intento ya no están pendientes de conciliación.")

        now = datetime.now(UTC)
        if outcome == "refund_required":
            attempt.status = PaymentStatus.REFUND_PENDING.value
            order.payment_status = PaymentStatus.REFUND_PENDING.value
            refund = RefundRequest(
                id=uuid4(),
                tenant_id=order.tenant_id,
                order_id=order.id,
                payment_attempt_id=attempt.id,
                requested_by=principal.user.id,
                amount_cents=attempt.amount_cents,
                reason=normalized_reason,
                status="requested",
                requested_at=now,
            )
            session.add(refund)
            action = "payment.reconciliation_refund_required"
            event_type = "payment.reconciliation_refund_required"
            details = {
                "payment_attempt_id": str(attempt.id),
                "refund_request_id": str(refund.id),
                "amount_cents": attempt.amount_cents,
                "reason": normalized_reason,
            }
        else:
            attempt.status = PaymentAttemptStatus.REJECTED.value
            attempt.rejection_reason = normalized_reason
            order.payment_status = PaymentStatus.REJECTED.value
            action = "payment.reconciliation_not_received"
            event_type = "payment.reconciliation_not_received"
            details = {
                "payment_attempt_id": str(attempt.id),
                "amount_cents": attempt.amount_cents,
                "reason": normalized_reason,
            }
        order.updated_at = now
        session.flush()
        _record_operation(
            session,
            tenant_id=order.tenant_id,
            actor_user_id=principal.user.id,
            order=order,
            action=action,
            event_type=event_type,
            details=details,
        )
        return {
            "id": str(order.id),
            "payment_attempt_id": str(attempt.id),
            "status": order.status,
            "payment_status": order.payment_status,
            "attempt_status": attempt.status,
            "replayed": False,
        }
