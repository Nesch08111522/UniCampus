from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role as AccessRole, permissions_for_role
from unifood.persistence.models import (
    AuditEvent,
    Base,
    CampusSite,
    Establishment,
    Membership,
    Order,
    OutboxEvent,
    PaymentAttempt,
    Reservation,
    Tenant,
    User,
)
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.dashboard_service import (
    DashboardConflict,
    DashboardNotFound,
    advance_kitchen_order,
    confirm_manual_payment,
    get_dashboard_summary,
    validate_pickup,
)


@pytest.fixture
def operational_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    now = datetime.now(UTC)
    tenant_a = Tenant(id=uuid4(), name="Concesionario A", status="active")
    tenant_b = Tenant(id=uuid4(), name="Concesionario B", status="active")
    campus = CampusSite(id=uuid4(), code="CAMPUS", name="Campus", is_active=True)
    establishment_a = Establishment(
        id=uuid4(), tenant_id=tenant_a.id, site_id=campus.id, slug="local-a", name="Local A", is_active=True
    )
    establishment_b = Establishment(
        id=uuid4(), tenant_id=tenant_a.id, site_id=campus.id, slug="local-b", name="Local B", is_active=True
    )
    establishment_c = Establishment(
        id=uuid4(), tenant_id=tenant_b.id, site_id=campus.id, slug="local-c", name="Local C", is_active=True
    )
    cashier = User(id=uuid4(), email="caja@example.test", display_name="Caja", password_hash="hash", is_active=True)
    student = User(id=uuid4(), email="estudiante@example.test", display_name="Estudiante", password_hash="hash", is_active=True)
    other_student = User(id=uuid4(), email="otro@example.test", display_name="Otro", password_hash="hash", is_active=True)
    session.add_all([
        tenant_a, tenant_b, campus, establishment_a, establishment_b, establishment_c,
        cashier, student, other_student,
    ])
    session.commit()
    state = {
        "session": session,
        "now": now,
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "establishment_a": establishment_a,
        "establishment_b": establishment_b,
        "establishment_c": establishment_c,
        "cashier": cashier,
        "student": student,
        "other_student": other_student,
    }
    try:
        yield state
    finally:
        session.close()
        engine.dispose()


def principal_for(user: User, role: AccessRole, *, tenant_id=None, establishment_id=None):
    membership = None
    memberships = ()
    membership_roles = {}
    permissions = {}
    scopes = {}
    active_membership_id = None
    if role is not AccessRole.STUDENT:
        membership = Membership(
            id=uuid4(),
            tenant_id=tenant_id,
            user_id=user.id,
            establishment_id=establishment_id,
            role=role.value,
            is_active=True,
        )
        memberships = (membership,)
        active_membership_id = membership.id
        membership_roles[membership.id] = frozenset({role.value})
        permissions[membership.id] = permissions_for_role(role)
        scopes[membership.id] = (establishment_id,) if establishment_id else ()
    from unifood.persistence.models import SessionRecord

    session_record = SessionRecord(
        user_id=user.id,
        active_membership_id=active_membership_id,
        active_establishment_id=establishment_id,
    )
    return AuthenticatedPrincipal(
        user=user,
        session=session_record,
        memberships=memberships,
        membership_roles=membership_roles,
        permissions_by_membership=permissions,
        establishments_by_membership=scopes,
    )


def add_order(session: Session, *, tenant_id, establishment_id, user_id, now, status, payment_status="pending", token="pickup-secret") -> Order:
    order = Order(
        id=uuid4(),
        tenant_id=tenant_id,
        establishment_id=establishment_id,
        user_id=user_id,
        channel="digital",
        status=status,
        payment_status=payment_status,
        public_code=f"{uuid4().hex[:8].upper()}",
        pickup_token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        idempotency_key=uuid4().hex,
        total_cents=2450,
        reservation_expires_at=now + timedelta(minutes=5),
        created_at=now,
        updated_at=now,
    )
    session.add(order)
    session.flush()
    return order


