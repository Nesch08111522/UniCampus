const API = "/api/v1";
const ROLE_METRICS = {
  student: ["orders_active", "ready_for_pickup", "orders_total"],
  cashier: ["payments_due", "paid_today_cents", "ready_for_pickup"],
  kitchen: ["new_orders", "in_preparation", "ready"],
  delivery: ["ready_for_pickup", "delivered_today"],
  tenant_admin: ["orders_today", "payments_due_today", "confirmed_sales_today_cents"],
  establishment_admin: ["orders_today", "payments_due_today", "confirmed_sales_today_cents"],
  saas_admin: ["active_tenants", "active_establishments"],
};
const METRIC_LABELS = {
  orders_active: "Pedidos en curso",
  ready_for_pickup: "Listos para recoger",
  orders_total: "Pedidos registrados",
  payments_due: "Pagos pendientes",
  paid_today_cents: "Pagos confirmados hoy",
  new_orders: "Por iniciar",
  in_preparation: "En preparación",
  ready: "Listos",
  delivered_today: "Entregados hoy",
  orders_today: "Pedidos de hoy",
  payments_due_today: "Pagos por confirmar hoy",
  confirmed_sales_today_cents: "Ventas confirmadas hoy",
  active_tenants: "Concesionarios activos",
  active_establishments: "Establecimientos activos",
};
const STATUS_LABELS = {
  reserved: "Reservado",
  pending_payment: "Pendiente de pago",
  enabled: "Habilitado para cocina",
  in_preparation: "En preparación",
  ready: "Listo para recoger",
  delivered: "Entregado",
  cancelled: "Cancelado",
  expired: "Vencido",
};
const PAYMENT_LABELS = {
  pending: "Pago pendiente",
  confirmed: "Pago confirmado",
  rejected: "Pago rechazado",
  reconciliation: "Pago en conciliación",
  refund_pending: "Reembolso pendiente",
  refunded: "Reembolsado",
};
const PAYMENT_METHODS = [
  ["cash", "Efectivo"],
  ["card_terminal", "Terminal verificado"],
  ["other", "Otro medio verificado"],
];

const state = { role: null, loading: false, csrf: null };
const el = (id) => document.getElementById(id);

function node(tag, className, text) {
  const result = document.createElement(tag);
  if (className) result.className = className;
  if (text !== undefined && text !== null) result.textContent = String(text);
  return result;
}

function csrfCookie() {
  const entry = document.cookie.split(";").map((part) => part.trim())
    .find((part) => part.startsWith("unifood_csrf="));
  if (!entry) return "";
  try { return decodeURIComponent(entry.slice("unifood_csrf=".length)); }
  catch { return ""; }
}

function money(cents) {
  return new Intl.NumberFormat("es-PE", { style: "currency", currency: "PEN" })
    .format(Number(cents || 0) / 100);
}

function formatDate(value) {
  if (!value) return "Hora no disponible";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Hora no disponible";
  return new Intl.DateTimeFormat("es-PE", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "America/Lima",
  }).format(date);
}

function setFeedback(message, kind = "info") {
  const target = el("dashboard-feedback");
  target.textContent = message || "";
  target.dataset.kind = message ? kind : "";
}

function showSessionAlert(statusCode, message) {
  const target = el("dashboard-alert");
  target.replaceChildren();
  el("dashboard-metrics").replaceChildren();
  el("dashboard-orders").replaceChildren(node("p", "empty-state", "Los datos se ocultaron hasta validar de nuevo el acceso."));
  const copy = node("p", "", message);
  target.append(copy);
  if (statusCode === 401) {
    const link = node("a", "button button-primary", "Iniciar sesión");
    link.href = "/login?expired=1";
    target.append(link);
  } else if (statusCode === 403) {
    const link = node("a", "button button-outline", "Volver al catálogo");
    link.href = "/";
    target.append(link);
  }
  target.hidden = false;
}

