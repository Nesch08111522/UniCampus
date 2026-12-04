from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select

from unifood.persistence.models import (
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    Order,
    Product,
    Reservation,
    Tenant,
)


def test_expired_reservation_releases_stock_exactly_once_before_new_checkout(order_client) -> None:
    client, establishment_id, batch_id, product_a_id, _, _, test_session = order_client
    first = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-first-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 8}],
        },
    )
    assert first.status_code == 201
    first_order_id = UUID(first.json()["id"])
    expired_at = datetime.now(UTC) - timedelta(seconds=1)

    with test_session.begin() as db:
        order = db.get(Order, first_order_id)
        reservation = db.scalar(
            select(Reservation).where(Reservation.order_id == first_order_id)
        )
        assert order is not None and reservation is not None
        order.reservation_expires_at = expired_at
        reservation.expires_at = expired_at

    second = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-second-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 5}],
        },
    )
    assert second.status_code == 201, second.text

    third = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-third-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 1}],
        },
    )
    assert third.status_code == 201, third.text

    tracked_first = client.get(f"/api/v1/orders/{first_order_id}")
    assert tracked_first.status_code == 200
    assert tracked_first.json()["status"] == "expired"

    with test_session() as db:
        reservation = db.scalar(
            select(Reservation).where(Reservation.order_id == first_order_id)
        )
        inventory = db.scalar(
            select(BatchProduct).where(
                BatchProduct.batch_id == UUID(batch_id),
                BatchProduct.product_id == UUID(product_a_id),
            )
        )
        assert reservation is not None
        assert reservation.status == "released"
        assert reservation.released_at is not None
        assert inventory is not None
        assert inventory.available_quantity == 4


def test_checkout_expiration_does_not_modify_another_tenant(order_client) -> None:
    client, establishment_a, batch_a, product_a, _, _, test_session = order_client
    tenant_b_id = uuid4()
    campus_b_id = uuid4()
    establishment_b_id = uuid4()
    batch_b_id = uuid4()
    product_b_id = uuid4()
    tenant_b = Tenant(id=tenant_b_id, name="Segundo concesionario", status="active")
    campus_b = CampusSite(
        id=campus_b_id,
        code=f"C-{tenant_b_id.hex[:10]}",
        name="Campus segundo",
        is_active=True,
    )
    establishment_b = Establishment(
        id=establishment_b_id,
        tenant_id=tenant_b.id,
        site_id=campus_b.id,
        slug="cafeteria-segundo-tenant",
        name="Cafetería segundo tenant",
        is_active=True,
    )
    batch_b = Batch(
        id=batch_b_id,
        tenant_id=tenant_b.id,
        establishment_id=establishment_b.id,
        name="Tanda segundo tenant",
        starts_at=datetime.now(UTC) - timedelta(minutes=1),
        ends_at=datetime.now(UTC) + timedelta(hours=1),
        is_active=True,
    )
    product_b = Product(
        id=product_b_id,
        tenant_id=tenant_b.id,
        establishment_id=establishment_b.id,
        name="Producto segundo tenant",
        description="",
        price_cents=500,
        is_active=True,
    )
    with test_session.begin() as db:
        db.add_all([tenant_b, campus_b])
        db.flush()
        db.add(establishment_b)
        db.flush()
        db.add_all(
            [
                batch_b,
                product_b,
                BatchProduct(
                    tenant_id=tenant_b.id,
                    batch_id=batch_b.id,
                    product_id=product_b.id,
                    available_quantity=3,
                ),
            ]
        )

    tenant_b_order = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-tenant-b-001"},
        json={
            "establishment_id": str(establishment_b.id),
            "lines": [
                {
                    "product_id": str(product_b.id),
                    "batch_id": str(batch_b.id),
                    "quantity": 1,
                }
            ],
        },
    )
    assert tenant_b_order.status_code == 201
    tenant_b_order_id = UUID(tenant_b_order.json()["id"])
    expired_at = datetime.now(UTC) - timedelta(seconds=1)
    with test_session.begin() as db:
        order = db.get(Order, tenant_b_order_id)
        reservation = db.scalar(
            select(Reservation).where(Reservation.order_id == tenant_b_order_id)
        )
        assert order is not None and reservation is not None
        order.reservation_expires_at = expired_at
        reservation.expires_at = expired_at

    checkout_a = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-tenant-a-001"},
        json={
            "establishment_id": establishment_a,
            "lines": [{"product_id": product_a, "batch_id": batch_a, "quantity": 1}],
        },
    )
    assert checkout_a.status_code == 201
    assert client.get(f"/api/v1/orders/{tenant_b_order_id}").json()["status"] == "pending_payment"


def test_expiration_releases_only_unpaid_pending_reservations(order_client) -> None:
    client, establishment_id, batch_id, product_a_id, _, _, test_session = order_client
    expired_pending = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-unpaid-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 2}],
        },
    )
    assert expired_pending.status_code == 201
    expired_order_id = UUID(expired_pending.json()["id"])

    paid = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-paid-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 3}],
        },
    )
    assert paid.status_code == 201
    paid_order_id = UUID(paid.json()["id"])
    expired_at = datetime.now(UTC) - timedelta(seconds=1)

    with test_session.begin() as db:
        for order_id in (expired_order_id, paid_order_id):
            order = db.get(Order, order_id)
            reservation = db.scalar(
                select(Reservation).where(Reservation.order_id == order_id)
            )
            assert order is not None and reservation is not None
            order.reservation_expires_at = expired_at
            reservation.expires_at = expired_at
        paid_order = db.get(Order, paid_order_id)
        assert paid_order is not None
        paid_order.status = "enabled"
        paid_order.payment_status = "confirmed"

    next_order = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "reservation-expiration-after-paid-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 2}],
        },
    )
    assert next_order.status_code == 201, next_order.text

    assert client.get(f"/api/v1/orders/{expired_order_id}").json()["status"] == "expired"
    paid_snapshot = client.get(f"/api/v1/orders/{paid_order_id}").json()
    assert paid_snapshot["status"] == "enabled"
    assert paid_snapshot["payment_status"] == "confirmed"

    with test_session() as db:
        expired_reservation = db.scalar(
            select(Reservation).where(Reservation.order_id == expired_order_id)
        )
        paid_reservation = db.scalar(
            select(Reservation).where(Reservation.order_id == paid_order_id)
        )
        inventory = db.scalar(
            select(BatchProduct).where(
                BatchProduct.batch_id == UUID(batch_id),
                BatchProduct.product_id == UUID(product_a_id),
            )
        )
        assert expired_reservation is not None and expired_reservation.status == "released"
        assert paid_reservation is not None and paid_reservation.status == "active"
        assert inventory is not None and inventory.available_quantity == 5
