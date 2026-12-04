from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from PIL import Image
from sqlalchemy import select

from unifood.logic_rules.access_rules import Role, permissions_for_role
from unifood.persistence.database import digest_session_token
from unifood.persistence.models import AuditEvent, Establishment, Membership, Order, SessionRecord, User
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.dashboard_service import (
    DashboardConflict,
    DashboardNotFound,
    validate_pickup,
)


def _create_student_order(client, establishment_id: str, batch_id: str, product_id: str):
    return client.post(
        "/api/v1/orders",
        headers={"Idempotency-Key": f"pickup-{uuid4().hex}"},
        json={
            "establishment_id": establishment_id,
            "lines": [{"product_id": product_id, "batch_id": batch_id, "quantity": 1}],
        },
    )


def _issue_pickup_credential(client, order_id: UUID):
    return client.post(
        f"/api/v1/orders/{order_id}/pickup-credential",
        headers={"X-CSRF-Token": client.cookies.get("unifood_csrf")},
    )


def _mark_ready(test_session, order_id: UUID, *, payment_status: str = "confirmed") -> None:
    now = datetime.now(UTC)
    with test_session.begin() as db:
        order = db.get(Order, order_id)
        assert order is not None
        order.status = "ready"
        order.payment_status = payment_status
        order.ready_at = now