function metricValue(key, value) {
  return key.endsWith("_cents") ? money(value) : new Intl.NumberFormat("es-PE").format(Number(value || 0));
}

function renderMetrics(summary) {
  const container = el("dashboard-metrics");
  container.replaceChildren();
  const metricKeys = ROLE_METRICS[summary.role] || Object.keys(summary.metrics || {});
  for (const key of metricKeys) {
    if (!Object.hasOwn(summary.metrics || {}, key)) continue;
    const card = node("article", "metric-card");
    card.append(node("span", "metric-label", METRIC_LABELS[key] || key));
    card.append(node("strong", "metric-value", metricValue(key, summary.metrics[key])));
    card.append(node("span", "metric-source", "Consulta del servidor"));
    container.append(card);
  }
  if (container.childElementCount === 0) {
    container.append(node("p", "empty-state", "No hay indicadores disponibles para este rol."));
  }
  container.setAttribute("aria-busy", "false");
  el("active-context").textContent = summary.context || "Contexto autorizado";
  el("updated-at").textContent = `Actualizado ${formatDate(summary.updated_at)}`;
}

function orderStatus(order) {
  const label = STATUS_LABELS[order.status] || order.status || "Estado no disponible";
  const status = node("span", `status-pill status-${order.status || "unknown"}`, label);
  return status;
}

function addCashierAction(card, order) {
  if (order.status !== "pending_payment" || order.payment_status !== "pending") return;
  const form = node("form", "order-action-form cashier-action");
  const methodField = node("label", "field-group action-field", "Medio de pago verificado");
  const select = node("select", "");
  select.setAttribute("aria-label", `Medio de pago verificado para pedido ${order.public_code}`);
  for (const [value, text] of PAYMENT_METHODS) {
    const option = node("option", "", text);
    option.value = value;
    select.append(option);
  }
  methodField.append(select);

  const amountField = node("label", "field-group action-field", "Importe recibido (S/)");
  const amount = node("input", "");
  amount.type = "number";
  amount.min = "0";
  amount.step = "0.01";
  amount.required = true;
  amount.value = (Number(order.total_cents || 0) / 100).toFixed(2);
  amount.setAttribute("aria-label", `Importe recibido para pedido ${order.public_code}`);
  amountField.append(amount);

  const referenceField = node("label", "field-group action-field", "Referencia de operación");
  const reference = node("input", "");
  reference.type = "text";
  reference.maxLength = 160;
  reference.autocomplete = "off";
  reference.placeholder = "Obligatoria para terminal verificado";
  reference.setAttribute("aria-label", `Referencia de pago para pedido ${order.public_code}`);
  referenceField.append(reference);
  const syncReferenceRequirement = () => {
    reference.required = select.value === "card_terminal";
  };
  select.addEventListener("change", syncReferenceRequirement);
  syncReferenceRequirement();

  const button = node("button", "button button-primary button-wide", "Registrar pago verificado");
  button.type = "submit";
  const note = node("p", "helper-copy", "Confirma solo después de verificar el pago fuera de UniFood. No es una pasarela de pago.");
  form.append(methodField, amountField, referenceField, note, button);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const amountCents = Math.round(Number(amount.value) * 100);
    if (!Number.isSafeInteger(amountCents)) {
      setFeedback("Ingresa un importe válido en soles.", "warning");
      return;
    }
    button.disabled = true;
    await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/payment`, {
      method: select.value,
      amount_cents: amountCents,
      external_reference: reference.value.trim() || null,
    }, button);
  });

  const rejectToggle = node("button", "button button-outline button-wide", "Rechazar pago");
  rejectToggle.type = "button";
  const rejectForm = node("form", "order-action-form cashier-action");
  rejectForm.hidden = true;
  const reasonField = node("label", "field-group action-field", "Motivo del rechazo");
  const reason = node("textarea", "");
  reason.required = true;
  reason.minLength = 1;
  reason.maxLength = 500;
  reason.rows = 3;
  reason.setAttribute("aria-label", `Motivo del rechazo de pago ${order.public_code}`);
  reasonField.append(reason);
  const rejectNote = node("p", "helper-copy", "El rechazo quedará en el historial; el pedido seguirá pendiente si la reserva está vigente.");
  const rejectButton = node("button", "button button-outline button-wide", "Guardar rechazo auditado");
  rejectButton.type = "submit";
  rejectForm.append(reasonField, rejectNote, rejectButton);
  rejectToggle.addEventListener("click", () => {
    rejectForm.hidden = !rejectForm.hidden;
    if (!rejectForm.hidden) reason.focus();
  });
  rejectForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!rejectForm.reportValidity() || !form.reportValidity()) return;
    const amountCents = Math.round(Number(amount.value) * 100);
    if (!Number.isSafeInteger(amountCents)) {
      setFeedback("Ingresa un importe válido en soles.", "warning");
      return;
    }
    rejectButton.disabled = true;
    await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/payment/reject`, {
      method: select.value,
      amount_cents: amountCents,
      reason: reason.value.trim(),
      external_reference: reference.value.trim() || null,
    }, rejectButton);
  });
  card.append(form, rejectToggle, rejectForm);
}

