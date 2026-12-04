from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select

from unifood.persistence.models import BatchProduct, Establishment, Membership, Order, Product


def _grant_cashier(client_and_db) -> None:
    _, establishment_id, _, _, _, user_id, test_session = client_and_db
    with test_session.begin() as db:
        product = db.scalar(select(BatchProduct).limit(1))
        assert product is not None
        db.add(
            Membership(
                id=uuid4(),
                tenant_id=product.tenant_id,
                user_id=UUID(user_id),
                establishment_id=UUID(establishment_id),
                role="cashier",
                is_active=True,
            )
        )


def _create_assisted_order(client, batch_id: str, product_id: str):
    return client.post(
        "/api/v1/orders/assisted",
        headers={"Idempotency-Key": f"ops-{uuid4().hex}"},
        json={"lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": 2}]},
    )


def test_cashier_detail_preserves_order_snapshots_and_hides_private_credentials(order_client) -> None:
    client, _, batch_id, product_id, _, _, test_session = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text

    with test_session.begin() as db:
        product = db.get(Product, UUID(product_id))
        assert product is not None
        product.name = "Nombre comercial actualizado"
        product.price_cents = 9900

    detail = client.get(f"/api/v1/dashboard/orders/{created.json()['id']}")

    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["id"] == created.json()["id"]
    assert payload["channel"] == "assisted"
    assert payload["status"] == "pending_payment"
    assert payload["total_cents"] == 2500
    assert payload["lines"] == [
        {
            "product_id": product_id,
            "product_name": "Producto de prueba A",
            "quantity": 2,
            "unit_price_cents": 1250,
            "line_total_cents": 2500,
        }
    ]
    assert "pickup_credential" not in payload
    assert "pickup_token_hash" not in payload
    assert "idempotency_key" not in payload


def test_incident_rejects_blank_description_after_trimming(order_client) -> None:
    client, _, batch_id, product_id, _, _, _ = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text

    response = client.post(
        f"/api/v1/orders/{created.json()['id']}/incidents",
        json={"category": "other", "priority": "low", "description": "   "},
    )

    assert response.status_code == 422


def test_cashier_incident_is_persisted_with_audit_and_outbox(order_client) -> None:
    client, _, batch_id, product_id, _, user_id, test_session = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text

    response = client.post(
        f"/api/v1/orders/{created.json()['id']}/incidents",
        json={
            "category": "missing_item",
            "priority": "high",
            "description": "Falta un producto del pedido; revisar antes de la entrega.",
        },
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["order_id"] == created.json()["id"]
    assert payload["category"] == "missing_item"
    assert payload["priority"] == "high"
    assert payload["status"] == "open"
    from unifood.persistence.models import AuditEvent, OrderIncident, OutboxEvent

    with test_session() as db:
        incident = db.get(OrderIncident, UUID(payload["id"]))
        audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "order.incident_reported",
                AuditEvent.entity_id == created.json()["id"],
            )
        )
        event = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "order.incident_reported",
                OutboxEvent.payload["incident_id"].as_string() == payload["id"],
            )
        )
    assert incident is not None
    assert incident.reporter_user_id == UUID(user_id)
    assert audit is not None
    assert event is not None


def test_student_cannot_read_staff_order_details_or_create_staff_incidents(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, _, _ = order_client
    created = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": f"student-ops-{uuid4().hex}"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": 1}],
        },
    )
    assert created.status_code == 201, created.text

    detail = client.get(f"/api/v1/dashboard/orders/{created.json()['id']}")
    incident = client.post(
        f"/api/v1/orders/{created.json()['id']}/incidents",
        json={"category": "other", "priority": "low", "description": "Solicitud de prueba."},
    )

    assert detail.status_code == 403
    assert incident.status_code == 403


