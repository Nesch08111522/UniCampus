from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from unifood.persistence.models import Batch, BatchProduct, Product


def test_same_idempotency_key_cannot_replay_a_different_order_body(order_client) -> None:
    client, establishment_id, batch_id, product_a_id, _, _, _ = order_client
    key = "checkout-payload-mismatch-001"
    original_payload = {
        "establishment_id": establishment_id,
        "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 1}],
    }

    created = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": key},
        json=original_payload,
    )
    assert created.status_code == 201

    replay = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": key},
        json=original_payload,
    )
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True

    changed_payload = {
        "establishment_id": establishment_id,
        "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 2}],
    }
    conflict = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": key},
        json=changed_payload,
    )

    assert conflict.status_code == 409


def test_checkout_rejects_a_future_batch(order_client) -> None:
    client, establishment_id, _, product_a_id, _, _, test_session = order_client
    now = datetime.now(UTC)
    future_batch_id = uuid4()
    with test_session.begin() as db:
        product = db.get(Product, UUID(product_a_id))
        assert product is not None
        batch = Batch(
            id=future_batch_id,
            tenant_id=product.tenant_id,
            establishment_id=UUID(establishment_id),
            name="Tanda futura",
            starts_at=now + timedelta(hours=1),
            ends_at=now + timedelta(hours=2),
            is_active=True,
        )
        db.add(batch)
        db.flush()
        db.add(
            BatchProduct(
                tenant_id=product.tenant_id,
                batch_id=batch.id,
                product_id=product.id,
                available_quantity=3,
            )
        )

    response = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "future-batch-checkout-001"},
        json={
            "establishment_id": establishment_id,
            "lines": [
                {
                    "product_id": product_a_id,
                    "batch_id": str(future_batch_id),
                    "quantity": 1,
                }
            ],
        },
    )

    assert response.status_code == 404
