from __future__ import annotations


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
