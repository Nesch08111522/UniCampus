const API = "/api/v1/reports";
const form = document.getElementById("report-filter-form");
const metricGrid = document.getElementById("report-metric-grid");
const tableBody = document.getElementById("report-table-body");
const feedback = document.getElementById("report-feedback");
const establishmentSelect = document.getElementById("report-establishment");
const productSelect = document.getElementById("report-product");
const metricsSection = document.getElementById("report-metrics");
const exportButton = document.getElementById("report-export");
const scope = window.location.pathname.startsWith("/platform/") ? "platform" : "business";
if (scope === "platform") {
  document.getElementById("report-nav-summary").href = "/platform/dashboard";
  document.getElementById("report-nav-activity").href = "/platform/support";
  document.getElementById("report-nav-activity").textContent = "Soporte y auditoría";
  document.getElementById("report-nav-catalog").href = "/platform/catalog";
  document.getElementById("report-nav-catalog").textContent = "Campus y concesionarios";
  document.getElementById("report-nav-current").href = "/platform/reports";
  document.getElementById("report-nav-current").textContent = "Reportes globales";
}
const dateFormatter = new Intl.DateTimeFormat("es-PE", {
  dateStyle: "medium", timeStyle: "short", timeZone: "America/Lima",
});
const moneyFormatter = new Intl.NumberFormat("es-PE", { style: "currency", currency: "PEN" });
const numberFormatter = new Intl.NumberFormat("es-PE");
let lastReport = null;
let lastReportQuery = null;

function todayInLima() {
  return new Intl.DateTimeFormat("en-CA", {
    year: "numeric", month: "2-digit", day: "2-digit", timeZone: "America/Lima",
  }).format(new Date());
}

function addDays(isoDate, days) {
  const [year, month, day] = isoDate.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day + days));
  return [date.getUTCFullYear(), String(date.getUTCMonth() + 1).padStart(2, "0"), String(date.getUTCDate()).padStart(2, "0")].join("-");
}

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function setFeedback(message, kind = "info") {
  feedback.textContent = message;
  feedback.dataset.kind = message ? kind : "";
}

function queryFromForm() {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData(form).entries()) {
    if (String(value).trim()) params.set(key, String(value).trim());
  }
  return params;
}

async function readResponse(response) {
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401) window.location.assign("/login?expired=1");
    const message = typeof payload?.detail === "string"
      ? payload.detail
      : `La consulta no se completó (HTTP ${response.status}).`;
    throw new Error(message);
  }
  return payload;
}

function setOptions(select, firstLabel, items, getLabel) {
  const current = select.value;
  select.replaceChildren(new Option(firstLabel, ""));
  for (const item of items) {
    const option = new Option(getLabel(item), item.id);
    select.append(option);
  }
  if (Array.from(select.options).some((option) => option.value === current)) select.value = current;
}

async function loadOptions() {
  const params = new URLSearchParams();
  if (establishmentSelect.value) params.set("establishment_id", establishmentSelect.value);
  const query = params.toString();
  const options = await readResponse(await fetch(`${API}/options${query ? `?${query}` : ""}`, {
    credentials: "same-origin", headers: { Accept: "application/json" },
  }));
  setOptions(establishmentSelect, "Todos los permitidos", options.establishments || [], (item) =>
    scope === "platform" && item.tenant_name ? `${item.tenant_name} · ${item.name}` : item.name);
  setOptions(productSelect, "Todos los productos", options.products || [], (item) =>
    `${item.name}${item.establishment_name ? ` · ${item.establishment_name}` : ""}`);
  if (options.truncated) setFeedback("La lista de filtros es extensa; usa establecimiento para acotar los productos.", "warning");
}

function appendMetric(label, value, source) {
  const article = node("article", "report-metric");
  article.append(node("span", "report-metric-label", label));
  article.append(node("strong", "report-metric-value", value));
  article.append(node("span", "report-metric-source", source));
  metricGrid.append(article);
}

function renderMetrics(payload) {
  const metrics = payload.metrics;
  metricGrid.replaceChildren();
  appendMetric("Ventas confirmadas", moneyFormatter.format(Number(metrics.sales_cents || 0) / 100), "Pagos confirmados; sin pedidos cancelados ni vencidos");
  appendMetric("Unidades vendidas", numberFormatter.format(metrics.units_sold || 0), "Según las cantidades históricas de cada línea");
  appendMetric("Pedidos con pago confirmado", numberFormatter.format(metrics.paid_orders || 0), "Pedidos únicos con venta incluida");
  appendMetric("Pedidos en el periodo", numberFormatter.format(metrics.orders_count || 0), "Con los filtros de pedido y pago aplicados");
  appendMetric("Preparación promedio", metrics.average_preparation_seconds === null
    ? "Sin datos" : `${numberFormatter.format(Math.round(metrics.average_preparation_seconds / 60))} min`, "Desde inicio de preparación hasta pedido listo");
  appendMetric("Pedidos cancelados", numberFormatter.format(metrics.cancelled_orders || 0), "Estado del pedido: cancelado");
  appendMetric("Pedidos vencidos", numberFormatter.format(metrics.expired_orders || 0), "Reservas que vencieron antes de completarse");
  appendMetric("Excedente en tandas cerradas", numberFormatter.format(metrics.surplus_units || 0), "Unidades aún disponibles; no equivale a desperdicio");
  const definitions = payload.definitions || {};
  document.getElementById("report-definitions").textContent =
    `${definitions.sales || ""} ${definitions.preparation || ""} ${definitions.status_filter || ""}`.trim();
  document.getElementById("report-period-caption").textContent =
    `${payload.period.from_date} a ${payload.period.to_date} · hora local de Lima`;
  document.getElementById("report-scope-caption").textContent =
    payload.scope === "platform" ? "Agregado de plataforma · elegir establecimiento para ver detalle" : "Ámbito autorizado del concesionario";
  document.getElementById("report-updated-at").textContent =
    `Actualizado ${dateFormatter.format(new Date(payload.updated_at))}`;
  exportButton.disabled = false;
  lastReport = payload;
}