def _delivery_principal(test_session, user_id: UUID, establishment_id: UUID):
    with test_session() as db:
        user = db.get(User, user_id)
        establishment = db.get(Establishment, establishment_id)
    assert user is not None and establishment is not None
    membership_id = uuid4()
    membership = Membership(
        id=membership_id,
        tenant_id=establishment.tenant_id,
        user_id=user_id,
        establishment_id=establishment_id,
        role=Role.DELIVERY.value,
        is_active=True,
    )
    principal_session = SessionRecord(
        id=uuid4(),
        user_id=user_id,
        active_membership_id=membership_id,
        active_establishment_id=establishment_id,
        token_hash=digest_session_token(f"delivery-session-{uuid4().hex}"),
        csrf_token_hash=digest_session_token(f"delivery-csrf-{uuid4().hex}"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    return AuthenticatedPrincipal(
        user=user,
        session=principal_session,
        memberships=(membership,),
        membership_roles={membership_id: frozenset({Role.DELIVERY.value})},
        permissions_by_membership={membership_id: permissions_for_role(Role.DELIVERY)},
        establishments_by_membership={membership_id: (establishment_id,)},
    )


def test_student_can_issue_private_qr_only_after_order_is_ready(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    assert created.json()["pickup_credential"] is None
    assert created.json()["public_code"]

    pending = _issue_pickup_credential(client, order_id)
    assert pending.status_code == 409, pending.text

    _mark_ready(test_session, order_id)
    missing_csrf = client.post(
        f"/api/v1/orders/{order_id}/pickup-credential",
        headers={"X-CSRF-Token": ""},
    )
    assert missing_csrf.status_code == 403

    issued = _issue_pickup_credential(client, order_id)
    assert issued.status_code == 200, issued.text
    payload = issued.json()
    credential = payload["credential"]
    assert len(credential) >= 40
    assert credential != created.json()["public_code"]
    assert payload["qr_data_url"].startswith("data:image/png;base64,")
    image_bytes = base64.b64decode(payload["qr_data_url"].split(",", 1)[1], validate=True)
    with Image.open(BytesIO(image_bytes)) as qr_image:
        assert qr_image.format == "PNG"
        assert qr_image.width == qr_image.height
    assert datetime.fromisoformat(payload["expires_at"]) > datetime.now(UTC)

    with test_session() as db:
        order = db.get(Order, order_id)
        audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "pickup.credential_issued",
                AuditEvent.entity_id == str(order_id),
            )
        )
    assert order is not None
    assert order.pickup_token_hash == hashlib.sha256(credential.encode()).hexdigest()
    assert order.pickup_credential_expires_at is not None
    assert order.pickup_token_used_at is None
    assert audit is not None and audit.actor_user_id == UUID(user_id)
    assert credential not in str(audit.details)
    tracked = client.get(f"/api/v1/orders/{order_id}")
    assert tracked.status_code == 200
    assert "pickup_credential" not in tracked.json()
    assert "pickup_token_hash" not in tracked.json()


def test_expired_pickup_credential_is_rejected_then_can_be_rotated(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    _mark_ready(test_session, order_id)
    issued = _issue_pickup_credential(client, order_id)
    assert issued.status_code == 200, issued.text
    expired_credential = issued.json()["credential"]

    with test_session.begin() as db:
        order = db.get(Order, order_id)
        assert order is not None
        order.pickup_credential_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    principal = _delivery_principal(test_session, UUID(user_id), UUID(establishment_id))

    with test_session() as db, pytest.raises(DashboardConflict, match="credencial"):
        validate_pickup(db, principal, order_id, credential=expired_credential)

    with test_session() as db:
        order = db.get(Order, order_id)
    assert order is not None and order.status == "ready" and order.delivered_at is None
    assert order.pickup_token_used_at is None

    rotated = _issue_pickup_credential(client, order_id)
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["credential"] != expired_credential
    assert datetime.fromisoformat(rotated.json()["expires_at"]) > datetime.now(UTC)


def test_delivery_consumes_credential_and_audits_the_authorized_operator(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    _mark_ready(test_session, order_id)
    issued = _issue_pickup_credential(client, order_id)
    assert issued.status_code == 200, issued.text
    credential = issued.json()["credential"]
    principal = _delivery_principal(test_session, UUID(user_id), UUID(establishment_id))

    with test_session() as db:
        result = validate_pickup(db, principal, order_id, credential=credential)
    assert result["status"] == "delivered"

    with test_session() as db:
        order = db.get(Order, order_id)
        audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "pickup.credential_validated",
                AuditEvent.entity_id == str(order_id),
            )
        )
    assert order is not None and order.pickup_token_used_at is not None
    assert audit is not None and audit.actor_user_id == UUID(user_id)
    assert credential not in str(audit.details)

    with test_session() as db, pytest.raises(DashboardConflict):
        validate_pickup(db, principal, order_id, credential=credential)


def test_invalid_pickup_credential_does_not_deliver_or_consume(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    _mark_ready(test_session, order_id)
    issued = _issue_pickup_credential(client, order_id)
    assert issued.status_code == 200, issued.text
    principal = _delivery_principal(test_session, UUID(user_id), UUID(establishment_id))

    with test_session() as db, pytest.raises(DashboardConflict, match="credencial"):
        validate_pickup(db, principal, order_id, credential="credencial-incorrecta")

    with test_session() as db:
        order = db.get(Order, order_id)
    assert order is not None and order.status == "ready"
    assert order.delivered_at is None and order.pickup_token_used_at is None


def test_delivery_cannot_validate_order_from_another_establishment(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    with test_session.begin() as db:
        original = db.get(Establishment, UUID(establishment_id))
        assert original is not None
        foreign = Establishment(
            id=uuid4(),
            tenant_id=original.tenant_id,
            site_id=original.site_id,
            slug=f"otra-sede-{uuid4().hex[:12]}",
            name="Otro establecimiento",
            is_active=True,
        )
        db.add(foreign)
    principal = _delivery_principal(test_session, UUID(user_id), foreign.id)

    with test_session() as db, pytest.raises(DashboardNotFound):
        validate_pickup(db, principal, order_id, credential="x" * 43)


def test_student_role_cannot_validate_delivery_even_with_a_credential(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, _, _ = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    response = client.post(
        f"/api/v1/dashboard/orders/{created.json()['id']}/delivery",
        json={"credential": "x" * 43},
    )
    assert response.status_code == 403


def test_another_student_cannot_issue_qr_for_order_they_do_not_own(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, _, test_session = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    _mark_ready(test_session, order_id)
    owner_issued = _issue_pickup_credential(client, order_id)
    assert owner_issued.status_code == 200, owner_issued.text

    other_email = f"other-{uuid4().hex[:10]}@campus.edu"
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": other_email,
            "display_name": "Otra estudiante",
            "password": "OtraClaveLarga#2026",
        },
    )
    assert registration.status_code == 201, registration.text
    login = client.post(
        "/api/v1/auth/login",
        json={"email": other_email, "password": "OtraClaveLarga#2026"},
    )
    assert login.status_code == 200, login.text
    client.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})

    response = _issue_pickup_credential(client, order_id)
    assert response.status_code == 404


def test_unpaid_ready_order_cannot_issue_or_validate_pickup_credential(order_client) -> None:
    client, establishment_id, batch_id, product_id, _, user_id, test_session = order_client
    created = _create_student_order(client, establishment_id, batch_id, product_id)
    assert created.status_code == 201, created.text
    order_id = UUID(created.json()["id"])
    _mark_ready(test_session, order_id, payment_status="pending")
    response = _issue_pickup_credential(client, order_id)
    assert response.status_code == 409

    credential = f"private-pickup-{uuid4().hex}"
    with test_session.begin() as db:
        order = db.get(Order, order_id)
        assert order is not None
        order.pickup_token_hash = hashlib.sha256(credential.encode()).hexdigest()
        order.pickup_credential_expires_at = datetime.now(UTC) + timedelta(minutes=5)
    principal = _delivery_principal(test_session, UUID(user_id), UUID(establishment_id))
    with test_session() as db, pytest.raises(DashboardConflict, match="pago confirmado"):
        validate_pickup(db, principal, order_id, credential=credential)
    with test_session() as db:
        order = db.get(Order, order_id)
    assert order is not None and order.status == "ready" and order.delivered_at is None