def test_paid_order_can_start_kds_after_payment_deadline(operational_db, monkeypatch):
    from unifood.processor import dashboard_service
    from unifood.processor.order_service import expire_due_reservations
    from unifood.persistence.models import InventoryMovement

    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db, tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id, now=now, status="pending_payment",
    )
    reservation = Reservation(
        id=uuid4(), tenant_id=order.tenant_id, order_id=order.id,
        status="active", expires_at=now + timedelta(minutes=5),
    )
    db.add(reservation)
    db.commit()
    cashier = principal_for(
        operational_db["cashier"], AccessRole.CASHIER,
        tenant_id=order.tenant_id, establishment_id=order.establishment_id,
    )
    assert confirm_manual_payment(
        db, cashier, order.id, method="cash", amount_cents=2450,
    )["status"] == "enabled"

    later = now + timedelta(minutes=6)
    class LaterClock:
        @staticmethod
        def now(tz):
            return later

    monkeypatch.setattr(dashboard_service, "datetime", LaterClock)
    with db.begin():
        assert expire_due_reservations(db, tenant_id=order.tenant_id, now=later) == 0
    result = advance_kitchen_order(
        db, _kitchen_principal(operational_db), order.id, next_status="in_preparation",
    )
    assert result["status"] == "in_preparation"
    assert advance_kitchen_order(
        db, _kitchen_principal(operational_db), order.id, next_status="ready",
    )["status"] == "ready"
    assert reservation.status == "active"
    assert reservation.released_at is None
    assert db.scalar(select(InventoryMovement).where(
        InventoryMovement.order_id == order.id,
        InventoryMovement.movement_type == "release",
    )) is None


@pytest.mark.parametrize("reservation_status", ["released", None])
def test_paid_kds_still_requires_retained_reservation(operational_db, reservation_status):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db, tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id, now=now,
        status="enabled", payment_status="confirmed",
    )
    if reservation_status:
        db.add(Reservation(
            id=uuid4(), tenant_id=order.tenant_id, order_id=order.id,
            status=reservation_status, expires_at=now - timedelta(minutes=1),
        ))
    db.commit()
    with pytest.raises(DashboardConflict):
        advance_kitchen_order(
            db, _kitchen_principal(operational_db), order.id, next_status="in_preparation",
        )


@pytest.mark.parametrize("first_channel", ["digital", "assisted"])
def test_checkout_replay_requires_same_channel(operational_db, first_channel):
    from unifood.persistence.models import Batch, BatchProduct, Product, InventoryMovement
    from unifood.processor.order_service import (
        OrderConflict, RequestedLine, create_assisted_order, create_student_order,
    )

    db = operational_db["session"]
    now = operational_db["now"]
    tenant_id = operational_db["tenant_a"].id
    establishment_id = operational_db["establishment_a"].id
    user_id = operational_db["student"].id
    batch = Batch(
        id=uuid4(), tenant_id=tenant_id, establishment_id=establishment_id,
        name="Window", starts_at=now - timedelta(minutes=1),
        ends_at=now + timedelta(hours=1), is_active=True,
    )
    product = Product(
        id=uuid4(), tenant_id=tenant_id, establishment_id=establishment_id,
        name="Meal", description="", price_cents=100, is_active=True, is_available=True,
    )
    db.add_all([batch, product])
    db.flush()
    stock = BatchProduct(
        tenant_id=tenant_id, batch_id=batch.id, product_id=product.id, available_quantity=10,
    )
    db.add(stock)
    db.commit()
    lines = [RequestedLine(product_id=product.id, batch_id=batch.id, quantity=2)]

    def checkout(channel):
        kwargs = dict(establishment_id=establishment_id, lines=lines, idempotency_key="channel-test")
        if channel == "digital":
            return create_student_order(db, user_id=user_id, **kwargs)
        return create_assisted_order(db, actor_user_id=user_id, **kwargs)

    created = checkout(first_channel)
    replay = checkout(first_channel)
    assert replay.id == created.id and replay.replayed
    with pytest.raises(OrderConflict):
        checkout("assisted" if first_channel == "digital" else "digital")
    db.refresh(stock)
    assert stock.available_quantity == 8
    assert len(db.scalars(select(InventoryMovement)).all()) == 1