def test_cashier_cannot_read_or_report_incidents_for_another_establishment(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text
    foreign_order_id = uuid4()
    now = datetime.now(UTC)
    with test_session.begin() as db:
        current = db.get(Establishment, UUID(establishment_id))
        assert current is not None
        foreign_establishment = Establishment(
            id=uuid4(),
            tenant_id=current.tenant_id,
            site_id=current.site_id,
            slug=f"foreign-{uuid4().hex[:12]}",
            name="Otro establecimiento",
            is_active=True,
        )
        db.add(foreign_establishment)
        db.flush()
        db.add(
            Order(
                id=foreign_order_id,
                tenant_id=foreign_establishment.tenant_id,
                establishment_id=foreign_establishment.id,
                user_id=UUID(user_id),
                channel="assisted",
                status="pending_payment",
                payment_status="pending",
                public_code=uuid4().hex[:8].upper(),
                pickup_token_hash="f" * 64,
                idempotency_key=f"foreign-{uuid4().hex}",
                total_cents=500,
                reservation_expires_at=now + timedelta(minutes=5),
            )
        )

    detail = client.get(f"/api/v1/dashboard/orders/{foreign_order_id}")
    incident = client.post(
        f"/api/v1/orders/{foreign_order_id}/incidents",
        json={"category": "other", "priority": "low", "description": "No debe revelarse."},
    )

    assert detail.status_code == 404
    assert incident.status_code == 404


def test_cashier_can_reject_unverified_manual_payment_with_audited_reason(order_client) -> None:
    from unifood.persistence.models import AuditEvent, PaymentAttempt, OutboxEvent

    client, _, batch_id, product_id, _, user_id, test_session = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text

    response = client.post(
        f"/api/v1/dashboard/orders/{created.json()['id']}/payment/reject",
        json={
            "method": "cash",
            "amount_cents": 2500,
            "reason": "No se recibió efectivo al verificar la caja.",
        },
        headers={"X-CSRF-Token": client.cookies.get("unifood_csrf")},
    )

    assert response.status_code == 200, response.text
    assert response.json()["attempt_status"] == "rejected"
    with test_session() as db:
        attempt = db.scalar(
            select(PaymentAttempt).where(PaymentAttempt.order_id == UUID(created.json()["id"]))
        )
        rejection_audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "payment.manual_rejected",
                AuditEvent.entity_id == created.json()["id"],
            )
        )
        rejection_event = db.scalar(
            select(OutboxEvent).where(OutboxEvent.event_type == "order.payment_rejected")
        )
    assert attempt is not None and attempt.status == "rejected"
    assert attempt.recorded_by == UUID(user_id)
    assert attempt.rejection_reason == "No se recibió efectivo al verificar la caja."
    assert rejection_audit is not None
    assert rejection_event is not None


def test_payment_reported_after_reservation_expiry_is_reconciled_without_kitchen_enablement(order_client) -> None:
    from unifood.persistence.models import BatchProduct, Order, PaymentAttempt, Reservation

    client, _, batch_id, product_id, _, _, test_session = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    with test_session.begin() as db:
        reservation = db.scalar(select(Reservation).where(Reservation.order_id == order_id))
        assert reservation is not None
        reservation.expires_at = datetime.now(UTC) - timedelta(seconds=1)

    response = client.post(
        f"/api/v1/dashboard/orders/{order_id}/payment",
        json={"method": "cash", "amount_cents": 2500},
        headers={"X-CSRF-Token": client.cookies.get("unifood_csrf")},
    )

    assert response.status_code == 200, response.text
    assert response.json()["payment_status"] == "reconciliation"
    assert response.json()["status"] == "expired"
    with test_session() as db:
        order = db.get(Order, order_id)
        reservation = db.scalar(select(Reservation).where(Reservation.order_id == order_id))
        attempt = db.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order_id))
        inventory = db.scalar(
            select(BatchProduct).where(
                BatchProduct.batch_id == UUID(batch_id),
                BatchProduct.product_id == UUID(product_id),
            )
        )
    assert order is not None and order.status == "expired"
    assert order.payment_status == "reconciliation"
    assert reservation is not None and reservation.status == "released"
    assert attempt is not None and attempt.status == "reconciliation"
    assert inventory is not None and inventory.available_quantity == 10