function addPaymentHistoryAction(card, order) {
  const button = node("button", "button button-outline button-wide", "Historial de pagos");
  button.type = "button";
  const panel = node("section", "work-order-detail-panel");
  panel.hidden = true;
  panel.setAttribute("aria-label", `Historial de pagos del pedido ${order.public_code}`);
  button.addEventListener("click", async () => {
    if (!panel.hidden) {
      panel.hidden = true;
      return;
    }
    button.disabled = true;
    try {
      const response = await fetch(
        `${API}/dashboard/orders/${encodeURIComponent(order.id)}/payments`,
        { credentials: "same-origin" },
      );
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || "No se pudo consultar el historial.");
      const list = node("ul", "work-order-detail-lines");
      for (const attempt of result.attempts || []) {
        const summary = `${money(attempt.amount_cents)} · ${PAYMENT_LABELS[attempt.status] || attempt.status} · ${attempt.method} · ${formatDate(attempt.created_at)}`;
        const item = node("li", "", summary);
        if (attempt.recorded_by) item.append(node("span", "helper-copy", ` Responsable: ${attempt.recorded_by}`));
        if (attempt.external_reference) item.append(node("span", "helper-copy", ` Referencia: ${attempt.external_reference}`));
        if (attempt.rejection_reason) item.append(node("span", "helper-copy", ` Motivo: ${attempt.rejection_reason}`));
        list.append(item);
      }
      if (!list.childElementCount) list.append(node("li", "", "No hay intentos de pago registrados."));
      panel.replaceChildren(node("h3", "", "Historial de pagos"), list);
      panel.hidden = false;
    } catch (error) {
      setFeedback(error.message || "No se pudo consultar el historial.", "warning");
    } finally {
      button.disabled = false;
    }
  });
  card.append(button, panel);
}

