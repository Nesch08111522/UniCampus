from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from unifood.persistence.models import BatchProduct, InventoryMovement, Order, Reservation
from unifood.processor.reservation_worker import run_expiration_cycle


def test_expiration_worker_releases_due_stock_without_checkout_and_only_once(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, _, test_session = order_client
    created = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "worker-expiration-cycle-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": 3}],
        },
    )
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    due_at = datetime.now(UTC) - timedelta(seconds=1)

    with test_session.begin() as db:
        order = db.get(Order, order_id)
        reservation = db.scalar(select(Reservation).where(Reservation.order_id == order_id))
        assert order is not None and reservation is not None
        order.reservation_expires_at = due_at
        reservation.expires_at = due_at

    assert run_expiration_cycle(test_session, batch_size=25, now=datetime.now(UTC)) == 1
    assert run_expiration_cycle(test_session, batch_size=25, now=datetime.now(UTC)) == 0

    with test_session() as db:
        order = db.get(Order, order_id)
        reservation = db.scalar(select(Reservation).where(Reservation.order_id == order_id))
        inventory = db.scalar(
            select(BatchProduct).where(
                BatchProduct.batch_id == UUID(batch_id),
                BatchProduct.product_id == UUID(product_id),
            )
        )
        movements = db.execute(
            select(InventoryMovement.movement_type, InventoryMovement.quantity_delta)
            .where(InventoryMovement.order_id == order_id)
        ).all()

    assert order is not None and order.status == "expired"
    assert reservation is not None and reservation.status == "released"
    assert inventory is not None and inventory.available_quantity == 10
    assert sorted(movements) == [("release", 3), ("reservation", -3)]


def test_expiration_worker_rejects_unsafe_batch_size(order_client) -> None:
    _, _, _, _, _, _, test_session = order_client

    with pytest.raises(ValueError, match="lote"):
        run_expiration_cycle(test_session, batch_size=0)