def test_student_dashboard_reads_only_orders_owned_by_current_user(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    mine = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="ready",
        payment_status="confirmed",
    )
    add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["other_student"].id,
        now=now,
        status="ready",
        payment_status="confirmed",
    )
    db.commit()

    result = get_dashboard_summary(
        db, principal_for(operational_db["student"], AccessRole.STUDENT)
    )

    assert [row["id"] for row in result["orders"]] == [str(mine.id)]
    assert result["metrics"]["ready_for_pickup"] == 1


def test_cashier_summary_is_scoped_to_the_selected_establishment(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    first = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="pending_payment",
    )
    add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_b"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="pending_payment",
    )
    add_order(
        db,
        tenant_id=operational_db["tenant_b"].id,
        establishment_id=operational_db["establishment_c"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="pending_payment",
    )
    db.commit()

    result = get_dashboard_summary(
        db,
        principal_for(
            operational_db["cashier"],
            AccessRole.CASHIER,
            tenant_id=operational_db["tenant_a"].id,
            establishment_id=operational_db["establishment_a"].id,
        ),
    )

    assert [row["id"] for row in result["orders"]] == [str(first.id)]
    assert result["metrics"]["payments_due"] == 1


def test_cashier_cannot_confirm_payment_outside_selected_establishment(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    foreign_order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_b"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="pending_payment",
    )
    db.add(Reservation(
        id=uuid4(), tenant_id=foreign_order.tenant_id, order_id=foreign_order.id,
        status="active", expires_at=now + timedelta(minutes=5),
    ))
    db.commit()
    principal = principal_for(
        operational_db["cashier"], AccessRole.CASHIER,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
    )

    with pytest.raises(DashboardNotFound):
        confirm_manual_payment(db, principal, foreign_order.id, method="cash")


def test_cashier_cannot_confirm_payment_after_reservation_expiry(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="pending_payment",
    )
    db.add(Reservation(
        id=uuid4(), tenant_id=order.tenant_id, order_id=order.id,
        status="active", expires_at=now - timedelta(seconds=1),
    ))
    db.commit()
    principal = principal_for(
        operational_db["cashier"], AccessRole.CASHIER,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
    )

    with pytest.raises(DashboardConflict, match="reserva vigente"):
        confirm_manual_payment(db, principal, order.id, method="cash")

    assert db.get(Order, order.id).payment_status == "pending"
    assert db.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order.id)) is None
    assert db.scalar(select(AuditEvent).where(AuditEvent.entity_id == str(order.id))) is None
    assert db.scalar(select(OutboxEvent).where(OutboxEvent.event_type == "order.payment_confirmed")) is None


def test_inconsistent_manual_payment_amount_is_rejected_and_audited(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="pending_payment",
    )
    db.add(Reservation(
        id=uuid4(), tenant_id=order.tenant_id, order_id=order.id,
        status="active", expires_at=now + timedelta(minutes=5),
    ))
    db.commit()
    principal = principal_for(
        operational_db["cashier"], AccessRole.CASHIER,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
    )

    with pytest.raises(DashboardConflict, match="importe"):
        confirm_manual_payment(
            db, principal, order.id, method="cash", amount_cents=2400
        )

    attempt = db.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order.id))
    assert attempt is not None and attempt.status == "rejected"
    assert attempt.amount_cents == 2400
    assert attempt.recorded_by == principal.user.id
    assert "importe" in attempt.rejection_reason
    assert db.get(Order, order.id).payment_status == "pending"
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "payment.manual_rejected",
            AuditEvent.entity_id == str(order.id),
        )
    ) is not None


