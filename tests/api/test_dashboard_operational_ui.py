from __future__ import annotations

from types import SimpleNamespace

from unifood.controller.dashboards import _dashboard_page


def test_dashboard_script_offers_operational_details_and_incident_reporting(order_client) -> None:
    client, *_ = order_client

    response = client.get("/static/dashboard.js")

    assert response.status_code == 200
    assert "addOperationalOrderDetail" in response.text
    assert "addOrderIncidentAction" in response.text
    assert "Ver detalle del pedido" in response.text
    assert "Registrar incidencia" in response.text


def test_cashier_ui_exposes_amount_reference_rejection_and_payment_history(order_client) -> None:
    client, *_ = order_client

    response = client.get("/static/dashboard.js")

    assert response.status_code == 200
    assert "Importe recibido" in response.text
    assert "external_reference" in response.text
    assert "Rechazar pago" in response.text
    assert "Historial de pagos" in response.text
    assert "/payment/reject" in response.text


def test_kitchen_display_renders_operational_ticket_without_financial_values(order_client) -> None:
    client, *_ = order_client

    script = client.get("/static/dashboard.js")
    styles = client.get("/static/app.css")

    assert script.status_code == styles.status_code == 200
    assert "renderKitchenOrders" in script.text
    kitchen_renderer = script.text.replace("\r\n", "\n").split("function renderKitchenOrders(summary) {", 1)[1].split(
        "\n}\n", 1
    )[0]
    for marker in (
        "batch_name",
        "waiting_seconds",
        "preparation_started_at",
        "ready_at",
        "incidents",
    ):
        assert marker in kitchen_renderer
    assert "payment_status" not in kitchen_renderer
    assert "total_cents" not in kitchen_renderer
    assert "money(" not in kitchen_renderer
    assert ".kitchen-ticket" in styles.text
    assert "kitchen-wait" in styles.text


def test_cashier_and_admin_payment_tools_are_wired_to_order_cards(order_client) -> None:
    client, *_ = order_client

    response = client.get("/static/dashboard.js")

    assert response.status_code == 200
    render_orders = response.text.split("function renderOrders(summary) {", 1)[1].split(
        "\n}\n\nasync function loadDashboard", 1
    )[0]
    assert "addPaymentHistoryAction(card, order)" in render_orders
    assert "addRefundRequestAction(card, order)" in render_orders
    assert "addPaymentReconciliationAction(card, order)" in render_orders
    assert "/refund-requests" in response.text
    assert "/payments/reconcile" in response.text


def test_cashier_ui_exposes_assisted_order_form_and_idempotency_contract(order_client) -> None:
    client, *_ = order_client

    principal = SimpleNamespace(
        role="cashier", user=SimpleNamespace(id="user", display_name="Caja"),
        session=SimpleNamespace(active_establishment_id="establishment"),
        active_memberships=(), saas_admin_granted=False, has_permission=lambda _: True,
    )
    page = _dashboard_page(principal)
    script = client.get("/static/dashboard.js")

    assert page.status_code == 200
    html = page.body.decode()
    assert 'id="assisted-order-form"' in html
    assert 'id="assisted-product"' in html
    assert script.status_code == 200
    assert '/orders/assisted' in script.text
    assert '"Idempotency-Key": pendingAssisted.key' in script.text
    assert 'X-CSRF-Token' in script.text


def test_delivery_scanner_prevents_duplicate_streams_and_late_reads(order_client) -> None:
    client, *_ = order_client
    script = client.get("/static/dashboard.js")

    assert script.status_code == 200
    assert "if (scanning) return;" in script.text
    assert "const matches = await detector.detect(camera);\n            if (!scanning) return;" in script.text.replace("\r\n", "\n")
    assert "track.stop()" in script.text


def test_student_can_request_private_pickup_qr_and_delivery_can_scan_or_type_it(order_client) -> None:
    client, *_ = order_client
    dashboard_script = client.get("/static/dashboard.js")
    app_script = client.get("/static/app.js")
    index_html = client.get("/catalog")

    assert dashboard_script.status_code == app_script.status_code == index_html.status_code == 200
    assert "BarcodeDetector" in dashboard_script.text
    assert "getUserMedia" in dashboard_script.text
    assert "Escanear QR" in dashboard_script.text
    assert "credencial privada" in dashboard_script.text.lower()
    assert "/pickup-credential" in app_script.text
    assert 'id="pickup-qr"' in index_html.text
    assert 'alt="Código QR privado de recojo"' in index_html.text
    assert "Código público" in dashboard_script.text
    assert "no sirve para validar la entrega" in dashboard_script.text.lower()