function addRefundRequestAction(card, order) {
  if (order.payment_status !== "confirmed") return;
  const toggle = node("button", "button button-outline button-wide", "Solicitar devolución");
  toggle.type = "button";
  const form = node("form", "order-action-form");
  form.hidden = true;
  const reasonField = node("label", "field-group action-field", "Motivo de la solicitud");
  const reason = node("textarea", "");
  reason.required = true;
  reason.minLength = 1;
  reason.maxLength = 500;
  reason.rows = 3;
  reasonField.append(reason);
  const note = node("p", "helper-copy", "Se registrará una solicitud manual; UniFood no ejecuta ni simula transferencias.");
  const submit = node("button", "button button-primary button-wide", "Registrar solicitud");
  submit.type = "submit";
  form.append(reasonField, note, submit);
  toggle.addEventListener("click", () => {
    form.hidden = !form.hidden;
    if (!form.hidden) reason.focus();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    submit.disabled = true;
    await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/refund-requests`, {
      reason: reason.value.trim(),
    }, submit);
  });
  card.append(toggle, form);
}

function addPaymentReconciliationAction(card, order) {
  if (order.payment_status !== "reconciliation") return;
  const toggle = node("button", "button button-outline button-wide", "Revisar conciliación");
  toggle.type = "button";
  const form = node("form", "order-action-form");
  form.hidden = true;
  const summary = node("p", "helper-copy", "Cargando intento reportado…");
  const outcomeField = node("label", "field-group action-field", "Resultado de revisión");
  const outcome = node("select", "");
  for (const [value, label] of [
    ["refund_required", "Pago verificado: solicitar devolución manual"],
    ["not_received", "No se recibió el pago"],
  ]) {
    const option = node("option", "", label);
    option.value = value;
    outcome.append(option);
  }
  outcomeField.append(outcome);
  const reasonField = node("label", "field-group action-field", "Detalle de conciliación");
  const reason = node("textarea", "");
  reason.required = true;
  reason.minLength = 1;
  reason.maxLength = 500;
  reason.rows = 3;
  reasonField.append(reason);
  const note = node("p", "helper-copy", "El pedido vencido no volverá a preparación. No se transfiere dinero desde UniFood.");
  const submit = node("button", "button button-primary button-wide", "Guardar conciliación");
  submit.type = "submit";
  form.append(summary, outcomeField, reasonField, note, submit);
  let paymentAttemptId = null;
  toggle.addEventListener("click", async () => {
    if (!form.hidden) {
      form.hidden = true;
      return;
    }
    toggle.disabled = true;
    try {
      const response = await fetch(`${API}/dashboard/payments/reconciliation`, { credentials: "same-origin" });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || "No se pudo cargar la conciliación.");
      const entry = (result.payments || []).find((item) => item.order_id === order.id);
      if (!entry) throw new Error("No hay un intento pendiente de conciliación para este pedido.");
      paymentAttemptId = entry.payment_attempt_id;
      summary.textContent = `${money(entry.amount_cents)} reportados · ${money(entry.expected_amount_cents)} esperados · ${entry.method}`;
      form.hidden = false;
      reason.focus();
    } catch (error) {
      setFeedback(error.message || "No se pudo cargar la conciliación.", "warning");
    } finally {
      toggle.disabled = false;
    }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!paymentAttemptId || !form.reportValidity()) return;
    submit.disabled = true;
    await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/payments/reconcile`, {
      payment_attempt_id: paymentAttemptId,
      outcome: outcome.value,
      reason: reason.value.trim(),
    }, submit);
  });
  card.append(toggle, form);
}

function addKitchenAction(card, order) {
  let nextStatus = "";
  let label = "";
  if (order.status === "enabled") {
    nextStatus = "in_preparation";
    label = "Iniciar preparación";
  } else if (order.status === "in_preparation") {
    nextStatus = "ready";
    label = "Marcar listo";
  }
  if (!nextStatus) return;
  const button = node("button", "button button-primary button-wide kitchen-action", label);
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/preparation`, { next_status: nextStatus }, button);
  });
  card.append(button);
}

function addDeliveryAction(card, order) {
  if (order.status !== "ready") return;
  const form = node("form", "order-action-form delivery-action");
  const label = node("label", "field-group action-field", "Credencial privada de recojo");
  const input = node("input", "");
  input.type = "password";
  input.autocomplete = "one-time-code";
  input.required = true;
  input.minLength = 12;
  input.maxLength = 256;
  input.setAttribute("aria-label", `Credencial privada del pedido ${order.public_code}`);
  label.append(input);
  const note = node("p", "helper-copy", "La credencial se envía para esta validación y no se guarda ni se muestra en el tablero.");
  const button = node("button", "button button-primary button-wide", "Validar y registrar entrega");
  button.type = "submit";
  form.append(label, note, button);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    button.disabled = true;
    const credential = input.value;
    input.value = "";
    await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/delivery`, { credential }, button);
  });
  card.append(form);
}

