from __future__ import annotations

import hashlib
import hmac
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role
from unifood.logic_rules.incident_rules import validate_incident_report
from unifood.logic_rules.order_rules import (
    OrderStatus,
    PaymentStatus,
    can_enqueue_for_preparation,
    can_validate_pickup,
    transition_order,
)
from unifood.persistence.database import set_rls_context
from unifood.persistence.models import (
    AuditEvent,
    Batch,
    Establishment,
    Order,
    OrderIncident,
    OrderLine,
    OutboxEvent,
    PaymentAttempt,
    Reservation,
    Tenant,
)
from unifood.processor.authentication_service import AuthenticatedPrincipal


class DashboardError(Exception):
    """Base class for errors raised by a dashboard operation."""


class DashboardAuthorizationError(DashboardError):
    pass


class DashboardNotFound(DashboardError):
    pass


class DashboardConflict(DashboardError):
    pass


_LIMA = ZoneInfo("America/Lima")
_OPEN_ORDER_STATUSES = (
    OrderStatus.PENDING_PAYMENT.value,
    OrderStatus.ENABLED.value,
    OrderStatus.IN_PREPARATION.value,
    OrderStatus.READY.value,
)
_ACTIVE_STUDENT_STATUSES = _OPEN_ORDER_STATUSES


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class _Context:
    def __init__(self, *, role: Role, tenant_id: UUID | None, establishment_id: UUID | None) -> None:
        self.role = role
        self.tenant_id = tenant_id
        self.establishment_id = establishment_id


def _authorized_context(session: Session, principal: AuthenticatedPrincipal) -> _Context:
    role_value = principal.role
    try:
        role = Role(role_value) if role_value is not None else None
    except ValueError:
        role = None
    if role is None:
        raise DashboardAuthorizationError("El contexto activo no tiene un rol operativo único.")

    required_by_role: dict[Role, tuple[str, ...]] = {
        Role.STUDENT: ("orders:read_own",),
        Role.CASHIER: ("orders:read",),
        Role.KITCHEN: ("kds:read", "orders:read"),
        Role.DELIVERY: ("orders:read", "pickup:validate"),
        Role.TENANT_ADMIN: ("orders:read", "tenant:read", "reports:read"),
        Role.ESTABLISHMENT_ADMIN: ("orders:read", "reports:read"),
        Role.SAAS_ADMIN: ("tenants:manage", "metrics:read"),
    }
    if any(not principal.has_permission(permission) for permission in required_by_role[role]):
        raise DashboardAuthorizationError("No tienes permiso para consultar este panel.")

    if role is Role.SAAS_ADMIN:
        if not principal.saas_admin_granted:
            raise DashboardAuthorizationError("El acceso de plataforma requiere un grant SaaS vigente.")
        set_rls_context(session, user_id=principal.user.id)
        return _Context(role=role, tenant_id=None, establishment_id=None)

    active_memberships = principal.active_memberships
    if not active_memberships:
        if role is not Role.STUDENT:
            raise DashboardAuthorizationError("Selecciona una pertenencia autorizada.")
        set_rls_context(session, user_id=principal.user.id)
        return _Context(role=role, tenant_id=None, establishment_id=None)

    selected_id = principal.session.active_membership_id
    membership = next((item for item in active_memberships if item.id == selected_id), None)
    if membership is None:
        raise DashboardAuthorizationError("Selecciona una pertenencia autorizada.")

    authorized_establishments = principal.establishments_by_membership.get(membership.id, ())
    establishment_id = principal.session.active_establishment_id
    if establishment_id is not None and establishment_id not in authorized_establishments:
        raise DashboardAuthorizationError("El establecimiento activo no pertenece a tu contexto.")
    if establishment_id is None and len(authorized_establishments) == 1:
        establishment_id = authorized_establishments[0]

    if role in {Role.CASHIER, Role.KITCHEN, Role.DELIVERY, Role.ESTABLISHMENT_ADMIN}:
        if establishment_id is None or establishment_id not in authorized_establishments:
            raise DashboardAuthorizationError("Selecciona un establecimiento autorizado.")
    set_rls_context(
        session,
        user_id=principal.user.id,
        tenant_id=membership.tenant_id,
        establishment_id=establishment_id,
    )
    return _Context(role=role, tenant_id=membership.tenant_id, establishment_id=establishment_id)


