const API = "/api/v1/support";
const incidentForm = document.getElementById("incident-filter-form");
const auditForm = document.getElementById("audit-filter-form");
const incidentBody = document.getElementById("incident-list");
const auditBody = document.getElementById("audit-table-body");
const authAuditBody = document.getElementById("auth-audit-table-body");
const incidentFeedback = document.getElementById("incident-feedback");
const auditFeedback = document.getElementById("audit-feedback");
const PAGE_SIZE = 50;
let incidentOffset = 0;
let auditOffset = 0;
let incidentTotal = 0;
let auditTotal = 0;
const dateTime = new Intl.DateTimeFormat("es-PE", {
  dateStyle: "medium", timeStyle: "short", timeZone: "America/Lima",
});

function node(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = String(text ?? "");
  return element;
}

function query(form, extras = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData(form).entries()) {
    if (String(value).trim()) params.set(key, String(value).trim());
  }
  for (const [key, value] of Object.entries(extras)) {
    if (value !== null && value !== undefined) params.set(key, String(value));
  }
  return params;
}

function setStatus(target, message, kind = "info") {
  target.textContent = message;
  target.dataset.kind = message ? kind : "";
}

async function responseJson(response) {
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401) window.location.assign("/login?expired=1");
    throw new Error(typeof data?.detail === "string" ? data.detail : `Solicitud no completada (HTTP ${response.status}).`);
  }
  return data;
}

function csrfToken() {
  const row = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith("unifood_csrf="));
  if (!row) return "";
  try { return decodeURIComponent(row.slice("unifood_csrf=".length)); } catch { return ""; }
}

function pageLabel(target, offset, total) {
  const current = Math.floor(offset / PAGE_SIZE) + 1;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  target.textContent = `Página ${current} de ${pages} · ${total} registros`;
}

function fillEmpty(body, columns, message) {
  body.replaceChildren();
  const row = node("tr");
  const cell = node("td", "", message);
  cell.colSpan = columns;
  row.append(cell);
  body.append(row);
}

function appendCell(row, value, className = "") {
  row.append(node("td", className, value));
}

function renderIncidents(items) {
  incidentBody.replaceChildren();
  if (!items.length) {
    fillEmpty(incidentBody, 7, "No hay incidencias para los filtros seleccionados.");
    return;
  }
  for (const item of items) {
    const row = node("tr");
    appendCell(row, item.priority === "critical" ? "Crítica" : item.priority === "high" ? "Alta" : item.priority === "medium" ? "Media" : "Baja");
    appendCell(row, item.status === "open" ? "Abierta" : "Resuelta");
    appendCell(row, item.tenant_name || item.tenant_id);
    appendCell(row, `Pedido ${String(item.order_id || "").slice(0, 8)}`);
    appendCell(row, item.description);
    appendCell(row, dateTime.format(new Date(item.created_at)));
    const actionCell = node("td");
    const action = node("button", "button button-outline support-action", item.status === "open" ? "Resolver" : "Reabrir");
    action.type = "button";
    action.addEventListener("click", () => updateIncident(item.id, item.status === "open" ? "resolved" : "open"));
    actionCell.append(action);
    row.append(actionCell);
    incidentBody.append(row);
  }
}

async function loadIncidents() {
  setStatus(incidentFeedback, "Consultando incidencias…");
  try {
    const params = query(incidentForm, { limit: PAGE_SIZE, offset: incidentOffset });
    const data = await responseJson(await fetch(`${API}/incidents?${params}`, {
      credentials: "same-origin", headers: { Accept: "application/json" },
    }));
    incidentTotal = data.total;
    document.getElementById("incident-count").textContent = String(data.total);
    renderIncidents(data.items || []);
    pageLabel(document.getElementById("incident-page-label"), incidentOffset, incidentTotal);
    document.getElementById("incident-prev").disabled = incidentOffset === 0;
    document.getElementById("incident-next").disabled = incidentOffset + PAGE_SIZE >= incidentTotal;
    document.getElementById("support-updated").textContent = `Actualizado ${dateTime.format(new Date())}`;
    setStatus(incidentFeedback, "Cola de incidencias actualizada.", "success");
  } catch (error) {
    setStatus(incidentFeedback, error.message || "No se pudieron cargar las incidencias.", "warning");
    fillEmpty(incidentBody, 7, "No se pudo cargar la cola. Reintenta la consulta.");
  }
}