function addOperationalOrderDetail(card, order) {
  const button = node("button", "button button-outline button-wide", "Ver detalle del pedido");
  button.type = "button";
  const panel = node("section", "work-order-detail-panel");
  panel.id = `order-detail-${order.id}`;
  panel.hidden = true;
  panel.setAttribute("aria-label", `Detalle del pedido ${order.public_code}`);
  button.setAttribute("aria-controls", panel.id);
  button.setAttribute("aria-expanded", "false");

  button.addEventListener("click", async () => {
    if (!panel.hidden) {
      panel.hidden = true;
      button.textContent = "Ver detalle del pedido";
      button.setAttribute("aria-expanded", "false");
      return;
    }
    button.disabled = true;
    try {
      const response = await fetch(
        `${API}/dashboard/orders/${encodeURIComponent(order.id)}`,
        { credentials: "same-origin" },
      );
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        if (response.status === 401 || response.status === 403) {
          showSessionAlert(response.status, "El servidor ya no autoriza consultar este pedido.");
        }
        throw new Error(result.detail || `No se pudo consultar el pedido (HTTP ${response.status}).`);
      }

      const heading = node("h3", "", "Detalle del pedido");
      const metadata = node("dl", "work-order-detail-meta");
      const channelLabel = result.channel === "assisted" ? "Atendido por caja" : "Pedido digital";
      for (const [label, value] of [
        ["Estado", STATUS_LABELS[result.status] || result.status],
        ["Pago", PAYMENT_LABELS[result.payment_status] || result.payment_status],
        ["Canal", channelLabel],
        ["Reserva hasta", formatDate(result.reservation_expires_at)],
      ]) {
        metadata.append(node("dt", "", label), node("dd", "", value));
      }
      const linesHeading = node("h4", "", "Productos y precios registrados");
      const lines = node("ul", "work-order-detail-lines");
      for (const line of result.lines || []) {
        lines.append(node(
          "li",
          "",
          `${line.quantity} × ${line.product_name} · ${money(line.unit_price_cents)} c/u · ${money(line.line_total_cents)}`,
        ));
      }
      if (!lines.childElementCount) {
        lines.append(node("li", "", "El pedido no tiene líneas visibles."));
      }
      panel.replaceChildren(heading, metadata, linesHeading, lines);
      panel.hidden = false;
      button.textContent = "Ocultar detalle del pedido";
      button.setAttribute("aria-expanded", "true");
    } catch (error) {
      setFeedback(error.message || "No se pudo consultar el pedido.", "warning");
    } finally {
      button.disabled = false;
    }
  });
  card.append(button, panel);
}