def _day_bounds() -> tuple[datetime, datetime]:
    local_now = datetime.now(_LIMA)
    start_local = datetime.combine(local_now.date(), time.min, tzinfo=_LIMA)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def _scope_orders(statement, context: _Context):
    if context.tenant_id is not None:
        statement = statement.where(Order.tenant_id == context.tenant_id)
    if context.establishment_id is not None:
        statement = statement.where(Order.establishment_id == context.establishment_id)
    return statement


def _order_rows(
    session: Session,
    context: _Context,
    *,
    user_id: UUID | None = None,
    statuses=None,
    payment_status: str | None = None,
    oldest_first: bool = False,
    limit: int | None = 40,
) -> list[Order]:
    statement = select(Order)
    if context.role is Role.STUDENT:
        statement = statement.where(Order.user_id == user_id)
    else:
        statement = _scope_orders(statement, context)
    if statuses:
        statement = statement.where(Order.status.in_(statuses))
    if payment_status is not None:
        statement = statement.where(Order.payment_status == payment_status)
    ordering = (Order.created_at.asc(), Order.id.asc()) if oldest_first else (
        Order.created_at.desc(), Order.id.desc()
    )
    statement = statement.order_by(*ordering)
    if limit is not None:
        statement = statement.limit(limit)
    return session.scalars(statement).all()


def _serialize_orders(session: Session, orders: list[Order]) -> list[dict[str, Any]]:
    if not orders:
        return []
    order_ids = [order.id for order in orders]
    grouped: dict[UUID, list[dict[str, Any]]] = defaultdict(list)
    rows = session.execute(
        select(OrderLine.order_id, OrderLine.product_name_snapshot, OrderLine.quantity)
        .where(OrderLine.order_id.in_(order_ids))
        .order_by(OrderLine.id)
    ).all()
    for order_id, product_name, quantity in rows:
        grouped[order_id].append({"product_name": product_name, "quantity": quantity})
    return [
        {
            "id": str(order.id),
            "public_code": order.public_code,
            "channel": order.channel,
            "status": order.status,
            "payment_status": order.payment_status,
            "total_cents": order.total_cents,
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "lines": grouped[order.id],
        }
        for order in orders
    ]