def test_cashier_confirmation_records_manual_payment_audit_and_outbox(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="pending_payment",
    )
    db.add(Reservation(
        id=uuid4(), tenant_id=order.tenant_id, order_id=order.id,
        status="active", expires_at=now + timedelta(minutes=5),
    ))
    db.commit()
    principal = principal_for(
        operational_db["cashier"], AccessRole.CASHIER,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
    )

    result = confirm_manual_payment(
        db, principal, order.id, method="cash", amount_cents=2450
    )
    replay = confirm_manual_payment(
        db, principal, order.id, method="cash", amount_cents=2450
    )

    refreshed = db.get(Order, order.id)
    assert result["status"] == "enabled"
    assert replay["replayed"] is True
    assert refreshed.payment_status == "confirmed"
    attempts = db.scalars(select(PaymentAttempt).where(PaymentAttempt.order_id == order.id)).all()
    assert len(attempts) == 1
    assert attempts[0].confirmed_by == principal.user.id
    assert attempts[0].recorded_by == principal.user.id
    assert db.scalar(select(AuditEvent).where(AuditEvent.entity_id == str(order.id))) is not None
    assert db.scalar(select(OutboxEvent).where(OutboxEvent.event_type == "order.payment_confirmed")) is not None


def test_kitchen_advances_only_authorized_valid_order_state(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="enabled",
        payment_status="confirmed",
    )
    db.add(Reservation(
        id=uuid4(), tenant_id=order.tenant_id, order_id=order.id,
        status="active", expires_at=now + timedelta(minutes=5),
    ))
    db.commit()
    principal = principal_for(
        operational_db["cashier"], AccessRole.KITCHEN,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
    )

    result = advance_kitchen_order(db, principal, order.id, next_status="in_preparation")

    assert result["status"] == "in_preparation"
    assert db.get(Order, order.id).status == "in_preparation"


def _kitchen_principal(operational_db):
    return principal_for(
        operational_db["cashier"],
        AccessRole.KITCHEN,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
    )


def test_kitchen_dashboard_excludes_unpaid_and_foreign_establishment_orders(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    paid = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="enabled",
        payment_status="confirmed",
    )
    add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="enabled",
        payment_status="pending",
    )
    add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_b"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="enabled",
        payment_status="confirmed",
    )
    db.commit()

    result = get_dashboard_summary(db, _kitchen_principal(operational_db))

    assert [row["id"] for row in result["orders"]] == [str(paid.id)]
    assert result["metrics"]["new_orders"] == 1


def test_kitchen_dashboard_uses_fifo_order_for_paid_tickets(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    older = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now - timedelta(minutes=20),
        status="enabled",
        payment_status="confirmed",
    )
    newer = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now - timedelta(minutes=2),
        status="enabled",
        payment_status="confirmed",
    )
    db.commit()

    result = get_dashboard_summary(db, _kitchen_principal(operational_db))

    assert [row["id"] for row in result["orders"]] == [str(older.id), str(newer.id)]


def test_kitchen_dashboard_does_not_expose_payment_or_price_fields(operational_db):
    db = operational_db["session"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=operational_db["now"],
        status="enabled",
        payment_status="confirmed",
    )
    db.commit()

    result = get_dashboard_summary(db, _kitchen_principal(operational_db))
    ticket = next(row for row in result["orders"] if row["id"] == str(order.id))

    assert "total_cents" not in ticket
    assert "payment_status" not in ticket
    assert all("unit_price_cents" not in line for line in ticket["lines"])