function addOrderIncidentAction(card, order) {
  const toggle = node("button", "button button-outline button-wide", "Registrar incidencia");
  toggle.type = "button";
  const form = node("form", "order-action-form incident-action");
  form.id = `incident-form-${order.id}`;
  form.hidden = true;
  form.setAttribute("aria-label", `Registrar incidencia para pedido ${order.public_code}`);
  toggle.setAttribute("aria-controls", form.id);
  toggle.setAttribute("aria-expanded", "false");

  const categoryField = node("label", "field-group action-field", "Tipo de incidencia");
  const category = node("select", "");
  category.required = true;
  category.setAttribute("aria-label", `Tipo de incidencia para pedido ${order.public_code}`);
  for (const [value, label] of [
    ["missing_item", "Producto faltante"],
    ["product_quality", "Calidad del producto"],
    ["service_delay", "Demora en el servicio"],
    ["payment", "Pago"],
    ["other", "Otro"],
  ]) {
    const option = node("option", "", label);
    option.value = value;
    category.append(option);
  }
  categoryField.append(category);

  const priorityField = node("label", "field-group action-field", "Prioridad");
  const priority = node("select", "");
  priority.required = true;
  priority.setAttribute("aria-label", `Prioridad de incidencia para pedido ${order.public_code}`);
  for (const [value, label] of [
    ["low", "Baja"],
    ["medium", "Media"],
    ["high", "Alta"],
    ["critical", "Crítica"],
  ]) {
    const option = node("option", "", label);
    option.value = value;
    priority.append(option);
  }
  priorityField.append(priority);

  const descriptionField = node("label", "field-group action-field", "Descripción");
  const description = node("textarea", "");
  description.required = true;
  description.minLength = 1;
  description.maxLength = 2000;
  description.rows = 4;
  description.setAttribute("aria-label", `Descripción de incidencia para pedido ${order.public_code}`);
  descriptionField.append(description);

  const note = node("p", "helper-copy", "Quedará abierta y asociada a este pedido. Evita incluir datos personales innecesarios.");
  const submit = node("button", "button button-primary button-wide", "Guardar incidencia");
  submit.type = "submit";
  form.append(categoryField, priorityField, descriptionField, note, submit);
  toggle.addEventListener("click", () => {
    form.hidden = !form.hidden;
    toggle.setAttribute("aria-expanded", String(!form.hidden));
    if (!form.hidden) description.focus();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    submit.disabled = true;
    await postOrderAction(`/orders/${encodeURIComponent(order.id)}/incidents`, {
      category: category.value,
      priority: priority.value,
      description: description.value,
    }, submit);
  });
  card.append(toggle, form);
}

function renderOrders(summary) {
  const container = el("dashboard-orders");
  container.replaceChildren();
  const orders = Array.isArray(summary.orders) ? summary.orders : [];
  el("work-count").textContent = String(orders.length);
  el("work-count").setAttribute("aria-label", `${orders.length} ${orders.length === 1 ? "pedido" : "pedidos"} en la lista`);
  if (orders.length === 0) {
    const emptyCopy = summary.role === "saas_admin"
      ? "El panel de plataforma muestra solo indicadores globales autorizados; no hay una cola de pedidos cross-tenant."
      : summary.role === "student"
        ? "Aún no tienes pedidos recientes. Explora el catálogo para elegir una opción."
        : "No hay pedidos en esta lista ahora. Actualiza para comprobar cambios recientes.";
    const empty = node("p", "empty-state", emptyCopy);
    if (summary.role === "student") {
      const link = node("a", "button button-outline", "Explorar catálogo");
      link.href = "/#menu";
      empty.append(document.createElement("br"), link);
    }
    container.append(empty);
    container.setAttribute("aria-busy", "false");
    return;
  }

  for (const order of orders) {
    const card = node("article", "work-card");
    const heading = node("div", "work-card-heading");
    const code = node("div", "work-order-code", `Pedido ${order.public_code || "—"}`);
    const statusGroup = node("div", "work-status-group");
    statusGroup.append(orderStatus(order));
    if (order.payment_status) {
      statusGroup.append(node("span", "payment-label", PAYMENT_LABELS[order.payment_status] || order.payment_status));
    }
    heading.append(code, statusGroup);
    card.append(heading);

    const details = node("div", "work-order-details");
    details.append(node("span", "work-time", formatDate(order.created_at)));
    details.append(node("strong", "work-total", money(order.total_cents)));
    card.append(details);

    if (Array.isArray(order.lines) && order.lines.length) {
      const lines = node("ul", "work-order-lines");
      for (const line of order.lines) {
        lines.append(node("li", "", `${line.quantity} × ${line.product_name}`));
      }
      card.append(lines);
    }

    if (summary.role === "cashier") addCashierAction(card, order);
    if (["cashier", "tenant_admin", "establishment_admin"].includes(summary.role)) {
      addPaymentHistoryAction(card, order);
      addRefundRequestAction(card, order);
    }
    if (["tenant_admin", "establishment_admin"].includes(summary.role)) {
      addPaymentReconciliationAction(card, order);
    }
    if (summary.role === "kitchen") addKitchenAction(card, order);
    if (summary.role === "delivery") addDeliveryAction(card, order);
    if (["cashier", "kitchen", "delivery", "tenant_admin", "establishment_admin"].includes(summary.role)) {
      addOperationalOrderDetail(card, order);
    }
    if (["cashier", "kitchen", "tenant_admin", "establishment_admin"].includes(summary.role)) {
      addOrderIncidentAction(card, order);
    }
    container.append(card);
  }
  container.setAttribute("aria-busy", "false");
}

