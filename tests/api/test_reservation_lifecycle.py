from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from unifood.persistence.models import BatchProduct, Base, InventoryMovement, Order, Reservation


def _order_payload(establishment_id: str, batch_id: str, product_id: str, quantity: int) -> dict:
    return {
        "establishment_id": establishment_id,
        "lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": quantity}],
    }


def test_checkout_rejects_missing_csrf_token(order_client) -> None:
    client, establishment_id, batch_id, product_a_id, _, _, _ = order_client
    response = client.post(
        "/api/v1/orders",
        headers={
            "Idempotency-Key": "checkout-csrf-required-001",
            "X-CSRF-Token": "",
        },
        json=_order_payload(establishment_id, batch_id, product_a_id, 1),
    )
    assert response.status_code == 403


def test_checkout_and_idempotent_replay_record_one_inventory_movement(order_client) -> None:
    client, establishment_id, batch_id, product_a_id, _, _, test_session = order_client
    payload = _order_payload(establishment_id, batch_id, product_a_id, 2)
    headers = {"Idempotency-Key": "ledger-idempotent-reservation-001"}

    created = client.post("/api/v1/orders", headers=headers, json=payload)
    replay = client.post("/api/v1/orders", headers=headers, json=payload)

    assert created.status_code == 201
    assert replay.status_code == 200
    assert replay.json()["id"] == created.json()["id"]
    assert "inventory_movements" in Base.metadata.tables
    with test_session() as db:
        movements = db.execute(
            select(InventoryMovement.movement_type, InventoryMovement.quantity_delta)
            .where(InventoryMovement.order_id == UUID(created.json()["id"]))
            .order_by(InventoryMovement.created_at)
        ).all()
    assert [(movement_type, quantity_delta) for movement_type, quantity_delta in movements] == [
        ("reservation", -2)
    ]


def test_customer_cancellation_releases_inventory_once_and_is_idempotent(order_client) -> None:
    client, establishment_id, batch_id, product_a_id, _, _, test_session = order_client
    created = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "cancel-reservation-order-001"},
        json=_order_payload(establishment_id, batch_id, product_a_id, 4),
    )
    assert created.status_code == 201
    order_id = UUID(created.json()["id"])
    csrf_token = client.cookies.get("unifood_csrf")
    assert csrf_token

    first = client.post(
        f"/api/v1/orders/{order_id}/cancel",
        headers={"X-CSRF-Token": csrf_token},
    )
    second = client.post(
        f"/api/v1/orders/{order_id}/cancel",
        headers={"X-CSRF-Token": csrf_token},
    )

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "cancelled"
    assert second.status_code == 200, second.text
    assert second.json()["replayed"] is True
    with test_session() as db:
        inventory = db.scalar(
            select(BatchProduct).where(
                BatchProduct.batch_id == UUID(batch_id),
                BatchProduct.product_id == UUID(product_a_id),
            )
        )
        reservation = db.scalar(select(Reservation).where(Reservation.order_id == order_id))
        order = db.get(Order, order_id)
        movements = db.execute(
            select(InventoryMovement.movement_type, InventoryMovement.quantity_delta)
            .where(InventoryMovement.order_id == order_id)
            .order_by(InventoryMovement.created_at)
        ).all()
    assert inventory is not None and inventory.available_quantity == 10
    assert reservation is not None and reservation.status == "released"
    assert order is not None and order.status == "cancelled"
    assert [(movement_type, quantity_delta) for movement_type, quantity_delta in movements] == [
        ("reservation", -4),
        ("release", 4),
    ]


def test_cancel_paid_order_is_rejected_by_domain_transition(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, _, test_session = order_client
    created = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "cancel-paid-order-domain-001"},
        json=_order_payload(establishment_id, batch_id, product_id, 1),
    )
    assert created.status_code == 201
    order_id = UUID(created.json()["id"])
    with test_session() as db:
        order = db.get(Order, order_id)
        assert order is not None
        order.status = "enabled"
        order.payment_status = "confirmed"
        db.commit()

    csrf_token = client.cookies.get("unifood_csrf")
    response = client.post(
        f"/api/v1/orders/{order_id}/cancel",
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Se requiere pago pendiente para cancelar el pedido."


def test_multi_product_shortage_rolls_back_every_stock_change(order_client) -> None:
    client, establishment_id, batch_id, product_a_id, product_b_id, _, test_session = order_client
    response = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "atomic-multi-product-order-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [
                {"product_id": product_a_id, "batch_id": batch_id, "quantity": 2},
                {"product_id": product_b_id, "batch_id": batch_id, "quantity": 11},
            ],
        },
    )

    assert response.status_code == 409
    with test_session() as db:
        products = db.scalars(
            select(BatchProduct)
            .where(BatchProduct.batch_id == UUID(batch_id))
            .order_by(BatchProduct.product_id)
        ).all()
        orders = db.scalars(select(Order)).all()
    assert {row.product_id: row.available_quantity for row in products} == {
        UUID(product_a_id): 10,
        UUID(product_b_id): 10,
    }
    assert orders == []
