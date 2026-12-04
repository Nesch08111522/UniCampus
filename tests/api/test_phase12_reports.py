from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, select

from unifood.persistence.models import (
    AuditEvent,
    Batch,
    BatchProduct,
    Establishment,
    Membership,
    Order,
    OrderIncident,
    OrderLine,
    Permission,
    Product,
    Role as RoleRecord,
    RolePermission,
    SaasAdminGrant,
    Tenant,
)


@pytest.fixture()
def report_admin(order_client):
    client, establishment_id, batch_id, product_a_id, product_b_id, user_id, test_session = order_client
    now = datetime.now(UTC)
    with test_session.begin() as db:
        establishment_a = db.get(Establishment, UUID(establishment_id))
        batch_a = db.get(Batch, UUID(batch_id))
        product_a = db.get(Product, UUID(product_a_id))
        assert establishment_a is not None and batch_a is not None and product_a is not None
        tenant_a_id = establishment_a.tenant_id
        site_id = establishment_a.site_id
        batch_a.starts_at = now - timedelta(hours=2)
        batch_a.ends_at = now - timedelta(minutes=5)
        stock_a = db.scalar(
            select(BatchProduct).where(
                BatchProduct.tenant_id == tenant_a_id,
                BatchProduct.batch_id == batch_a.id,
                BatchProduct.product_id == product_a.id,
            )
        )
        assert stock_a is not None
        stock_a.available_quantity = 7

        tenant_b = Tenant(id=uuid4(), name="Concesionario privado B", status="active")
        establishment_b = Establishment(
            id=uuid4(), tenant_id=tenant_b.id, site_id=site_id,
            slug=f"local-b-{uuid4().hex[:8]}", name="Local privado B", is_active=True,
        )
        batch_b = Batch(
            id=uuid4(), tenant_id=tenant_b.id, establishment_id=establishment_b.id,
            name="Tanda privada B", starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1), is_active=True,
        )
        product_b = Product(
            id=uuid4(), tenant_id=tenant_b.id, establishment_id=establishment_b.id,
            name="Producto privado B", description="", price_cents=9900,
            is_active=True, is_available=True,
        )
        db.add_all([tenant_b, establishment_b, batch_b, product_b])
        db.flush()
        db.add(BatchProduct(
            tenant_id=tenant_b.id, batch_id=batch_b.id,
            product_id=product_b.id, available_quantity=4,
        ))

        order_a = Order(
            id=uuid4(), tenant_id=tenant_a_id, establishment_id=establishment_a.id,
            user_id=UUID(user_id), channel="digital", status="delivered",
            payment_status="confirmed", public_code="SALE-A-01", idempotency_key=uuid4().hex,
            total_cents=2500, reservation_expires_at=now - timedelta(minutes=1),
            created_at=now - timedelta(hours=2), updated_at=now,
            preparation_started_at=now - timedelta(hours=1, minutes=30),
            ready_at=now - timedelta(hours=1), delivered_at=now - timedelta(minutes=30),
        )
        cancelled_a = Order(
            id=uuid4(), tenant_id=tenant_a_id, establishment_id=establishment_a.id,
            user_id=UUID(user_id), channel="digital", status="cancelled",
            payment_status="pending", public_code="CANCEL-A-01", idempotency_key=uuid4().hex,
            total_cents=1250, reservation_expires_at=now - timedelta(minutes=1),
            created_at=now - timedelta(hours=1), updated_at=now,
        )
        order_b = Order(
            id=uuid4(), tenant_id=tenant_b.id, establishment_id=establishment_b.id,
            user_id=UUID(user_id), channel="digital", status="delivered",
            payment_status="confirmed", public_code="PRIVATE-B-01", idempotency_key=uuid4().hex,
            total_cents=9900, reservation_expires_at=now - timedelta(minutes=1),
            created_at=now - timedelta(hours=2), updated_at=now,
        )
        db.add_all([order_a, cancelled_a, order_b])
        db.flush()
        db.add_all([
            OrderLine(
                id=uuid4(), tenant_id=tenant_a_id, order_id=order_a.id,
                batch_id=batch_a.id, product_id=product_a.id,
                product_name_snapshot="Producto de prueba A", quantity=2,
                unit_price_cents=1250,
            ),
            OrderLine(
                id=uuid4(), tenant_id=tenant_a_id, order_id=cancelled_a.id,
                batch_id=batch_a.id, product_id=product_a.id,
                product_name_snapshot="Producto de prueba A", quantity=1,
                unit_price_cents=1250,
            ),
            OrderLine(
                id=uuid4(), tenant_id=tenant_b.id, order_id=order_b.id,
                batch_id=batch_b.id, product_id=product_b.id,
                product_name_snapshot="Producto privado B", quantity=1,
                unit_price_cents=9900,
            ),
        ])
        db.add(Membership(
            id=uuid4(), tenant_id=tenant_a_id, user_id=UUID(user_id),
            establishment_id=None, role="tenant_admin", is_active=True,
        ))

    local_today = datetime.now(ZoneInfo("America/Lima")).date().isoformat()
    return {
        "client": client,
        "test_session": test_session,
        "tenant_id": tenant_a_id,
        "user_id": UUID(user_id),
        "establishment_id": UUID(establishment_id),
        "product_id": UUID(product_a_id),
        "today": local_today,
    }