function addCell(row, value, className = "") {
  const cell = node("td", className, value);
  row.append(cell);
}

function renderRows(payload) {
  const message = document.getElementById("report-detail-message");
  tableBody.replaceChildren();
  if (payload.scope === "platform" && !payload.filters.establishment_id) {
    const row = node("tr");
    addCell(row, "Selecciona un establecimiento para consultar el detalle operativo.");
    tableBody.append(row);
    message.hidden = true;
    return;
  }
  if (!payload.rows?.length) {
    const row = node("tr");
    const cell = node("td", "", "No hay ventas confirmadas para este periodo y estos filtros.");
    cell.colSpan = 6;
    row.append(cell);
    tableBody.append(row);
    message.hidden = true;
    return;
  }
  for (const item of payload.rows) {
    const row = node("tr");
    addCell(row, item.establishment_name);
    addCell(row, item.batch_name);
    addCell(row, item.product_name);
    addCell(row, numberFormatter.format(item.units_sold), "report-number");
    addCell(row, moneyFormatter.format(Number(item.sales_cents || 0) / 100), "report-number");
    addCell(row, numberFormatter.format(item.orders_count), "report-number");
    tableBody.append(row);
  }
  message.hidden = true;
}

async function loadReport() {
  const applyButton = document.getElementById("report-apply");
  const resetButton = document.getElementById("report-reset");
  applyButton.disabled = true;
  resetButton.disabled = true;
  exportButton.disabled = true;
  metricsSection.setAttribute("aria-busy", "true");
  setFeedback("Consultando indicadores del periodo…", "info");
  try {
    const params = queryFromForm();
    const payload = await readResponse(await fetch(`${API}/summary?${params.toString()}`, {
      credentials: "same-origin", headers: { Accept: "application/json" },
    }));
    renderMetrics(payload);
    renderRows(payload);
    lastReportQuery = params.toString();
    setFeedback("Reporte actualizado con los filtros seleccionados.", "success");
  } catch (error) {
    setFeedback(error.message || "No se pudo consultar el reporte.", "warning");
    metricGrid.replaceChildren(node("p", "empty-state", "No se pudieron cargar los indicadores. Revisa los filtros e inténtalo de nuevo."));
  } finally {
    metricsSection.setAttribute("aria-busy", "false");
    applyButton.disabled = false;
    resetButton.disabled = false;
  }
}

async function exportReport() {
  if (!lastReport || lastReportQuery !== queryFromForm().toString()) {
    setFeedback("Aplica los cambios de filtros antes de exportar.", "warning");
    return;
  }
  exportButton.disabled = true;
  setFeedback("Preparando la exportación protegida…", "info");
  try {
    const response = await fetch(`${API}/export.csv?${queryFromForm().toString()}`, {
      credentials: "same-origin", headers: { Accept: "text/csv" },
    });
    if (!response.ok) await readResponse(response);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = node("a");
    anchor.href = url;
    anchor.download = `unifood-reporte-${lastReport.period.from_date}-${lastReport.period.to_date}.csv`;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
    setFeedback("CSV descargado con el mismo alcance y los mismos filtros del reporte.", "success");
  } catch (error) {
    setFeedback(error.message || "No se pudo exportar el reporte.", "warning");
  } finally {
    exportButton.disabled = false;
  }
}

function initializeDates() {
  const today = todayInLima();
  document.getElementById("report-to-date").value = today;
  document.getElementById("report-from-date").value = addDays(today, -29);
}

establishmentSelect.addEventListener("change", async () => {
  setFeedback("Actualizando productos permitidos…", "info");
  try {
    await loadOptions();
    await loadReport();
  } catch (error) {
    setFeedback(error.message || "No se pudieron cargar los filtros.", "warning");
  }
});
form.addEventListener("submit", (event) => {
  event.preventDefault();
  loadReport();
});
form.addEventListener("reset", () => {
  window.setTimeout(() => {
    initializeDates();
    loadOptions().then(loadReport).catch((error) => setFeedback(error.message, "warning"));
  }, 0);
});
form.addEventListener("input", () => {
  if (lastReportQuery !== queryFromForm().toString()) {
    exportButton.disabled = true;
    setFeedback("Hay filtros sin aplicar; actualiza el reporte antes de descargarlo.", "info");
  }
});
form.addEventListener("change", () => {
  if (lastReportQuery !== queryFromForm().toString()) {
    exportButton.disabled = true;
    setFeedback("Hay filtros sin aplicar; actualiza el reporte antes de descargarlo.", "info");
  }
});
productSelect.addEventListener("change", loadReport);
document.getElementById("report-order-status").addEventListener("change", loadReport);
document.getElementById("report-payment-status").addEventListener("change", loadReport);
exportButton.addEventListener("click", exportReport);

if (scope === "platform") {
  document.getElementById("reports-back-link").href = "/platform/dashboard";
  document.getElementById("reports-scope-label").textContent = "Administración SaaS";
} else {
  document.getElementById("reports-back-link").href = "/business/dashboard";
  document.getElementById("reports-scope-label").textContent = "Administración del concesionario";
}
initializeDates();
loadOptions().then(loadReport).catch((error) => {
  setFeedback(error.message || "No se pudieron cargar los filtros de reportes.", "warning");
  metricGrid.replaceChildren(node("p", "empty-state", "No se pudo cargar el alcance autorizado."));
});