def test_admin_reconciles_late_payment_as_manual_refund_without_enabling_order(order_client) -> None:
    from unifood.persistence.models import Membership, Order, PaymentAttempt, Reservation

    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    attempt_id = uuid4()
    with test_session.begin() as db:
        order = db.get(Order, order_id)
        reservation = db.scalar(select(Reservation).where(Reservation.order_id == order_id))
        membership = db.scalar(
            select(Membership).where(
                Membership.user_id == UUID(user_id),
                Membership.establishment_id == UUID(establishment_id),
                Membership.role == "cashier",
            )
        )
        assert order is not None and reservation is not None and membership is not None
        order.status = "expired"
        order.payment_status = "reconciliation"
        reservation.status = "released"
        reservation.released_at = datetime.now(UTC)
        membership.role = "establishment_admin"
        db.add(
            PaymentAttempt(
                id=attempt_id,
                tenant_id=order.tenant_id,
                order_id=order.id,
                amount_cents=2500,
                method="cash",
                status="reconciliation",
            )
        )

    response = client.post(
        f"/api/v1/dashboard/orders/{order_id}/payments/reconcile",
        json={
            "payment_attempt_id": str(attempt_id),
            "outcome": "refund_required",
            "reason": "Pago verificado después del vencimiento de la reserva.",
        },
        headers={"X-CSRF-Token": client.cookies.get("unifood_csrf")},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "expired"
    assert response.json()["payment_status"] == "refund_pending"
    from unifood.persistence.models import AuditEvent, OutboxEvent, RefundRequest

    with test_session() as db:
        order = db.get(Order, order_id)
        attempt = db.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order_id))
        refund = db.scalar(select(RefundRequest).where(RefundRequest.order_id == order_id))
        audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "payment.reconciliation_refund_required",
                AuditEvent.entity_id == str(order_id),
            )
        )
        event = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "payment.reconciliation_refund_required"
            )
        )
    assert order is not None and order.status == "expired"
    assert order.payment_status == "refund_pending"
    assert attempt is not None and attempt.status == "refund_pending"
    assert refund is not None and refund.status == "requested" and refund.amount_cents == 2500
    assert audit is not None and event is not None


def test_cashier_can_read_payment_history_and_request_manual_refund(order_client) -> None:
    from unifood.persistence.models import AuditEvent, Order, OutboxEvent, RefundRequest

    client, _, batch_id, product_id, _, user_id, test_session = order_client
    _grant_cashier(order_client)
    created = _create_assisted_order(client, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    csrf = {"X-CSRF-Token": client.cookies.get("unifood_csrf")}

    payment = client.post(
        f"/api/v1/dashboard/orders/{order_id}/payment",
        json={
            "method": "cash",
            "amount_cents": 2500,
            "external_reference": None,
        },
        headers=csrf,
    )
    assert payment.status_code == 200, payment.text

    history = client.get(f"/api/v1/dashboard/orders/{order_id}/payments")
    assert history.status_code == 200, history.text
    assert len(history.json()["attempts"]) == 1
    assert history.json()["attempts"][0]["status"] == "confirmed"
    assert history.json()["attempts"][0]["amount_cents"] == 2500

    refund = client.post(
        f"/api/v1/dashboard/orders/{order_id}/refund-requests",
        json={"reason": "El cliente solicita devolución antes de consumir el pedido."},
        headers=csrf,
    )
    assert refund.status_code == 201, refund.text
    assert refund.json()["status"] == "requested"
    with test_session() as db:
        order = db.get(Order, order_id)
        refund_request = db.get(RefundRequest, UUID(refund.json()["id"]))
        audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "payment.refund_requested",
                AuditEvent.entity_id == str(order_id),
            )
        )
        event = db.scalar(
            select(OutboxEvent).where(OutboxEvent.event_type == "payment.refund_requested")
        )
    assert order is not None and order.status == "enabled"
    assert order.payment_status == "refund_pending"
    assert refund_request is not None and refund_request.requested_by == UUID(user_id)
    assert refund_request.amount_cents == 2500
    assert audit is not None and event is not None