@pytest.fixture()
def saas_metrics_admin(report_admin):
    user_id = report_admin["user_id"]
    with report_admin["test_session"].begin() as db:
        role = RoleRecord(
            id=uuid4(), code="saas_admin", name="Administrador SaaS", scope="platform"
        )
        permission = Permission(
            id=uuid4(), code="metrics:read", description="Lectura de indicadores globales"
        )
        db.add_all([role, permission])
        db.flush()
        db.add_all([
            RolePermission(role_id=role.id, permission_id=permission.id),
            SaasAdminGrant(user_id=user_id, reason="Grant SaaS de prueba"),
        ])
    return report_admin


@pytest.fixture()
def saas_support_admin(saas_metrics_admin):
    with saas_metrics_admin["test_session"].begin() as db:
        role = db.scalar(select(RoleRecord).where(RoleRecord.code == "saas_admin"))
        assert role is not None
        metrics_permission = db.scalar(select(Permission).where(Permission.code == "metrics:read"))
        assert metrics_permission is not None
        db.execute(
            delete(RolePermission).where(
                RolePermission.role_id == role.id,
                RolePermission.permission_id == metrics_permission.id,
            )
        )
        permission = Permission(
            id=uuid4(), code="support:manage", description="Gestión global de soporte"
        )
        db.add(permission)
        db.flush()
        db.add(RolePermission(role_id=role.id, permission_id=permission.id))
    return saas_metrics_admin


def seed_support_records(report_admin) -> tuple[UUID, UUID]:
    with report_admin["test_session"].begin() as db:
        order_a = db.scalar(select(Order).where(Order.public_code == "SALE-A-01"))
        order_b = db.scalar(select(Order).where(Order.public_code == "PRIVATE-B-01"))
        tenant_b = db.scalar(select(Tenant).where(Tenant.name == "Concesionario privado B"))
        assert order_a is not None and order_b is not None and tenant_b is not None
        incident_a_id, incident_b_id = uuid4(), uuid4()
        db.add_all([
            OrderIncident(
                id=incident_a_id,
                tenant_id=report_admin["tenant_id"],
                order_id=order_a.id,
                reporter_user_id=report_admin["user_id"],
                category="missing_item",
                priority="high",
                description="Falta una bebida del pedido.",
                status="open",
            ),
            OrderIncident(
                id=incident_b_id,
                tenant_id=tenant_b.id,
                order_id=order_b.id,
                reporter_user_id=report_admin["user_id"],
                category="product_quality",
                priority="medium",
                description="Incidencia privada del segundo concesionario.",
                status="open",
            ),
            AuditEvent(
                tenant_id=report_admin["tenant_id"],
                actor_user_id=report_admin["user_id"],
                action="test.audit.tenant_a",
                entity_type="support_test",
                entity_id="tenant-a",
                details={"changed_fields": ["status"]},
            ),
            AuditEvent(
                tenant_id=tenant_b.id,
                actor_user_id=report_admin["user_id"],
                action="test.audit.tenant_b_private",
                entity_type="support_test",
                entity_id="tenant-b",
                details={"changed_fields": ["status"]},
            ),
        ])
    return incident_a_id, incident_b_id