async function loadDashboard({ silent = false } = {}) {
  if (state.loading || document.visibilityState === "hidden") return;
  state.loading = true;
  el("refresh-dashboard").disabled = true;
  el("dashboard-metrics").setAttribute("aria-busy", "true");
  el("dashboard-orders").setAttribute("aria-busy", "true");
  if (!silent) setFeedback("Consultando información del servidor…");
  try {
    const response = await fetch(`${API}/dashboard`, { credentials: "same-origin" });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        showSessionAlert(response.status, response.status === 401
          ? "La sesión venció o dejó de ser válida. Vuelve a iniciar sesión para continuar."
          : "El servidor ya no autoriza este panel. No se mostraron datos fuera de tu rol.");
      }
      throw new Error(result.detail || `La consulta terminó con HTTP ${response.status}.`);
    }
    state.role = result.role;
    renderMetrics(result);
    renderOrders(result);
    el("dashboard-alert").hidden = true;
    setFeedback(silent ? "Datos actualizados." : "Información operativa cargada desde PostgreSQL.", "success");
  } catch (error) {
    if (!el("dashboard-alert").hidden) {
      // El mensaje de sesión conserva su enlace de recuperación.
    } else {
      setFeedback(error.message || "No se pudo actualizar el panel.", "warning");
    }
    el("dashboard-metrics").setAttribute("aria-busy", "false");
    el("dashboard-orders").setAttribute("aria-busy", "false");
  } finally {
    state.loading = false;
    el("refresh-dashboard").disabled = false;
  }
}

async function postOrderAction(path, payload, button) {
  const token = state.csrf || csrfCookie();
  if (!token) {
    button.disabled = false;
    setFeedback("No se encontró el token CSRF. Actualiza la página antes de continuar.", "warning");
    return;
  }
  try {
    const response = await fetch(`${API}${path}`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
      body: JSON.stringify(payload),
    });
    const result = response.status === 204 ? {} : await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        showSessionAlert(response.status, response.status === 401
          ? "La sesión venció. Vuelve a iniciar sesión; la acción no se confirmó."
          : "El servidor rechazó la acción por permisos o protección CSRF.");
      }
      throw new Error(result.detail || `La acción no se pudo completar (HTTP ${response.status}).`);
    }
    setFeedback(result.replayed ? "La solicitud ya había sido procesada; no se duplicó la operación." : "Operación registrada y auditada.", "success");
    await loadDashboard({ silent: true });
  } catch (error) {
    setFeedback(error.message || "No se pudo completar la operación.", "warning");
    button.disabled = false;
  }
}

async function logout() {
  const button = el("logout-button");
  button.disabled = true;
  const token = state.csrf || csrfCookie();
  try {
    const response = await fetch(`${API}/auth/logout`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRF-Token": token },
    });
    if (response.status === 401) {
      window.location.assign("/login?expired=1");
      return;
    }
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "No se pudo cerrar la sesión.");
    }
    state.csrf = null;
    window.location.assign("/login?logged_out=1");
  } catch (error) {
    setFeedback(error.message || "No se pudo cerrar la sesión. Vuelve a intentarlo.", "warning");
    button.disabled = false;
  }
}

el("refresh-dashboard").addEventListener("click", () => loadDashboard());
el("logout-button").addEventListener("click", logout);
state.csrf = csrfCookie();
loadDashboard();
const refreshMilliseconds = document.body.dataset.role === "kitchen" ? 5000 : 15000;
window.setInterval(() => loadDashboard({ silent: true }), refreshMilliseconds);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") loadDashboard({ silent: true });
});
