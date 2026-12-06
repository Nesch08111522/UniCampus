from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4

from sqlalchemy import and_, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from unifood.logic_rules.order_rules import (
    OrderStatus,
    PaymentStatus,
    reserve_quantity,
    transition_order,
)
from unifood.persistence.database import set_rls_context
from unifood.persistence.models import (
    AuditEvent,
    Batch,
    BatchProduct,
    Establishment,
    InventoryMovement,
    Order,
    OrderLine,
    OutboxEvent,
    Product,
    Reservation,
    ReservationLine,
)


class OrderNotAvailable(Exception):
    pass


class StockUnavailable(Exception):
    pass


class OrderConflict(Exception):
    pass


@dataclass(frozen=True)
class RequestedLine:
    product_id: UUID
    batch_id: UUID
    quantity: int


@dataclass(frozen=True)
class OrderCreationResult:
    id: str
    public_code: str
    status: str
    payment_status: str
    total_cents: int
    reservation_expires_at: datetime
    pickup_credential: str | None
    replayed: bool


@dataclass(frozen=True)
class OrderCancellationResult:
    id: str
    status: str
    replayed: bool


@dataclass(frozen=True)
class PickupCredentialResult:
    credential: str
    qr_data_url: str
    expires_at: datetime


def _expire_due_reservations_sqlite(
    session: Session,
    *,
    tenant_id: UUID,
    now: datetime,
    batch_size: int,
) -> int:
    statement = (
        select(Reservation)
        .join(
            Order,
            and_(Order.tenant_id == Reservation.tenant_id, Order.id == Reservation.order_id),
        )
        .where(
            Reservation.status == "active",
            Reservation.expires_at <= now,
            Reservation.tenant_id == tenant_id,
            Order.status == OrderStatus.PENDING_PAYMENT.value,
            Order.payment_status == PaymentStatus.PENDING.value,
        )
        .order_by(Reservation.expires_at, Reservation.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    due = session.scalars(statement).all()
    expired_count = 0
    for reservation in due:
        order = session.scalar(
            select(Order)
            .where(
                Order.tenant_id == reservation.tenant_id,
                Order.id == reservation.order_id,
                Order.status == OrderStatus.PENDING_PAYMENT.value,
                Order.payment_status == PaymentStatus.PENDING.value,
            )
            .with_for_update(skip_locked=True)
        )
        if order is None:
            continue
        lines = session.scalars(
            select(ReservationLine).where(
                ReservationLine.tenant_id == reservation.tenant_id,
                ReservationLine.reservation_id == reservation.id,
            )
        ).all()
        if not lines:
            raise RuntimeError("La reserva vencida no tiene líneas de inventario.")
        for line in lines:
            restored = session.execute(
                update(BatchProduct)
                .where(
                    BatchProduct.tenant_id == reservation.tenant_id,
                    BatchProduct.batch_id == line.batch_id,
                    BatchProduct.product_id == line.product_id,
                )
                .values(available_quantity=BatchProduct.available_quantity + line.quantity)
            )
            if restored.rowcount != 1:
                raise RuntimeError("No se pudo restaurar exactamente una línea de inventario.")
            session.add(
                InventoryMovement(
                    tenant_id=reservation.tenant_id,
                    batch_id=line.batch_id,
                    product_id=line.product_id,
                    order_id=order.id,
                    reservation_id=reservation.id,
                    movement_type="release",
                    quantity_delta=line.quantity,
                    reason="reservation_expired",
                )
            )

        order.status = transition_order(
            current_status=order.status,
            next_status=OrderStatus.EXPIRED,
            payment_status=order.payment_status,
        ).value
        reservation.status = "released"
        reservation.released_at = now
        session.add(
            AuditEvent(
                tenant_id=order.tenant_id,
                actor_user_id=None,
                action="reservation.expired",
                entity_type="order",
                entity_id=str(order.id),
                details={"reservation_id": str(reservation.id), "line_count": len(lines)},
            )
        )
        session.add(
            OutboxEvent(
                tenant_id=order.tenant_id,
                event_type="order.reservation_expired",
                payload={
                    "order_id": str(order.id),
                    "public_code": order.public_code,
                    "reservation_id": str(reservation.id),
                },
            )
        )
        expired_count += 1
    return expired_count


def expire_due_reservations(
    session: Session,
    *,
    tenant_id: UUID,
    now: datetime | None = None,
    batch_size: int = 100,
) -> int:
    """Expire pending unpaid reservations in one tenant's caller transaction."""
    if tenant_id is None:
        raise ValueError("La expiración desde la API requiere un tenant validado.")
    if not 1 <= batch_size <= 1000:
        raise ValueError("El tamaño del lote debe estar entre 1 y 1000.")
    current_time = now or datetime.now(UTC)
    current_time = (
        current_time.replace(tzinfo=UTC)
        if current_time.tzinfo is None
        else current_time.astimezone(UTC)
    )
    dialect = session.bind.dialect.name if session.bind is not None else None
    if dialect == "postgresql":
        result = session.scalar(
            text(
                "SELECT public.unifood_expire_due_reservations(:batch_size, :tenant_id)"
            ),
            {"batch_size": batch_size, "tenant_id": tenant_id},
        )
        return int(result or 0)
    if dialect == "sqlite":
        return _expire_due_reservations_sqlite(
            session,
            tenant_id=tenant_id,
            now=current_time,
            batch_size=batch_size,
        )
    raise RuntimeError("La expiración de reservas requiere PostgreSQL o SQLite de pruebas.")


def cancel_student_order(
    session: Session, *, user_id: UUID, order_id: UUID, channel: str = "digital"
) -> OrderCancellationResult:
    """Cancel one unpaid order and release its reservation atomically."""
    if channel not in {"digital", "assisted"}:
        raise ValueError("El canal de cancelación no es válido.")
    postgresql = session.bind is not None and session.bind.dialect.name == "postgresql"
    with session.begin():
        set_rls_context(session, user_id=user_id)
        order_query = select(Order).where(
            Order.id == order_id,
            Order.user_id == user_id,
            Order.channel == channel,
        )
        # PostgreSQL's SECURITY DEFINER function owns the row locks; FOR UPDATE
        # here would also require the runtime role's UPDATE RLS policy.
        if not postgresql:
            order_query = order_query.with_for_update()
        order = session.scalar(order_query)
        if order is None:
            raise OrderNotAvailable
        set_rls_context(
            session,
            user_id=user_id,
            tenant_id=order.tenant_id,
            establishment_id=order.establishment_id,
        )
        reservation_query = select(Reservation).where(
            Reservation.tenant_id == order.tenant_id,
            Reservation.order_id == order.id,
        )
        if not postgresql:
            reservation_query = reservation_query.with_for_update()
        reservation = session.scalar(reservation_query)
        if reservation is None:
            raise OrderConflict("El pedido no tiene una reserva que pueda liberarse.")
        if order.status == OrderStatus.CANCELLED.value and reservation.status == "released":
            return OrderCancellationResult(id=str(order.id), status=order.status, replayed=True)
        try:
            next_status = transition_order(
                current_status=order.status,
                next_status=OrderStatus.CANCELLED,
                payment_status=order.payment_status,
                reservation_active=reservation.status == "active",
            )
        except ValueError as exc:
            raise OrderConflict(str(exc)) from exc

        if postgresql:
            accepted = session.scalar(
                text("SELECT public.unifood_cancel_order_reservation(:order_id)"),
                {"order_id": order.id},
            )
            if not accepted:
                raise OrderConflict("El pedido dejó de ser cancelable en este contexto.")
            session.refresh(order)
            return OrderCancellationResult(id=str(order.id), status=order.status, replayed=False)

        now = datetime.now(UTC)
        lines = session.scalars(
            select(ReservationLine).where(
                ReservationLine.tenant_id == order.tenant_id,
                ReservationLine.reservation_id == reservation.id,
            )
        ).all()
        if not lines:
            raise RuntimeError("La reserva que se cancela no tiene líneas de inventario.")
        for line in lines:
            restored = session.execute(
                update(BatchProduct)
                .where(
                    BatchProduct.tenant_id == order.tenant_id,
                    BatchProduct.batch_id == line.batch_id,
                    BatchProduct.product_id == line.product_id,
                )
                .values(available_quantity=BatchProduct.available_quantity + line.quantity)
            )
            if restored.rowcount != 1:
                raise RuntimeError("No se pudo restaurar exactamente una línea de inventario.")
            session.add(
                InventoryMovement(
                    tenant_id=order.tenant_id,
                    batch_id=line.batch_id,
                    product_id=line.product_id,
                    order_id=order.id,
                    reservation_id=reservation.id,
                    movement_type="release",
                    quantity_delta=line.quantity,
                    actor_user_id=user_id,
                    reason="customer_cancelled",
                )
                )
        reservation.status = "released"
        reservation.released_at = now
        order.status = next_status.value
        order.updated_at = now
        session.add(
            AuditEvent(
                tenant_id=order.tenant_id,
                actor_user_id=user_id,
                action="reservation.cancelled",
                entity_type="order",
                entity_id=str(order.id),
                details={"reservation_id": str(reservation.id), "line_count": len(lines)},
            )
        )
        session.add(
            OutboxEvent(
                tenant_id=order.tenant_id,
                event_type="order.reservation_cancelled",
                payload={
                    "order_id": str(order.id),
                    "public_code": order.public_code,
                    "reservation_id": str(reservation.id),
                },
            )
        )
        session.flush()
        return OrderCancellationResult(id=str(order.id), status=order.status, replayed=False)


def cancel_assisted_order(
    session: Session, *, actor_user_id: UUID, order_id: UUID
) -> OrderCancellationResult:
    """Cancel a cashier-created unpaid order in the actor's active context."""
    return cancel_student_order(
        session,
        user_id=actor_user_id,
        order_id=order_id,
        channel="assisted",
    )


def _receipt(order: Order, pickup_credential: str | None, *, replayed: bool) -> OrderCreationResult:
    return OrderCreationResult(
        id=str(order.id),
        public_code=order.public_code,
        status=order.status,
        payment_status=order.payment_status,
        total_cents=order.total_cents,
        reservation_expires_at=order.reservation_expires_at,
        pickup_credential=pickup_credential,
        replayed=replayed,
    )


def _existing_order(
    session: Session, *, tenant_id: UUID, user_id: UUID, idempotency_key: str
) -> Order | None:
    return session.scalar(
        select(Order).where(
            Order.tenant_id == tenant_id,
            Order.user_id == user_id,
            Order.idempotency_key == idempotency_key,
        )
    )


def _matches_order_request(
    session: Session,
    *,
    order: Order,
    establishment_id: UUID,
    channel: str,
    requested_lines: dict[tuple[UUID, UUID], int],
) -> bool:
    if order.establishment_id != establishment_id or order.channel != channel:
        return False
    stored_lines: dict[tuple[UUID, UUID], int] = {}
    rows = session.execute(
        select(OrderLine.batch_id, OrderLine.product_id, OrderLine.quantity).where(
            OrderLine.tenant_id == order.tenant_id,
            OrderLine.order_id == order.id,
        )
    ).all()
    for batch_id, product_id, quantity in rows:
        key = (batch_id, product_id)
        stored_lines[key] = stored_lines.get(key, 0) + quantity
    return stored_lines == requested_lines


def _create_order(
    session: Session,
    *,
    user_id: UUID,
    channel: str,
    establishment_id: UUID,
    lines: list[RequestedLine],
    idempotency_key: str,
) -> OrderCreationResult:
    if channel not in {"digital", "assisted"}:
        raise OrderConflict("El canal del pedido no es válido.")
    if not idempotency_key or len(idempotency_key) > 128:
        raise OrderConflict("La clave de idempotencia no es válida.")
    if not lines:
        raise OrderConflict("El pedido debe incluir al menos un producto.")

    now = datetime.now(UTC)
    grouped: dict[tuple[UUID, UUID], int] = {}
    for line in lines:
        if line.quantity <= 0:
            raise OrderConflict("La cantidad debe ser mayor que cero.")
        key = (line.batch_id, line.product_id)
        grouped[key] = grouped.get(key, 0) + line.quantity

    try:
        with session.begin():
            set_rls_context(session, user_id=user_id)
            establishment = session.scalar(
                select(Establishment).where(
                    Establishment.id == establishment_id,
                    Establishment.is_active.is_(True),
                )
            )
            if establishment is None:
                raise OrderNotAvailable

            tenant_id = establishment.tenant_id
            set_rls_context(
                session,
                user_id=user_id,
                tenant_id=tenant_id,
                establishment_id=establishment.id,
            )
            previous = _existing_order(
                session,
                tenant_id=tenant_id,
                user_id=user_id,
                idempotency_key=idempotency_key,
            )
            if previous is not None:
                if not _matches_order_request(
                    session,
                    order=previous,
                    establishment_id=establishment.id,
                    requested_lines=grouped,
                    channel=channel,
                ):
                    raise OrderConflict(
                        "La clave de idempotencia ya se usó con un pedido diferente."
                    )
                return _receipt(previous, None, replayed=True)

            expire_due_reservations(session, tenant_id=tenant_id, now=now)

            inventory: list[tuple[Product, BatchProduct, Batch, int]] = []
            total_cents = 0
            for (batch_id, product_id), quantity in grouped.items():
                row = session.execute(
                    select(Product, BatchProduct, Batch)
                    .join(
                        BatchProduct,
                        and_(
                            BatchProduct.tenant_id == Product.tenant_id,
                            BatchProduct.product_id == Product.id,
                        ),
                    )
                    .join(
                        Batch,
                        and_(
                            Batch.tenant_id == BatchProduct.tenant_id,
                            Batch.id == BatchProduct.batch_id,
                        ),
                    )
                    .where(
                        Product.tenant_id == tenant_id,
                        Product.id == product_id,
                        Product.establishment_id == establishment.id,
                        Product.is_active.is_(True),
                        Product.is_available.is_(True),
                        Batch.id == batch_id,
                        Batch.establishment_id == establishment.id,
                        Batch.is_active.is_(True),
                        Batch.starts_at <= now,
                        Batch.ends_at > now,
                    )
                ).first()
                if row is None:
                    raise OrderNotAvailable
                product, batch_product, batch = row
                if (
                    session.bind is not None
                    and session.bind.dialect.name == "sqlite"
                    and batch.max_orders is not None
                ):
                    active_batch_orders = session.scalar(
                        select(func.count(func.distinct(Reservation.id)))
                        .select_from(Reservation)
                        .join(
                            ReservationLine,
                            and_(
                                ReservationLine.tenant_id == Reservation.tenant_id,
                                ReservationLine.reservation_id == Reservation.id,
                            ),
                        )
                        .join(
                            Order,
                            and_(
                                Order.tenant_id == Reservation.tenant_id,
                                Order.id == Reservation.order_id,
                            ),
                        )
                        .where(
                            Reservation.tenant_id == tenant_id,
                            ReservationLine.batch_id == batch.id,
                            Reservation.status == "active",
                            Order.status.in_(
                                ("pending_payment", "enabled", "in_preparation", "ready")
                            ),
                        )
                    ) or 0
                    if active_batch_orders >= batch.max_orders:
                        raise StockUnavailable("La tanda alcanzó su cupo operativo.")
                try:
                    reserve_quantity(
                        available=batch_product.available_quantity,
                        requested=quantity,
                    )
                except ValueError as exc:
                    raise StockUnavailable("La disponibilidad solicitada ya no está vigente.") from exc
                total_cents += product.price_cents * quantity
                inventory.append((product, batch_product, batch, quantity))

            expires_at = now + timedelta(minutes=5)
            order = Order(
                id=uuid4(),
                tenant_id=tenant_id,
                establishment_id=establishment.id,
                user_id=user_id,
                channel=channel,
                status="pending_payment",
                payment_status="pending",
                public_code=secrets.token_hex(4).upper(),
                pickup_token_hash=None,
                idempotency_key=idempotency_key,
                total_cents=total_cents,
                reservation_expires_at=expires_at,
            )
            session.add(order)
            session.flush()

            reservation = Reservation(
                id=uuid4(),
                tenant_id=tenant_id,
                order_id=order.id,
                status="active",
                expires_at=expires_at,
            )
            session.add(reservation)
            session.flush()

            for product, _, batch, quantity in inventory:
                session.add(
                    OrderLine(
                        tenant_id=tenant_id,
                        order_id=order.id,
                        batch_id=batch.id,
                        product_id=product.id,
                        product_name_snapshot=product.name,
                        quantity=quantity,
                        unit_price_cents=product.price_cents,
                    )
                )
                session.add(
                    ReservationLine(
                        tenant_id=tenant_id,
                        reservation_id=reservation.id,
                        batch_id=batch.id,
                        product_id=product.id,
                        quantity=quantity,
                    )
                )

            session.flush()
            for product, batch_product, batch, quantity in inventory:
                if session.bind is not None and session.bind.dialect.name == "postgresql":
                    reserved = session.scalar(
                        text(
                            "SELECT public.unifood_reserve_batch_product_for_order("
                            ":order_id, :batch_id, :product_id, :quantity)"
                        ),
                        {
                            "order_id": order.id,
                            "batch_id": batch.id,
                            "product_id": product.id,
                            "quantity": quantity,
                        },
                    )
                    if not reserved:
                        raise StockUnavailable(
                            "La disponibilidad solicitada ya no está vigente."
                        )
                else:
                    result = session.execute(
                        update(BatchProduct)
                        .where(
                            BatchProduct.id == batch_product.id,
                            BatchProduct.tenant_id == tenant_id,
                            BatchProduct.available_quantity >= quantity,
                        )
                        .values(available_quantity=BatchProduct.available_quantity - quantity)
                    )
                    if result.rowcount != 1:
                        raise StockUnavailable(
                            "La disponibilidad solicitada ya no está vigente."
                        )
                    session.add(
                        InventoryMovement(
                            tenant_id=tenant_id,
                            batch_id=batch.id,
                            product_id=product.id,
                            order_id=order.id,
                            reservation_id=reservation.id,
                            movement_type="reservation",
                            quantity_delta=-quantity,
                            actor_user_id=user_id,
                            reason="order_created",
                        )
                    )

            session.add(
                OutboxEvent(
                    tenant_id=tenant_id,
                    event_type="order.created",
                    payload={"order_id": str(order.id), "status": order.status},
                )
            )
            session.add(
                AuditEvent(
                    tenant_id=tenant_id,
                    actor_user_id=user_id,
                    action="order.created",
                    entity_type="order",
                    entity_id=str(order.id),
                    details={"channel": channel, "total_cents": total_cents},
                )
            )
            session.flush()
            return _receipt(order, None, replayed=False)
    except IntegrityError as exc:
        session.rollback()
        try:
            with session.begin():
                set_rls_context(session, user_id=user_id)
                establishment = session.scalar(
                    select(Establishment).where(Establishment.id == establishment_id)
                )
                if establishment is not None:
                    set_rls_context(
                        session,
                        user_id=user_id,
                        tenant_id=establishment.tenant_id,
                        establishment_id=establishment.id,
                    )
                    previous = _existing_order(
                        session,
                        tenant_id=establishment.tenant_id,
                        user_id=user_id,
                        idempotency_key=idempotency_key,
                    )
                    if previous is not None:
                        if not _matches_order_request(
                            session,
                            order=previous,
                            establishment_id=establishment.id,
                            requested_lines=grouped,
                            channel=channel,
                        ):
                            raise OrderConflict(
                                "La clave de idempotencia ya se usó con un pedido diferente."
                            )
                        return _receipt(previous, None, replayed=True)
        except Exception:
            session.rollback()
        raise OrderConflict("No se pudo completar el pedido. Reintenta con la misma clave.") from exc


def create_student_order(
    session: Session,
    *,
    user_id: UUID,
    establishment_id: UUID,
    lines: list[RequestedLine],
    idempotency_key: str,
) -> OrderCreationResult:
    return _create_order(
        session,
        user_id=user_id,
        channel="digital",
        establishment_id=establishment_id,
        lines=lines,
        idempotency_key=idempotency_key,
    )


def create_assisted_order(
    session: Session,
    *,
    actor_user_id: UUID,
    establishment_id: UUID,
    lines: list[RequestedLine],
    idempotency_key: str,
) -> OrderCreationResult:
    """Create an assisted order through the same atomic inventory path as checkout."""
    return _create_order(
        session,
        user_id=actor_user_id,
        channel="assisted",
        establishment_id=establishment_id,
        lines=lines,
        idempotency_key=idempotency_key,
    )


def get_student_order(
    session: Session, *, user_id: UUID, order_id: UUID
) -> dict[str, object] | None:
    with session.begin():
        set_rls_context(session, user_id=user_id)
        order = session.scalar(
            select(Order).where(Order.id == order_id, Order.user_id == user_id)
        )
        if order is None:
            return None
        set_rls_context(
            session,
            user_id=user_id,
            tenant_id=order.tenant_id,
            establishment_id=order.establishment_id,
        )
        lines = session.scalars(
            select(OrderLine)
            .where(OrderLine.tenant_id == order.tenant_id, OrderLine.order_id == order.id)
            .order_by(OrderLine.id)
        ).all()
        return {
            "id": str(order.id),
            "public_code": order.public_code,
            "status": order.status,
            "payment_status": order.payment_status,
            "total_cents": order.total_cents,
            "reservation_expires_at": order.reservation_expires_at,
            "created_at": order.created_at,
            "lines": [
                {
                    "product_name": line.product_name_snapshot,
                    "quantity": line.quantity,
                    "unit_price_cents": line.unit_price_cents,
                    "line_total_cents": line.quantity * line.unit_price_cents,
                }
                for line in lines
            ],
        }


def issue_pickup_credential(
    session: Session,
    *,
    user_id: UUID,
    order_id: UUID,
    tenant_id: UUID | None = None,
    establishment_id: UUID | None = None,
) -> PickupCredentialResult:
    """Issue or rotate a private pickup token for its owner or authorized assisted-order staff."""
    if (tenant_id is None) != (establishment_id is None):
        raise OrderNotAvailable

    credential = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(credential.encode("utf-8")).hexdigest()
    expires_at: datetime
    with session.begin():
        if tenant_id is None:
            set_rls_context(session, user_id=user_id)
            order = session.scalar(
                select(Order).where(
                    Order.id == order_id,
                    Order.user_id == user_id,
                    Order.channel == "digital",
                )
            )
        else:
            set_rls_context(
                session,
                user_id=user_id,
                tenant_id=tenant_id,
                establishment_id=establishment_id,
            )
            order = session.scalar(
                select(Order).where(
                    Order.id == order_id,
                    Order.tenant_id == tenant_id,
                    Order.establishment_id == establishment_id,
                    Order.channel == "assisted",
                )
            )

        if order is None:
            raise OrderNotAvailable
        if (
            order.status != OrderStatus.READY.value
            or order.payment_status != PaymentStatus.CONFIRMED.value
            or order.delivered_at is not None
            or order.pickup_token_used_at is not None
        ):
            raise OrderConflict("El pedido debe estar listo y pagado para emitir su credencial de recojo.")

        is_postgresql = session.bind is not None and session.bind.dialect.name == "postgresql"
        if is_postgresql:
            expires_at = session.scalar(
                text(
                    "SELECT public.unifood_issue_pickup_credential(:order_id, :token_hash)"
                ),
                {"order_id": order_id, "token_hash": token_hash},
            )
            if expires_at is None:
                raise OrderConflict("El pedido cambió de estado; actualiza el seguimiento e inténtalo de nuevo.")
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            else:
                expires_at = expires_at.astimezone(UTC)
        else:
            now = datetime.now(UTC)
            expires_at = now + timedelta(minutes=30)
            order.pickup_token_hash = token_hash
            order.pickup_credential_expires_at = expires_at
            order.pickup_token_used_at = None
            order.updated_at = now
            session.flush()
            session.add(
                AuditEvent(
                    tenant_id=order.tenant_id,
                    actor_user_id=user_id,
                    action="pickup.credential_issued",
                    entity_type="order",
                    entity_id=str(order.id),
                    details={"expires_at": expires_at.isoformat()},
                )
            )
            session.add(
                OutboxEvent(
                    tenant_id=order.tenant_id,
                    event_type="pickup.credential_issued",
                    payload={
                        "order_id": str(order.id),
                        "public_code": order.public_code,
                        "expires_at": expires_at.isoformat(),
                    },
                )
            )

    import qrcode

    image = qrcode.make(credential, box_size=6, border=4)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    qr_data_url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    return PickupCredentialResult(
        credential=credential,
        qr_data_url=qr_data_url,
        expires_at=expires_at,
    )
