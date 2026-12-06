from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select

from unifood.persistence.models import BatchProduct, Membership, Order


def _grant_cashier_membership(order_client) -> None:
    _, establishment_id, _, _, _, user_id, test_session = order_client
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


def test_student_cannot_create_assisted_order(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, _, _ = order_client
    response = client.post(
        "/api/v1/orders/assisted",
        headers={
            "Idempotency-Key": "assisted-forbidden-student-001",
            "X-CSRF-Token": client.cookies.get("unifood_csrf", ""),
        },
        json={"lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": 1}]},
    )

    assert response.status_code == 403
    assert establishment_id not in response.text


def test_cashier_assisted_order_uses_authorized_context_and_shared_idempotency(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    _grant_cashier_membership(order_client)
    csrf_token = client.cookies.get("unifood_csrf")
    assert csrf_token
    payload = {"lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": 2}]}
    headers = {
        "Idempotency-Key": "assisted-checkout-cashier-001",
        "X-CSRF-Token": csrf_token,
    }

    created = client.post("/api/v1/orders/assisted", headers=headers, json=payload)
    replay = client.post("/api/v1/orders/assisted", headers=headers, json=payload)

    assert created.status_code == 201, created.text
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == created.json()["id"]
    assert replay.json()["replayed"] is True
    with test_session() as db:
        order = db.get(Order, UUID(created.json()["id"]))
        inventory = db.scalar(
            select(BatchProduct).where(
                BatchProduct.batch_id == UUID(batch_id),
                BatchProduct.product_id == UUID(product_id),
            )
        )
    assert order is not None
    assert order.channel == "assisted"
    assert order.user_id == UUID(user_id)
    assert order.establishment_id == UUID(establishment_id)
    assert inventory is not None and inventory.available_quantity == 8


def test_assisted_multi_product_shortage_rolls_back_atomically(order_client) -> None:
    client, _, batch_id, product_a_id, product_b_id, _, test_session = order_client
    _grant_cashier_membership(order_client)
    csrf_token = client.cookies.get("unifood_csrf")
    assert csrf_token
    response = client.post(
        "/api/v1/orders/assisted",
        headers={
            "Idempotency-Key": "assisted-atomic-shortage-001",
            "X-CSRF-Token": csrf_token,
        },
        json={
            "lines": [
                {"product_id": product_a_id, "batch_id": batch_id, "quantity": 2},
                {"product_id": product_b_id, "batch_id": batch_id, "quantity": 11},
            ]
        },
    )

    assert response.status_code == 409, response.text
    with test_session() as db:
        rows = db.scalars(
            select(BatchProduct).where(BatchProduct.batch_id == UUID(batch_id))
        ).all()
        assisted_orders = db.scalars(select(Order).where(Order.channel == "assisted")).all()
    assert {row.product_id: row.available_quantity for row in rows} == {
        UUID(product_a_id): 10,
        UUID(product_b_id): 10,
    }
    assert assisted_orders == []


def test_cashier_can_cancel_assisted_order_and_release_inventory(order_client) -> None:
    client, _, batch_id, product_id, _, _, test_session = order_client
    _grant_cashier_membership(order_client)
    csrf_token = client.cookies.get("unifood_csrf")
    headers = {
        "Idempotency-Key": "assisted-cancel-cashier-001",
        "X-CSRF-Token": csrf_token,
    }
    created = client.post(
        "/api/v1/orders/assisted",
        headers=headers,
        json={"lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": 2}]},
    )
    assert created.status_code == 201, created.text

    cancelled = client.post(
        f"/api/v1/dashboard/orders/{created.json()['id']}/cancel",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    with test_session() as db:
        order = db.get(Order, UUID(created.json()["id"]))
        inventory = db.scalar(
            select(BatchProduct).where(
                BatchProduct.batch_id == UUID(batch_id),
                BatchProduct.product_id == UUID(product_id),
            )
        )
    assert order is not None and order.status == "cancelled"
    assert inventory is not None and inventory.available_quantity == 10