def _serialize_kitchen_orders(
    session: Session,
    orders: list[Order],
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    if not orders:
        return []
    order_ids = [order.id for order in orders]
    tenant_id = orders[0].tenant_id
    grouped_lines: dict[UUID, list[dict[str, Any]]] = defaultdict(list)
    line_rows = session.execute(
        select(
            OrderLine.order_id,
            OrderLine.product_name_snapshot,
            OrderLine.quantity,
            Batch.name,
        )
        .join(
            Batch,
            (Batch.tenant_id == OrderLine.tenant_id) & (Batch.id == OrderLine.batch_id),
        )
        .where(
            OrderLine.tenant_id == tenant_id,
            OrderLine.order_id.in_(order_ids),
        )
        .order_by(OrderLine.order_id, OrderLine.id)
    ).all()
    for order_id, product_name, quantity, batch_name in line_rows:
        grouped_lines[order_id].append(
            {
                "product_name": product_name,
                "quantity": quantity,
                "batch_name": batch_name,
            }
        )

    grouped_incidents: dict[UUID, list[dict[str, Any]]] = defaultdict(list)
    incidents = session.scalars(
        select(OrderIncident)
        .where(
            OrderIncident.tenant_id == tenant_id,
            OrderIncident.order_id.in_(order_ids),
            OrderIncident.status == "open",
        )
        .order_by(OrderIncident.created_at, OrderIncident.id)
    ).all()
    for incident in incidents:
        grouped_incidents[incident.order_id].append(
            {
                "id": str(incident.id),
                "category": incident.category,
                "priority": incident.priority,
                "description": incident.description,
                "created_at": incident.created_at.isoformat(),
            }
        )

    now_utc = _as_utc(now)
    return [
        {
            "id": str(order.id),
            "public_code": order.public_code,
            "status": order.status,
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "waiting_seconds": max(
                0, int((now_utc - _as_utc(order.created_at)).total_seconds())
            ) if order.created_at else 0,
            "preparation_started_at": (
                order.preparation_started_at.isoformat()
                if order.preparation_started_at
                else None
            ),
            "ready_at": order.ready_at.isoformat() if order.ready_at else None,
            "batch_names": list(
                dict.fromkeys(line["batch_name"] for line in grouped_lines[order.id])
            ),
            "lines": grouped_lines[order.id],
            "incidents": grouped_incidents[order.id],
        }
        for order in orders
    ]


def _payment_total(session: Session, context: _Context, start: datetime, end: datetime) -> int:
    statement = (
        select(func.coalesce(func.sum(PaymentAttempt.amount_cents), 0))
        .join(Order, (Order.tenant_id == PaymentAttempt.tenant_id) & (Order.id == PaymentAttempt.order_id))
        .where(
            PaymentAttempt.status == PaymentStatus.CONFIRMED.value,
            PaymentAttempt.created_at >= start,
            PaymentAttempt.created_at < end,
        )
    )
    if context.tenant_id is not None:
        statement = statement.where(Order.tenant_id == context.tenant_id)
    if context.establishment_id is not None:
        statement = statement.where(Order.establishment_id == context.establishment_id)
    return int(session.scalar(statement) or 0)


def get_dashboard_summary(session: Session, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """Return real, role-scoped metrics and a small work queue under transaction-local RLS."""
    with session.begin():
        context = _authorized_context(session, principal)
        day_start, day_end = _day_bounds()
        metrics: dict[str, int] = {}
        orders: list[Order] = []
        context_name = ""

        if context.establishment_id is not None:
            context_name = session.scalar(
                select(Establishment.name).where(Establishment.id == context.establishment_id)
            ) or "Establecimiento autorizado"
        elif context.tenant_id is not None:
            context_name = session.scalar(
                select(Tenant.name).where(Tenant.id == context.tenant_id)
            ) or "Concesionario autorizado"
        elif context.role is Role.SAAS_ADMIN:
            context_name = "Plataforma"
        else:
            context_name = "Cuenta de estudiante"

        if context.role is Role.STUDENT:
            orders = _order_rows(session, context, user_id=principal.user.id, limit=25)
            metrics = {
                "orders_total": int(session.scalar(
                    select(func.count(Order.id)).where(Order.user_id == principal.user.id)
                ) or 0),
                "orders_active": int(session.scalar(
                    select(func.count(Order.id)).where(
                        Order.user_id == principal.user.id,
                        Order.status.in_(_ACTIVE_STUDENT_STATUSES),
                    )
                ) or 0),
                "ready_for_pickup": int(session.scalar(
                    select(func.count(Order.id)).where(
                        Order.user_id == principal.user.id,
                        Order.status == OrderStatus.READY.value,
                    )
                ) or 0),
            }
        elif context.role is Role.CASHIER:
            orders = _order_rows(session, context, statuses=_OPEN_ORDER_STATUSES)
            base = select(func.count(Order.id)).where(
                Order.status == OrderStatus.PENDING_PAYMENT.value,
                Order.payment_status == PaymentStatus.PENDING.value,
            )
            base = _scope_orders(base, context)
            metrics = {
                "payments_due": int(session.scalar(base) or 0),
                "paid_today_cents": _payment_total(session, context, day_start, day_end),
                "ready_for_pickup": int(session.scalar(
                    _scope_orders(
                        select(func.count(Order.id)).where(Order.status == OrderStatus.READY.value),
                        context,
                    )
                ) or 0),
            }
        elif context.role is Role.KITCHEN:
            kitchen_statuses = (
                OrderStatus.ENABLED.value,
                OrderStatus.IN_PREPARATION.value,
                OrderStatus.READY.value,
            )
            orders = _order_rows(
                session,
                context,
                statuses=kitchen_statuses,
                payment_status=PaymentStatus.CONFIRMED.value,
                oldest_first=True,
                limit=None,
            )
            metrics = {
                "new_orders": int(session.scalar(_scope_orders(
                    select(func.count(Order.id)).where(
                        Order.status == OrderStatus.ENABLED.value,
                        Order.payment_status == PaymentStatus.CONFIRMED.value,
                    ),
                    context,
                )) or 0),
                "in_preparation": int(session.scalar(_scope_orders(
                    select(func.count(Order.id)).where(
                        Order.status == OrderStatus.IN_PREPARATION.value,
                        Order.payment_status == PaymentStatus.CONFIRMED.value,
                    ),
                    context,
                )) or 0),
                "ready": int(session.scalar(_scope_orders(
                    select(func.count(Order.id)).where(
                        Order.status == OrderStatus.READY.value,
                        Order.payment_status == PaymentStatus.CONFIRMED.value,
                    ),
                    context,
                )) or 0),
            }
        elif context.role is Role.DELIVERY:
            orders = _order_rows(session, context, statuses=(OrderStatus.READY.value,))
            metrics = {
                "ready_for_pickup": len(orders),
                "delivered_today": int(session.scalar(_scope_orders(
                    select(func.count(Order.id)).where(
                        Order.status == OrderStatus.DELIVERED.value,
                        Order.delivered_at >= day_start,
                        Order.delivered_at < day_end,
                    ),
                    context,
                )) or 0),
            }
        elif context.role in {Role.TENANT_ADMIN, Role.ESTABLISHMENT_ADMIN}:
            today_orders = _scope_orders(
                select(func.count(Order.id)).where(Order.created_at >= day_start, Order.created_at < day_end),
                context,
            )
            due = _scope_orders(
                select(func.count(Order.id)).where(
                    Order.created_at >= day_start,
                    Order.created_at < day_end,
                    Order.payment_status == PaymentStatus.PENDING.value,
                ),
                context,
            )
            orders = _order_rows(session, context, limit=30)
            metrics = {
                "orders_today": int(session.scalar(today_orders) or 0),
                "payments_due_today": int(session.scalar(due) or 0),
                "confirmed_sales_today_cents": _payment_total(session, context, day_start, day_end),
            }
        elif context.role is Role.SAAS_ADMIN:
            metrics = {
                "active_tenants": int(session.scalar(
                    select(func.count(Tenant.id)).where(Tenant.status == "active")
                ) or 0),
                "active_establishments": int(session.scalar(
                    select(func.count(Establishment.id)).where(Establishment.is_active.is_(True))
                ) or 0),
            }
        else:
            raise DashboardAuthorizationError("No hay un panel para este perfil.")

        return {
            "role": context.role.value,
            "context": context_name,
            "metrics": metrics,
            "orders": (
                _serialize_kitchen_orders(session, orders, now=datetime.now(UTC))
                if context.role is Role.KITCHEN
                else _serialize_orders(session, orders)
            ),
            "updated_at": datetime.now(UTC).isoformat(),
        }


def _assert_operation(principal: AuthenticatedPrincipal, expected_role: Role, permission: str) -> None:
    if principal.role != expected_role.value or not principal.has_permission(permission):
        raise DashboardAuthorizationError("No tienes permiso para realizar esta acción.")


def _scoped_order(session: Session, context: _Context, order_id: UUID, *, lock: bool = True) -> Order:
    statement = select(Order).where(Order.id == order_id)
    statement = _scope_orders(statement, context)
    if lock:
        statement = statement.with_for_update()
    order = session.scalar(statement)
    if order is None:
        raise DashboardNotFound("No se encontró el pedido en el contexto autorizado.")
    return order


def get_operational_order_details(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
) -> dict[str, Any]:
    """Return a safe, establishment-scoped order detail for operational staff."""
    reader_roles = {
        Role.CASHIER.value,
        Role.DELIVERY.value,
        Role.TENANT_ADMIN.value,
        Role.ESTABLISHMENT_ADMIN.value,
    }
    if principal.role not in reader_roles or not principal.has_permission("orders:read"):
        raise DashboardAuthorizationError("No tienes permiso para consultar detalles operativos.")

    with session.begin():
        context = _authorized_context(session, principal)
        order = _scoped_order(session, context, order_id, lock=False)
        lines = session.scalars(
            select(OrderLine)
            .where(OrderLine.tenant_id == order.tenant_id, OrderLine.order_id == order.id)
            .order_by(OrderLine.id)
        ).all()
        return {
            "id": str(order.id),
            "public_code": order.public_code,
            "establishment_id": str(order.establishment_id),
            "channel": order.channel,
            "status": order.status,
            "payment_status": order.payment_status,
            "total_cents": order.total_cents,
            "reservation_expires_at": order.reservation_expires_at,
            "created_at": order.created_at,
            "updated_at": order.updated_at,
            "delivered_at": order.delivered_at,
            "lines": [
                {
                    "product_id": str(line.product_id),
                    "product_name": line.product_name_snapshot,
                    "quantity": line.quantity,
                    "unit_price_cents": line.unit_price_cents,
                    "line_total_cents": line.quantity * line.unit_price_cents,
                }
                for line in lines
            ],
        }


def report_order_incident(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    category: str,
    priority: str,
    description: str,
) -> dict[str, Any]:
    """Persist an incident for a visible order under the reporter's active scope."""
    reporter_roles = {
        Role.CASHIER.value,
        Role.KITCHEN.value,
        Role.TENANT_ADMIN.value,
        Role.ESTABLISHMENT_ADMIN.value,
    }
    if principal.role not in reporter_roles or not (
        principal.has_permission("incidents:create")
        or principal.has_permission("incidents:manage")
    ):
        raise DashboardAuthorizationError("No tienes permiso para registrar incidencias.")
    try:
        normalized_description = validate_incident_report(
            category=category,
            priority=priority,
            description=description,
        )
    except ValueError as exc:
        raise DashboardConflict(str(exc)) from exc

    with session.begin():
        context = _authorized_context(session, principal)
        order = _scoped_order(session, context, order_id, lock=False)
        created_at = datetime.now(UTC)
        incident = OrderIncident(
            tenant_id=order.tenant_id,
            order_id=order.id,
            reporter_user_id=principal.user.id,
            category=category,
            priority=priority,
            description=normalized_description,
            status="open",
            created_at=created_at,
        )
        session.add(incident)
        session.flush()
        _record_operation(
            session,
            tenant_id=order.tenant_id,
            actor_user_id=principal.user.id,
            order=order,
            action="order.incident_reported",
            event_type="order.incident_reported",
            details={
                "incident_id": str(incident.id),
                "category": incident.category,
                "priority": incident.priority,
            },
        )
        return {
            "id": str(incident.id),
            "order_id": str(incident.order_id),
            "category": incident.category,
            "priority": incident.priority,
            "description": incident.description,
            "status": incident.status,
            "created_at": incident.created_at,
        }


def _record_operation(
    session: Session,
    *,
    tenant_id: UUID,
    actor_user_id: UUID,
    order: Order,
    action: str,
    event_type: str,
    details: dict[str, Any],
) -> None:
    safe_details = dict(details)
    session.add(AuditEvent(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        action=action,
        entity_type="order",
        entity_id=str(order.id),
        details=safe_details,
    ))
    session.add(OutboxEvent(
        tenant_id=tenant_id,
        event_type=event_type,
        payload={"order_id": str(order.id), "public_code": order.public_code, **safe_details},
    ))


def confirm_manual_payment(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    method: str,
    amount_cents: int | None = None,
    external_reference: str | None = None,
) -> dict[str, Any]:
    from unifood.processor.payment_service import confirm_manual_payment as process_payment

    return process_payment(
        session,
        principal,
        order_id,
        method=method,
        amount_cents=amount_cents,
        external_reference=external_reference,
    )


def _kitchen_transition_payload(order: Order, *, replayed: bool) -> dict[str, Any]:
    return {
        "id": str(order.id),
        "status": order.status,
        "replayed": replayed,
        "preparation_started_at": (
            order.preparation_started_at.isoformat()
            if order.preparation_started_at
            else None
        ),
        "ready_at": order.ready_at.isoformat() if order.ready_at else None,
    }


def advance_kitchen_order(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    next_status: str,
) -> dict[str, Any]:
    _assert_operation(principal, Role.KITCHEN, "orders:advance_preparation")
    if next_status not in {OrderStatus.IN_PREPARATION.value, OrderStatus.READY.value}:
        raise DashboardConflict("La cocina solo puede iniciar o finalizar la preparación.")
    with session.begin():
        context = _authorized_context(session, principal)
        if context.establishment_id is None:
            raise DashboardAuthorizationError("Cocina requiere un establecimiento activo.")
        order = _scoped_order(session, context, order_id)
        if order.status == next_status:
            return _kitchen_transition_payload(order, replayed=True)

        now = datetime.now(UTC)
        reservation_active = False
        if next_status == OrderStatus.IN_PREPARATION.value:
            reservation = session.scalar(
                select(Reservation).where(
                    Reservation.tenant_id == order.tenant_id,
                    Reservation.order_id == order.id,
                )
            )
            reservation_active = bool(
                reservation
                and reservation.status == "active"
                # The deadline limits payment, not preparation of paid stock.
            )
            if not can_enqueue_for_preparation(
                payment_status=order.payment_status,
                reservation_active=reservation_active,
            ):
                raise DashboardConflict("El pedido no está pagado con una reserva vigente.")
        try:
            target = transition_order(
                current_status=order.status,
                next_status=next_status,
                payment_status=order.payment_status,
                reservation_active=reservation_active,
            )
        except ValueError as exc:
            raise DashboardConflict(str(exc)) from exc

        previous_status = order.status
        order.status = target.value
        if target is OrderStatus.IN_PREPARATION:
            order.preparation_started_at = now
        elif target is OrderStatus.READY:
            order.ready_at = now
        order.updated_at = now
        session.flush()
        _record_operation(
            session,
            tenant_id=order.tenant_id,
            actor_user_id=principal.user.id,
            order=order,
            action="order.preparation_advanced",
            event_type="order.preparation_status_changed",
            details={"from_status": previous_status, "to_status": target.value},
        )
        return _kitchen_transition_payload(order, replayed=False)


def validate_pickup(
    session: Session,
    principal: AuthenticatedPrincipal,
    order_id: UUID,
    *,
    credential: str,
) -> dict[str, Any]:
    _assert_operation(principal, Role.DELIVERY, "pickup:validate")
    if not credential or len(credential) > 256:
        raise DashboardConflict("La credencial de recojo no es válida.")
    with session.begin():
        context = _authorized_context(session, principal)
        if context.establishment_id is None:
            raise DashboardAuthorizationError("Entrega requiere un establecimiento activo.")
        order = _scoped_order(session, context, order_id)
        supplied_hash = hashlib.sha256(credential.encode("utf-8")).hexdigest()
        stored_hash = order.pickup_token_hash or ""
        credential_valid = bool(stored_hash) and hmac.compare_digest(supplied_hash, stored_hash)
        now = datetime.now(UTC)
        expires_at = order.pickup_credential_expires_at
        credential_unexpired = bool(
            expires_at is not None and _as_utc(expires_at) > now
        )
        credential_unused = order.pickup_token_used_at is None
        can_deliver = can_validate_pickup(
            order_status=order.status,
            credential_valid=credential_valid,
            already_delivered=order.delivered_at is not None,
            credential_unexpired=credential_unexpired,
            credential_unused=credential_unused,
        )
        if not can_deliver:
            raise DashboardConflict("La credencial no coincide o el pedido no está listo para entregar.")
        try:
            target = transition_order(
                current_status=order.status,
                next_status=OrderStatus.DELIVERED,
                payment_status=order.payment_status,
                pickup_credential_valid=credential_valid,
            )
        except ValueError as exc:
            raise DashboardConflict(str(exc)) from exc

        order.status = target.value
        order.delivered_at = now
        order.pickup_token_used_at = now
        session.flush()
        _record_operation(
            session,
            tenant_id=order.tenant_id,
            actor_user_id=principal.user.id,
            order=order,
            action="pickup.credential_validated",
            event_type="order.delivered",
            details={"delivered_at": order.delivered_at.isoformat()},
        )
        return {"id": str(order.id), "status": order.status, "replayed": False}