async function updateIncident(incidentId, targetStatus) {
  setStatus(incidentFeedback, targetStatus === "resolved" ? "Guardando resolución…" : "Reabriendo incidencia…");
  try {
    const token = csrfToken();
    if (!token) throw new Error("No se encontró el token CSRF. Actualiza la página antes de cambiar el estado.");
    await responseJson(await fetch(`${API}/incidents/${encodeURIComponent(incidentId)}`, {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token, Accept: "application/json" },
      body: JSON.stringify({ status: targetStatus }),
    }));
    await Promise.all([loadIncidents(), loadAudit()]);
    setStatus(incidentFeedback, targetStatus === "resolved" ? "Incidencia resuelta y acción auditada." : "Incidencia reabierta y acción auditada.", "success");
  } catch (error) {
    setStatus(incidentFeedback, error.message || "No se pudo actualizar la incidencia.", "warning");
  }
}

function renderAuditRows(body, items, columns, { platformEvents = false } = {}) {
  body.replaceChildren();
  if (!items.length) {
    fillEmpty(body, columns, "No hay eventos para los filtros seleccionados.");
    return;
  }
  for (const item of items) {
    const row = node("tr");
    appendCell(row, dateTime.format(new Date(item.created_at)));
    if (platformEvents) appendCell(row, item.tenant_name || item.tenant_id || "—");
    appendCell(row, item.actor_user_id || "Sistema");
    appendCell(row, item.action);
    if (platformEvents) appendCell(row, `${item.entity_type || ""} · ${item.entity_id || ""}`);
    appendCell(row, JSON.stringify(item.details || {}));
    body.append(row);
  }
}

async function loadAudit() {
  setStatus(auditFeedback, "Consultando registro de auditoría…");
  try {
    const params = query(auditForm, { limit: PAGE_SIZE, offset: auditOffset });
    const data = await responseJson(await fetch(`${API}/audit?${params}`, {
      credentials: "same-origin", headers: { Accept: "application/json" },
    }));
    auditTotal = Math.max(data.totals?.tenant_events || 0, data.totals?.authentication_events || 0);
    renderAuditRows(auditBody, data.tenant_events || [], 6, { platformEvents: true });
    renderAuditRows(authAuditBody, data.authentication_events || [], 4);
    pageLabel(document.getElementById("audit-page-label"), auditOffset, auditTotal);
    document.getElementById("audit-prev").disabled = auditOffset === 0;
    document.getElementById("audit-next").disabled = auditOffset + PAGE_SIZE >= auditTotal;
    setStatus(auditFeedback, "Registro de auditoría actualizado.", "success");
  } catch (error) {
    setStatus(auditFeedback, error.message || "No se pudo consultar la auditoría.", "warning");
    fillEmpty(auditBody, 6, "No se pudo cargar el registro de concesionarios.");
    fillEmpty(authAuditBody, 4, "No se pudo cargar el registro global de autenticación.");
  }
}

incidentForm.addEventListener("submit", (event) => {
  event.preventDefault();
  incidentOffset = 0;
  loadIncidents();
});
auditForm.addEventListener("submit", (event) => {
  event.preventDefault();
  auditOffset = 0;
  loadAudit();
});
document.getElementById("incident-prev").addEventListener("click", () => {
  incidentOffset = Math.max(0, incidentOffset - PAGE_SIZE);
  loadIncidents();
});
document.getElementById("incident-next").addEventListener("click", () => {
  if (incidentOffset + PAGE_SIZE < incidentTotal) incidentOffset += PAGE_SIZE;
  loadIncidents();
});
document.getElementById("audit-prev").addEventListener("click", () => {
  auditOffset = Math.max(0, auditOffset - PAGE_SIZE);
  loadAudit();
});
document.getElementById("audit-next").addEventListener("click", () => {
  if (auditOffset + PAGE_SIZE < auditTotal) auditOffset += PAGE_SIZE;
  loadAudit();
});
Promise.all([loadIncidents(), loadAudit()]);
