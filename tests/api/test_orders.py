

def test_customer_can_track_own_order_without_retrieving_pickup_credential(order_client) -> None:
    from uuid import uuid4

    client, establishment_id, batch_id, product_a_id, _, _, _ = order_client
    created = client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": "student-checkout-attempt-003"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_a_id, "batch_id": batch_id, "quantity": 1}],
        },
    )
    assert created.status_code == 201

    tracked = client.get(f"/api/v1/orders/{created.json()['id']}")
    assert tracked.status_code == 200
    assert tracked.json()["status"] == "pending_payment"
    assert "pickup_credential" not in tracked.json()
    assert "pickup_token_hash" not in tracked.json()

    unknown = client.get(f"/api/v1/orders/{uuid4()}")
    assert unknown.status_code == 404