def test_tenant_report_aggregates_real_rows_and_never_includes_another_tenant(report_admin) -> None:
    client = report_admin["client"]
    response = client.get(
        "/api/v1/reports/summary",
        params={"from_date": report_admin["today"], "to_date": report_admin["today"]},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["metrics"]["sales_cents"] == 2500
    assert payload["metrics"]["units_sold"] == 2
    assert payload["metrics"]["cancelled_orders"] == 1
    assert payload["metrics"]["average_preparation_seconds"] == 1800
    assert payload["metrics"]["surplus_units"] == 17
    serialized = str(payload)
    assert "Concesionario privado B" not in serialized
    assert "Producto privado B" not in serialized
    assert "PRIVATE-B-01" not in serialized


def test_report_filters_by_product_status_and_establishment(report_admin) -> None:
    client = report_admin["client"]
    response = client.get(
        "/api/v1/reports/summary",
        params={
            "from_date": report_admin["today"],
            "to_date": report_admin["today"],
            "establishment_id": str(report_admin["establishment_id"]),
            "product_id": str(report_admin["product_id"]),
            "status": "delivered",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["metrics"]["sales_cents"] == 2500
    assert payload["metrics"]["units_sold"] == 2
    assert payload["metrics"]["cancelled_orders"] == 0
    assert all(row["product_name"] == "Producto de prueba A" for row in payload["rows"])


def test_business_report_rejects_establishment_from_another_tenant(report_admin) -> None:
    client = report_admin["client"]
    response = client.get(
        "/api/v1/reports/summary",
        params={"establishment_id": str(uuid4())},
    )

    assert response.status_code == 404
    assert "Concesionario privado B" not in response.text


def test_report_export_has_same_tenant_scope_and_audits_the_export(report_admin) -> None:
    from unifood.persistence.models import AuditEvent

    client = report_admin["client"]
    response = client.get(
        "/api/v1/reports/export.csv",
        params={"from_date": report_admin["today"], "to_date": report_admin["today"]},
    )

    assert response.status_code == 200, response.text
    assert "text/csv" in response.headers["content-type"]
    assert "Producto de prueba A" in response.text
    assert "Producto privado B" not in response.text
    assert "PRIVATE-B-01" not in response.text
    with report_admin["test_session"]() as db:
        audit = db.scalar(select(AuditEvent).where(AuditEvent.action == "report.exported"))
    assert audit is not None
    assert audit.tenant_id == report_admin["tenant_id"]


def test_saas_report_requires_a_grant_and_normalized_metrics_permission(saas_metrics_admin) -> None:
    client = saas_metrics_admin["client"]
    page = client.get("/platform/reports")
    summary = client.get(
        "/api/v1/reports/summary",
        params={"from_date": saas_metrics_admin["today"], "to_date": saas_metrics_admin["today"]},
    )

    assert page.status_code == 200
    assert summary.status_code == 200, summary.text
    assert summary.json()["scope"] == "platform"
    assert summary.json()["metrics"]["sales_cents"] == 12400

    with saas_metrics_admin["test_session"].begin() as db:
        role = db.scalar(select(RoleRecord).where(RoleRecord.code == "saas_admin"))
        assert role is not None
        db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    assert client.get("/platform/reports").status_code == 403
    assert client.get("/api/v1/reports/summary").status_code == 403


def test_report_rejects_unknown_order_status(report_admin) -> None:
    response = report_admin["client"].get(
        "/api/v1/reports/summary", params={"status": "not_a_real_status"}
    )

    assert response.status_code == 422


def test_csv_neutralizes_formula_injection_from_product_snapshot(report_admin) -> None:
    import csv
    import io

    with report_admin["test_session"].begin() as db:
        line = db.scalar(
            select(OrderLine)
            .join(Order, (Order.tenant_id == OrderLine.tenant_id) & (Order.id == OrderLine.order_id))
            .where(
                Order.tenant_id == report_admin["tenant_id"],
                Order.payment_status == "confirmed",
            )
        )
        assert line is not None
        line.product_name_snapshot = "=1+1"

    response = report_admin["client"].get(
        "/api/v1/reports/export.csv",
        params={"from_date": report_admin["today"], "to_date": report_admin["today"]},
    )
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    detail = next(row for row in rows if row and row[0] == "Cafetería de prueba")

    assert response.status_code == 200
    assert detail[2] == "'=1+1"


def test_saas_support_lists_resolves_and_audits_incidents(saas_support_admin) -> None:
    from unifood.persistence.models import AuthAuditEvent

    incident_a_id, _incident_b_id = seed_support_records(saas_support_admin)
    client = saas_support_admin["client"]
    listed = client.get("/api/v1/support/incidents", params={"status": "open"})

    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert len(items) == 2
    assert all("order_id" in item and "order_code" not in item for item in items)
    assert {item["tenant_name"] for item in items} == {
        "Concesionario de prueba", "Concesionario privado B"
    }
    assert client.get("/platform/reports").status_code == 403

    resolved = client.patch(
        f"/api/v1/support/incidents/{incident_a_id}", json={"status": "resolved"}
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"

    audit = client.get("/api/v1/support/audit")
    assert audit.status_code == 200, audit.text
    assert any(
        item["action"] == "support.incident_resolved"
        for item in audit.json()["authentication_events"]
    )
    with saas_support_admin["test_session"]() as db:
        resolution = db.scalar(
            select(AuthAuditEvent).where(AuthAuditEvent.action == "support.incident_resolved")
        )
    assert resolution is not None


def test_tenant_support_is_limited_to_its_incidents_and_audit(report_admin) -> None:
    incident_a_id, incident_b_id = seed_support_records(report_admin)
    client = report_admin["client"]

    incidents = client.get("/api/v1/support/incidents")
    audit = client.get("/api/v1/support/audit")
    foreign_incident = client.patch(
        f"/api/v1/support/incidents/{incident_b_id}", json={"status": "resolved"}
    )

    assert incidents.status_code == 200, incidents.text
    assert [item["id"] for item in incidents.json()["items"]] == [str(incident_a_id)]
    assert "Concesionario privado B" not in incidents.text
    assert audit.status_code == 200, audit.text
    assert any(item["action"] == "test.audit.tenant_a" for item in audit.json()["tenant_events"])
    assert "test.audit.tenant_b_private" not in audit.text
    assert foreign_incident.status_code == 404
    resolved = client.patch(
        f"/api/v1/support/incidents/{incident_a_id}", json={"status": "resolved"}
    )
    assert resolved.status_code == 200, resolved.text
    with report_admin["test_session"]() as db:
        resolution = db.scalar(
            select(AuditEvent).where(
                AuditEvent.tenant_id == report_admin["tenant_id"],
                AuditEvent.action == "support.incident_resolved",
            )
        )
    assert resolution is not None


def test_support_endpoints_require_support_permission_for_saas_and_admin_role(order_client, saas_metrics_admin) -> None:
    client, *_ = order_client
    student = client.get("/api/v1/support/incidents")
    saaS_without_support = saas_metrics_admin["client"].get("/api/v1/support/incidents")

    assert student.status_code == 403
    assert saaS_without_support.status_code == 403


def test_saas_support_admin_can_open_the_protected_support_center(saas_support_admin) -> None:
    response = saas_support_admin["client"].get("/platform/support")

    assert response.status_code == 200
    assert 'id="incident-list"' in response.text
    assert 'id="audit-table-body"' in response.text
    assert 'href="/platform/reports"' not in response.text
    assert 'href="/platform/catalog"' not in response.text
    assert 'href="/platform/dashboard"' not in response.text


def test_saas_support_page_requires_support_manage(saas_metrics_admin) -> None:
    response = saas_metrics_admin["client"].get("/platform/support")

    assert response.status_code == 403


def test_student_cannot_read_or_export_administrative_reports(order_client) -> None:
    client, *_ = order_client

    summary = client.get("/api/v1/reports/summary")
    export = client.get("/api/v1/reports/export.csv")

    assert summary.status_code == 403
    assert export.status_code == 403


def test_student_cannot_open_the_report_center(order_client) -> None:
    client, *_ = order_client

    response = client.get("/business/reports")

    assert response.status_code == 403


def test_tenant_admin_can_open_the_report_center(report_admin) -> None:
    response = report_admin["client"].get("/business/reports")

    assert response.status_code == 200
    assert 'id="report-filter-form"' in response.text
    assert "Reportes de ventas y operación" in response.text