def test_kitchen_ticket_shows_batch_wait_and_open_incident(operational_db):
    from unifood.persistence.models import Batch, BatchProduct, OrderLine, Product
    from unifood.processor.dashboard_service import report_order_incident

    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now - timedelta(minutes=3),
        status="enabled",
        payment_status="confirmed",
    )
    batch = Batch(
        id=uuid4(),
        tenant_id=order.tenant_id,
        establishment_id=order.establishment_id,
        name="Tanda del almuerzo",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=1),
        is_active=True,
    )
    product = Product(
        id=uuid4(),
        tenant_id=order.tenant_id,
        establishment_id=order.establishment_id,
        name="Sopa de quinua",
        description="",
        price_cents=900,
        is_active=True,
        is_available=True,
    )
    db.add_all([batch, product])
    db.flush()
    db.add(BatchProduct(
        tenant_id=order.tenant_id,
        batch_id=batch.id,
        product_id=product.id,
        available_quantity=8,
    ))
    db.flush()
    db.add(OrderLine(
        id=uuid4(),
        tenant_id=order.tenant_id,
        order_id=order.id,
        batch_id=batch.id,
        product_id=product.id,
        product_name_snapshot=product.name,
        quantity=2,
        unit_price_cents=900,
    ))
    db.commit()

    report_order_incident(
        db,
        _kitchen_principal(operational_db),
        order.id,
        category="product_quality",
        priority="high",
        description="Revisar temperatura de la sopa.",
    )
    result = get_dashboard_summary(db, _kitchen_principal(operational_db))
    ticket = next(row for row in result["orders"] if row["id"] == str(order.id))

    assert ticket["lines"] == [{
        "product_name": "Sopa de quinua",
        "quantity": 2,
        "batch_name": "Tanda del almuerzo",
    }]
    assert ticket["waiting_seconds"] >= 120
    assert ticket["incidents"][0]["category"] == "product_quality"
    assert ticket["incidents"][0]["priority"] == "high"


def test_kitchen_transition_persists_preparation_and_ready_timestamps(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="enabled",
        payment_status="confirmed",
    )
    db.add(Reservation(
        id=uuid4(),
        tenant_id=order.tenant_id,
        order_id=order.id,
        status="active",
        expires_at=now + timedelta(minutes=5),
    ))
    db.commit()

    assert {"preparation_started_at", "ready_at"}.issubset(Order.__table__.columns.keys())

    started = advance_kitchen_order(
        db, _kitchen_principal(operational_db), order.id, next_status="in_preparation"
    )
    ready = advance_kitchen_order(
        db, _kitchen_principal(operational_db), order.id, next_status="ready"
    )
    db.refresh(order)

    assert started["preparation_started_at"] is not None
    assert ready["ready_at"] is not None
    assert order.preparation_started_at <= order.ready_at


def test_kitchen_cannot_mark_order_ready_after_payment_is_reversed(operational_db):
    db = operational_db["session"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=operational_db["now"],
        status="in_preparation",
        payment_status="reconciliation",
    )
    db.commit()

    with pytest.raises(DashboardConflict):
        advance_kitchen_order(
            db, _kitchen_principal(operational_db), order.id, next_status="ready"
        )

    assert db.get(Order, order.id).status == "in_preparation"


def test_kitchen_cannot_skip_preparation_and_mark_new_ticket_ready(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="enabled",
        payment_status="confirmed",
    )
    db.commit()

    with pytest.raises(DashboardConflict):
        advance_kitchen_order(
            db, _kitchen_principal(operational_db), order.id, next_status="ready"
        )

    assert db.get(Order, order.id).status == "enabled"


def test_kitchen_cannot_read_financial_operational_order_details(operational_db):
    from unifood.processor.dashboard_service import (
        DashboardAuthorizationError,
        get_operational_order_details,
    )

    db = operational_db["session"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=operational_db["now"],
        status="enabled",
        payment_status="confirmed",
    )
    db.commit()

    with pytest.raises(DashboardAuthorizationError):
        get_operational_order_details(db, _kitchen_principal(operational_db), order.id)


def test_delivery_credential_is_validated_once_and_never_returned(operational_db):
    db = operational_db["session"]
    now = operational_db["now"]
    order = add_order(
        db,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
        user_id=operational_db["student"].id,
        now=now,
        status="ready",
        payment_status="confirmed",
    )
    order.pickup_credential_expires_at = datetime.now(UTC) + timedelta(minutes=5)
    order.pickup_token_used_at = None
    db.commit()
    principal = principal_for(
        operational_db["cashier"], AccessRole.DELIVERY,
        tenant_id=operational_db["tenant_a"].id,
        establishment_id=operational_db["establishment_a"].id,
    )

    result = validate_pickup(db, principal, order.id, credential="pickup-secret")

    assert result["status"] == "delivered"
    assert "credential" not in result
    assert db.get(Order, order.id).delivered_at is not None
    with pytest.raises(DashboardConflict):
        validate_pickup(db, principal, order.id, credential="pickup-secret")
