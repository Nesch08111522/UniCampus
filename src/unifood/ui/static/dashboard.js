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
const KITCHEN_STATUS_LABELS = {
  enabled: "Por iniciar",
  in_preparation: "En preparación",
  ready: "Listo",
};
const INCIDENT_CATEGORY_LABELS = {
  missing_item: "Producto faltante",
  product_quality: "Calidad del producto",
  service_delay: "Demora en el servicio",
  payment: "Incidencia de pago",
  other: "Otra incidencia",
};
const INCIDENT_PRIORITY_LABELS = {
  low: "Baja",
  medium: "Media",
  high: "Alta",
  critical: "Crítica",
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

const state = { role: null, loading: false, csrf: null, refreshFailed: false, actionPending: false, pendingRefresh: false, showAllActivity: false };
const el = (id) => document.getElementById(id);
let stopActiveCamera = null;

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

function formatWait(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const minutes = Math.floor(total / 60);
  const remainder = total % 60;
  if (minutes === 0) return `${remainder} s`;
  return remainder === 0 ? `${minutes} min` : `${minutes} min ${remainder} s`;
}

function setFeedback(message, kind = "info") {
  const target = el("dashboard-feedback");
  target.textContent = message || "";
  target.dataset.kind = message ? kind : "";
}

const assistedOrderSection = document.getElementById("assisted-order");
const assistedStorageKey = assistedOrderSection
  ? `unifood.assisted.v1.${assistedOrderSection.dataset.userId}.${assistedOrderSection.dataset.establishmentId}` : "";
let pendingAssisted = null;
try {
  const saved = JSON.parse(sessionStorage.getItem(assistedStorageKey) || "null");
  if (saved && typeof saved.key === "string" && saved.key.length >= 8
    && Array.isArray(saved.payload?.lines) && saved.payload.lines.length === 1) pendingAssisted = saved;
} catch { /* El reintento se mantiene en memoria si el almacenamiento no está disponible. */ }

function syncAssistedRetry() {
  if (!assistedOrderSection) return;
  const select = el("assisted-product");
  const quantity = el("assisted-quantity");
  const button = el("assisted-order-submit");
  if (pendingAssisted) {
    select.disabled = true;
    quantity.disabled = true;
    button.textContent = "Reintentar pedido asistido";
    setAssistedFeedback(`Resultado pendiente para ${pendingAssisted.description}. Reintenta con la misma solicitud para evitar duplicados.`, "warning");
  } else {
    quantity.disabled = false;
    button.textContent = "Registrar pedido asistido";
  }
}

function saveAssistedRetry() {
  try {
    if (pendingAssisted) sessionStorage.setItem(assistedStorageKey, JSON.stringify(pendingAssisted));
    else sessionStorage.removeItem(assistedStorageKey);
    return true;
  } catch { return false; }
}

function setAssistedFeedback(message, kind = "info") {
  const target = document.getElementById("assisted-order-feedback");
  if (!target) return;
  target.textContent = message || "";
  target.dataset.kind = message ? kind : "";
}

async function loadAssistedMenu() {
  if (!assistedOrderSection) return;
  const select = document.getElementById("assisted-product");
  const establishmentId = assistedOrderSection.dataset.establishmentId;
  if (!establishmentId) {
    select.replaceChildren(node("option", "", "Selecciona un establecimiento autorizado"));
    select.disabled = true;
    setAssistedFeedback("No hay un establecimiento activo en este contexto.", "warning");
    return;
  }
  try {
    const response = await fetch(`${API}/catalog/establishments/${encodeURIComponent(establishmentId)}/menu`, {
      credentials: "same-origin",
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || "No se pudo cargar el menú activo.");
    const items = Array.isArray(result.items) ? result.items : [];
    select.replaceChildren(node("option", "", items.length ? "Selecciona un producto" : "No hay productos disponibles"));
    for (const item of items) {
      const option = node("option", "", `${item.name} · ${money(item.price_cents)} · ${item.available_quantity} disponibles`);
      option.value = `${item.product_id}:${item.batch_id}`;
      option.dataset.productId = item.product_id;
      option.dataset.batchId = item.batch_id;
      option.dataset.availableQuantity = String(item.available_quantity || 0);
      select.append(option);
    }
    select.disabled = items.length === 0 || Boolean(pendingAssisted);
    setAssistedFeedback(items.length ? "Menú cargado desde el establecimiento activo." : "No hay productos disponibles en una tanda activa.", "info");
    syncAssistedRetry();
  } catch (error) {
    select.replaceChildren(node("option", "", "No se pudo cargar el menú"));
    select.disabled = true;
    setAssistedFeedback(error.message || "No se pudo cargar el menú.", "warning");
    syncAssistedRetry();
  }
}

async function submitAssistedOrder(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const select = document.getElementById("assisted-product");
  const option = select.selectedOptions[0];
  const quantity = Number(document.getElementById("assisted-quantity").value);
  const button = document.getElementById("assisted-order-submit");
  if (!pendingAssisted && (!option?.dataset.productId || !Number.isInteger(quantity) || quantity < 1 || quantity > 30)) {
    setAssistedFeedback("Selecciona un producto y una cantidad válida.", "warning");
    return;
  }
  const available = Number(option?.dataset.availableQuantity || 0);
  if (!pendingAssisted && quantity > available) {
    setAssistedFeedback(`La cantidad supera la disponibilidad actual (${available}).`, "warning");
    return;
  }
  if (!pendingAssisted) {
    const bytes = new Uint8Array(16);
    try { crypto.getRandomValues(bytes); } catch {
      setAssistedFeedback("El navegador no puede generar una clave segura para el pedido.", "warning");
      return;
    }
    pendingAssisted = {
      key: Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join(""),
      payload: { lines: [{ product_id: option.dataset.productId, batch_id: option.dataset.batchId, quantity }] },
      description: `${quantity} × ${option.textContent}`,
    };
    if (!saveAssistedRetry()) setFeedback("No se pudo guardar el reintento en esta pestaña; no la cierres ni recargues.", "warning");
  }
  syncAssistedRetry();
  button.disabled = true;
  setAssistedFeedback("Registrando pedido y reservando inventario…", "info");
  try {
    const response = await fetch(`${API}/orders/assisted`, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrf || csrfCookie(), "Idempotency-Key": pendingAssisted.key },
      body: JSON.stringify(pendingAssisted.payload),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status >= 400 && response.status < 500 && response.status !== 401 && response.status !== 403) {
        pendingAssisted = null;
        saveAssistedRetry();
        syncAssistedRetry();
        await loadAssistedMenu();
      }
      throw new Error(typeof result.detail === "string" ? result.detail : `No se pudo registrar el pedido (HTTP ${response.status}).`);
    }
    pendingAssisted = null;
    saveAssistedRetry();
    syncAssistedRetry();
    form.reset();
    document.getElementById("assisted-quantity").value = "1";
    await loadAssistedMenu();
    setAssistedFeedback(`Pedido ${result.public_code || ""} registrado. La reserva queda pendiente de pago.`, "success");
    await loadDashboard({ silent: true, force: true });
  } catch (error) {
    setAssistedFeedback(`${error.message || "No se pudo registrar el pedido."}${pendingAssisted ? " Reintenta la misma solicitud." : ""}`, "warning");
  } finally {
    button.disabled = false;
  }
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
  if (order.channel === "assisted") {
    const cancelButton = node("button", "button button-outline button-wide", "Cancelar pedido asistido");
    cancelButton.type = "button";
    cancelButton.addEventListener("click", async () => {
      if (!window.confirm(`¿Cancelar el pedido ${order.public_code} y liberar su reserva?`)) return;
      cancelButton.disabled = true;
      const cancelled = await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/cancel`, {}, cancelButton);
      if (cancelled) await loadAssistedMenu();
    });
    card.append(cancelButton);
  }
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
  if (order.status !== "ready" || order.payment_status !== "confirmed") return;
  const form = node("form", "order-action-form delivery-action");
  form.dataset.scanning = "false";
  const label = node("label", "field-group action-field", "Credencial privada de recojo");
  const input = node("input", "");
  input.type = "password";
  input.autocomplete = "off";
  input.inputMode = "text";
  input.required = true;
  input.minLength = 43;
  input.maxLength = 43;
  input.pattern = "[A-Za-z0-9_-]{43}";
  input.title = "La credencial privada es un token de 43 caracteres; el código público no sirve para validar la entrega.";
  input.setAttribute("aria-label", `Credencial privada del pedido ${order.public_code}`);
  label.append(input);
  const camera = node("video", "delivery-camera");
  camera.autoplay = true;
  camera.playsInline = true;
  camera.muted = true;
  camera.hidden = true;
  camera.setAttribute("aria-label", "Vista previa de cámara para escanear el QR privado");
  const scanStatus = node("p", "helper-copy delivery-scan-status", "Escanea el QR privado del estudiante o escribe la credencial de 43 caracteres. El código público no sirve para entregar.");
  scanStatus.setAttribute("role", "status");
  scanStatus.setAttribute("aria-live", "polite");
  const scanControls = node("div", "delivery-scan-controls");
  const scanButton = node("button", "button button-outline button-wide", "Escanear QR");
  scanButton.type = "button";
  const stopButton = node("button", "button button-outline button-wide", "Detener cámara");
  stopButton.type = "button";
  stopButton.hidden = true;
  scanControls.append(scanButton, stopButton);
  const note = node("p", "helper-copy", "Código público: no sirve para validar la entrega. La credencial privada se transmite solo para esta operación y no se guarda en el tablero.");
  const button = node("button", "button button-primary button-wide", "Validar y registrar entrega");
  button.type = "submit";
  let mediaStream = null;
  let animationFrame = 0;
  let scanning = false;
  const credentialPattern = /^[A-Za-z0-9_-]{43}$/;
  const stopCamera = () => {
    scanning = false;
    form.dataset.scanning = "false";
    if (animationFrame) window.cancelAnimationFrame(animationFrame);
    animationFrame = 0;
    if (mediaStream) {
      for (const track of mediaStream.getTracks()) track.stop();
      mediaStream = null;
    }
    camera.pause();
    camera.srcObject = null;
    camera.hidden = true;
    stopButton.hidden = true;
    scanButton.disabled = false;
    if (stopActiveCamera === stopCamera) stopActiveCamera = null;
  };
  scanButton.addEventListener("click", async () => {
    if (scanning) return;
    if (!("BarcodeDetector" in window) || !navigator.mediaDevices?.getUserMedia) {
      scanStatus.textContent = "El navegador no admite el lector QR integrado o no permite la cámara. Prueba Chrome o Edge en este equipo y permite el acceso a la cámara; también puedes escribir la credencial privada.";
      input.focus();
      return;
    }
    scanButton.disabled = true;
    scanning = true;
    form.dataset.scanning = "true";
    stopActiveCamera = stopCamera;
    scanStatus.textContent = "Solicitando permiso de cámara…";
    try {
      const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" } },
      });
      if (!scanning) {
        for (const track of stream.getTracks()) track.stop();
        return;
      }
      mediaStream = stream;
      camera.srcObject = mediaStream;
      camera.hidden = false;
      stopButton.hidden = false;
      await camera.play();
      scanStatus.textContent = "Cámara activa. Enfoca el QR privado; el código público no sirve para validar la entrega.";
      const scanFrame = async () => {
        if (!scanning) return;
        try {
          if (camera.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
            const matches = await detector.detect(camera);
            if (!scanning) return;
            const rawValue = matches.find((match) => match.rawValue)?.rawValue;
            if (rawValue) {
              const credential = String(rawValue).trim();
              stopCamera();
              if (credentialPattern.test(credential)) {
                input.value = credential;
                scanStatus.textContent = "QR privado leído. Verifica el pedido y pulsa ‘Validar y registrar entrega’.";
                input.focus();
              } else {
                scanStatus.textContent = "El QR leído no es una credencial privada válida; el código público no sirve para validar la entrega.";
              }
              return;
            }
          }
        } catch {
          stopCamera();
          scanStatus.textContent = "No se pudo leer el QR. Puedes escribir la credencial privada manualmente.";
          return;
        }
        if (scanning) animationFrame = window.requestAnimationFrame(scanFrame);
      };
      animationFrame = window.requestAnimationFrame(scanFrame);
    } catch (error) {
      stopCamera();
      scanStatus.textContent = error?.name === "NotAllowedError"
        ? "No se concedió permiso de cámara. Puedes escribir la credencial privada manualmente."
        : "No se pudo iniciar la cámara en este dispositivo. Puedes escribir la credencial privada manualmente.";
    } finally {
      scanButton.disabled = false;
    }
  });
  stopButton.addEventListener("click", () => {
    stopCamera();
    scanStatus.textContent = "Cámara detenida. Puedes escribir la credencial privada o volver a escanear.";
  });
  form.append(label, scanControls, camera, scanStatus, note, button);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    stopCamera();
    button.disabled = true;
    const credential = input.value.trim();
    const completed = await postOrderAction(`/dashboard/orders/${encodeURIComponent(order.id)}/delivery`, { credential }, button);
    input.value = completed ? "" : credential;
  });
  card.append(form);
}

function addAssistedPickupCredentialAction(card, order) {
  if (order.channel !== "assisted" || order.status !== "ready" || order.payment_status !== "confirmed") return;
  const button = node("button", "button button-outline button-wide", "Emitir QR privado de recojo asistido");
  button.type = "button";
  const panel = node("section", "assisted-pickup-credential");
  panel.hidden = true;
  panel.dataset.visible = "false";
  panel.setAttribute("aria-label", `Credencial privada de recojo para pedido ${order.public_code}`);
  const note = node("p", "helper-copy", "Entrega este QR directamente al cliente; el código público no sirve para validar la entrega. Emitir otra credencial invalidará la anterior.");
  const image = node("img", "pickup-qr-image");
  image.alt = "Código QR privado de recojo";
  const code = node("code", "");
  const expires = node("p", "helper-copy");
  const close = node("button", "button button-outline button-wide", "Ocultar y borrar credencial de esta vista");
  close.type = "button";
  close.addEventListener("click", () => {
    panel.hidden = true;
    panel.dataset.visible = "false";
    image.removeAttribute("src");
    code.textContent = "";
    expires.textContent = "";
    loadDashboard({ silent: true });
  });
  panel.append(note, image, code, expires, close);
  button.addEventListener("click", async () => {
    if (!window.confirm("Emitir una credencial nueva invalidará cualquier QR anterior de este pedido. ¿Quieres continuar?")) return;
    button.disabled = true;
    try {
      const response = await fetch(`${API}/orders/${encodeURIComponent(order.id)}/pickup-credential`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": state.csrf || csrfCookie() },
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || `No se pudo emitir el QR (HTTP ${response.status}).`);
      image.src = result.qr_data_url;
      code.textContent = result.credential;
      expires.textContent = `Vence: ${formatDate(result.expires_at)}`;
      panel.hidden = false;
      panel.dataset.visible = "true";
    } catch (error) {
      setFeedback(error.message || "No se pudo emitir la credencial privada.", "warning");
    } finally {
      button.disabled = false;
    }
  });
  card.append(button, panel);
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

function renderKitchenOrders(summary) {
  const container = el("dashboard-orders");
  container.replaceChildren();
  const orders = Array.isArray(summary.orders) ? summary.orders : [];
  el("work-count").textContent = String(orders.length);
  el("work-count").setAttribute("aria-label", `${orders.length} ${orders.length === 1 ? "pedido" : "pedidos"} en la cola`);

  if (orders.length === 0) {
    container.append(node(
      "p",
      "empty-state kitchen-empty",
      "No hay pedidos pagados pendientes de preparación en este establecimiento.",
    ));
    container.setAttribute("aria-busy", "false");
    return;
  }

  const groups = new Map();
  for (const [status, label] of Object.entries(KITCHEN_STATUS_LABELS)) {
    const section = node("section", "kitchen-group");
    const heading = node("h3", "kitchen-group-heading", label);
    const list = node("div", "kitchen-group-list");
    section.append(heading, list);
    container.append(section);
    groups.set(status, list);
  }

  for (const order of orders) {
    const card = node("article", "work-card kitchen-ticket");
    card.dataset.status = order.status || "unknown";
    const heading = node("div", "work-card-heading kitchen-ticket-heading");
    heading.append(node("h3", "work-order-code", `Pedido ${order.public_code || "—"}`));
    const status = node(
      "span",
      `status-pill kitchen-status status-${order.status || "unknown"}`,
      KITCHEN_STATUS_LABELS[order.status] || "Estado no disponible",
    );
    heading.append(status);
    card.append(heading);

    const facts = node("div", "kitchen-ticket-facts");
    const batches = Array.isArray(order.batch_names) ? order.batch_names.filter(Boolean) : [];
    facts.append(node(
      "span",
      "kitchen-batch",
      batches.length ? `Tanda: ${batches.join(", ")}` : "Tanda no identificada",
    ));
    const wait = node("strong", "kitchen-wait", `Espera ${formatWait(order.waiting_seconds)}`);
    wait.setAttribute("aria-label", `Tiempo de espera: ${formatWait(order.waiting_seconds)}`);
    facts.append(wait);
    card.append(facts);

    const timeline = node("dl", "kitchen-timeline");
    for (const [label, value] of [
      ["Registrado", formatDate(order.created_at)],
      ["Inicio de preparación", order.preparation_started_at ? formatDate(order.preparation_started_at) : "Aún no inicia"],
      ["Listo", order.ready_at ? formatDate(order.ready_at) : "Pendiente"],
    ]) {
      timeline.append(node("dt", "", label), node("dd", "", value));
    }
    card.append(timeline);

    const lines = node("ul", "kitchen-order-lines");
    for (const line of order.lines || []) {
      const item = node("li", "kitchen-order-line");
      item.append(node("strong", "kitchen-quantity", `${line.quantity} ×`));
      item.append(node("span", "", line.product_name));
      if (line.batch_name && batches.length > 1) {
        item.append(node("span", "kitchen-line-batch", `Tanda: ${line.batch_name}`));
      }
      lines.append(item);
    }
    if (lines.childElementCount === 0) {
      lines.append(node("li", "", "El pedido no tiene productos visibles."));
    }
    card.append(lines);

    const incidents = Array.isArray(order.incidents) ? order.incidents : [];
    if (incidents.length > 0) {
      const incidentPanel = node("section", "kitchen-incidents");
      incidentPanel.setAttribute("aria-label", `Incidencias abiertas del pedido ${order.public_code}`);
      incidentPanel.append(node("h4", "", `Incidencias abiertas (${incidents.length})`));
      const incidentList = node("ul", "kitchen-incident-list");
      for (const incident of incidents) {
        const incidentItem = node("li", "kitchen-incident");
        incidentItem.append(node(
          "strong",
          `kitchen-incident-priority priority-${incident.priority || "low"}`,
          INCIDENT_PRIORITY_LABELS[incident.priority] || "Prioridad no indicada",
        ));
        incidentItem.append(node(
          "span",
          "",
          `${INCIDENT_CATEGORY_LABELS[incident.category] || "Incidencia"}: ${incident.description}`,
        ));
        incidentList.append(incidentItem);
      }
      incidentPanel.append(incidentList);
      card.append(incidentPanel);
    }

    addKitchenAction(card, order);
    addOrderIncidentAction(card, order);
    const group = groups.get(order.status);
    (group || container).append(card);
  }
  for (const list of groups.values()) {
    if (!list.childElementCount) list.append(node("p", "empty-state", "Sin pedidos en este estado."));
  }
  container.setAttribute("aria-busy", "false");
}

function renderOrders(summary) {
  if (summary.role === "kitchen") {
    renderKitchenOrders(summary);
    return;
  }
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

  const compactActivity = ["tenant_admin", "establishment_admin"].includes(summary.role);
  const visibleOrders = compactActivity && !state.showAllActivity ? orders.slice(0, 6) : orders;
  for (const order of visibleOrders) {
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
    if (order.channel) details.append(node("span", "work-channel", order.channel === "assisted" ? "Pedido asistido" : "Pedido digital"));
    details.append(node("strong", "work-total", money(order.total_cents)));
    card.append(details);

    if (Array.isArray(order.lines) && order.lines.length) {
      const lines = node("ul", "work-order-lines");
      for (const line of order.lines) {
        lines.append(node("li", "", `${line.quantity} × ${line.product_name}`));
      }
      card.append(lines);
    }

    if (summary.role === "student" && order.id) {
      const trackingLink = node("a", "button button-outline button-wide", "Ver seguimiento y recojo");
      trackingLink.href = `/catalog?order=${encodeURIComponent(order.id)}#my-order`;
      card.append(trackingLink);
    }
    if (summary.role === "cashier") addCashierAction(card, order);
    if (["cashier", "tenant_admin", "establishment_admin"].includes(summary.role)) {
      addAssistedPickupCredentialAction(card, order);
    }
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
  if (compactActivity && orders.length > 6) {
    const toggle = node("button", "button button-outline", state.showAllActivity ? "Mostrar menos actividad" : `Ver toda la actividad (${orders.length})`);
    toggle.type = "button";
    toggle.addEventListener("click", () => { state.showAllActivity = !state.showAllActivity; renderOrders(summary); });
    container.append(toggle);
  }
  container.setAttribute("aria-busy", "false");
}

async function loadDashboard({ silent = false, force = false } = {}) {
  if (state.loading) {
    if (force) state.pendingRefresh = true;
    return;
  }
  if (document.visibilityState === "hidden") return;
  if (silent && !force && state.actionPending) return;
  if (silent && document.querySelector(
    '.delivery-action[data-scanning="true"], .assisted-pickup-credential[data-visible="true"]',
  )) return;
  if (!silent && stopActiveCamera) stopActiveCamera();
  const activeElement = document.activeElement;
  if (silent && !force && el("dashboard-orders").contains(activeElement)) return;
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
    if (document.querySelector(
      '.delivery-action[data-scanning="true"], .assisted-pickup-credential[data-visible="true"]',
    ) || (silent && !force && (state.actionPending || el("dashboard-orders").contains(document.activeElement)))) {
      el("dashboard-metrics").setAttribute("aria-busy", "false");
      el("dashboard-orders").setAttribute("aria-busy", "false");
      return;
    }
    state.role = result.role;
    renderMetrics(result);
    renderOrders(result);
    el("dashboard-alert").hidden = true;
    if (state.refreshFailed) {
      setFeedback("Conexión recuperada. Información actualizada.", "success");
      state.refreshFailed = false;
    } else if (!silent) setFeedback("Información operativa actualizada.", "success");
  } catch (error) {
    state.refreshFailed = true;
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
    if (state.pendingRefresh) {
      state.pendingRefresh = false;
      loadDashboard({ silent: true, force: true });
    }
  }
}

async function postOrderAction(path, payload, button, { idempotent = false } = {}) {
  const token = state.csrf || csrfCookie();
  if (!token) {
    button.disabled = false;
    setFeedback("No se encontró el token CSRF. Actualiza la página antes de continuar.", "warning");
    return false;
  }
  state.actionPending = true;
  try {
    const headers = { "Content-Type": "application/json", "X-CSRF-Token": token };
    if (idempotent) {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      headers["Idempotency-Key"] = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
    }
    const response = await fetch(`${API}${path}`, {
      method: "POST",
      credentials: "same-origin",
      headers,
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
    await loadDashboard({ silent: true, force: true });
    return result;
  } catch (error) {
    setFeedback(error.message || "No se pudo completar la operación.", "warning");
    button.disabled = false;
    return false;
  } finally {
    state.actionPending = false;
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
document.getElementById("assisted-order-form")?.addEventListener("submit", submitAssistedOrder);
state.csrf = csrfCookie();
loadDashboard();
syncAssistedRetry();
loadAssistedMenu();
// Optional data-refresh-ms on <body>; clamp to avoid excessive polling.
const configuredRefresh = Number(document.body.dataset.refreshMs);
const refreshMilliseconds = Number.isFinite(configuredRefresh) && configuredRefresh >= 5000
  ? configuredRefresh : document.body.dataset.role === "kitchen" ? 5000 : 15000;
window.setInterval(() => loadDashboard({ silent: true }), refreshMilliseconds);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") loadDashboard({ silent: true });
  else if (stopActiveCamera) stopActiveCamera();
});
window.addEventListener("pagehide", () => {
  if (stopActiveCamera) stopActiveCamera();
}, { once: true });
