const API = "/api/v1";
const CART_STORAGE_KEY = "unifood.cart.v1";
const PENDING_CHECKOUT_KEY = "unifood.pending-checkout.v1";
const RECENT_ORDER_KEY = "unifood.recent-order.v1";
const AUTH_DESTINATIONS = new Set([
  "/student/dashboard", "/cashier/dashboard", "/kitchen/dashboard",
  "/delivery/dashboard", "/business/dashboard", "/platform/dashboard",
  "/context/select", "/forbidden",
]);
const STATUS_LABELS = {
  reserved: "Reservado",
  pending_payment: "Pendiente de pago",
  enabled: "Habilitado para cocina",
  in_preparation: "En preparación",
  ready: "Listo para recoger",
  delivered: "Entregado",
  cancelled: "Cancelado",
  expired: "Reserva vencida",
};
const PAYMENT_LABELS = {
  pending: "Pago pendiente de registro en el local",
  reconciliation: "Pago en conciliación",
  confirmed: "Pago confirmado",
  rejected: "Pago rechazado",
  refund_pending: "Reembolso pendiente",
  refunded: "Pago reembolsado",
};

class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const state = {
  user: null,
  csrfToken: null,
  sites: [],
  establishments: [],
  menu: [],
  cart: new Map(),
  siteId: "",
  establishmentId: "",
  lastOrderId: "",
  pickupCredential: null,
  pickupQrDataUrl: null,
  pickupCredentialExpiresAt: null,
  pickupCredentialOrderId: "",
  pendingCheckout: null,
  checkoutInFlight: false,
  authMode: "login",
};

const el = (id) => document.getElementById(id);
const siteSelect = el("site-select");
const establishmentSelect = el("establishment-select");
const menuItems = el("menu-items");
const cartItems = el("cart-items");
const authForm = el("auth-form");
const checkoutButton = el("checkout-button");
document.body?.classList?.toggle("account-view", window.location.pathname === "/estudiantes/cuenta");
let menuRequest = 0;
let establishmentsRequest = 0;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function setFeedback(target, message, kind = "error") {
  const node = typeof target === "string" ? el(target) : target;
  node.textContent = message || "";
  node.dataset.kind = message ? kind : "";
}

function readCookie(name) {
  const prefix = `${name}=`;
  const entry = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith(prefix));
  return entry ? decodeURIComponent(entry.slice(prefix.length)) : "";
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const response = await fetch(`${API}${path}`, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  let body = null;
  if (response.status !== 204) {
    try {
      body = await response.json();
    } catch {
      body = null;
    }
  }
  if (!response.ok) {
    const detail = body && body.detail;
    const message = typeof detail === "string"
      ? detail
      : Array.isArray(detail)
        ? detail.map((entry) => entry.msg || "Dato inválido").join(" ")
        : `La solicitud no se pudo completar (HTTP ${response.status}).`;
    throw new ApiError(message, response.status);
  }
  return body;
}

function money(cents) {
  const amount = Number(cents || 0) / 100;
  return new Intl.NumberFormat("es-PE", { style: "currency", currency: "PEN" }).format(amount);
}

function timeRange(start, end) {
  const formatter = new Intl.DateTimeFormat("es-PE", { hour: "2-digit", minute: "2-digit", timeZone: "America/Lima" });
  const first = new Date(start);
  const last = new Date(end);
  if (Number.isNaN(first.getTime()) || Number.isNaN(last.getTime())) return "Horario por confirmar";
  return `${formatter.format(first)}–${formatter.format(last)}`;
}

function createIdempotencyKey() {
  if (globalThis.crypto && typeof globalThis.crypto.randomUUID === "function") return globalThis.crypto.randomUUID();
  const bytes = new Uint8Array(16);
  if (!globalThis.crypto || typeof globalThis.crypto.getRandomValues !== "function") {
    throw new Error("Este navegador no ofrece una fuente segura para preparar el pedido.");
  }
  globalThis.crypto.getRandomValues(bytes);
  return Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
}

function setSelectOptions(select, items, placeholder, selectedValue = "") {
  select.replaceChildren();
  const first = element("option", "", placeholder);
  first.value = "";
  select.append(first);
  for (const item of items) {
    const option = element("option", "", item.name);
    option.value = item.id;
    select.append(option);
  }
  select.value = items.some((item) => item.id === selectedValue) ? selectedValue : "";
}

function renderMenu() {
  menuItems.replaceChildren();
  if (!state.establishmentId) {
    menuItems.append(element("p", "empty-state", "Selecciona una sede y una cafetería para ver sus opciones."));
    return;
  }
  if (state.menu.length === 0) {
    menuItems.append(element("p", "empty-state", "Este local no tiene productos disponibles en una tanda activa."));
    return;
  }
  for (const item of state.menu) {
    const card = element("article", "menu-card");
    if (item.photo_url) {
      try {
        const photoUrl = new URL(item.photo_url, window.location.origin);
        if (["https:", "http:"].includes(photoUrl.protocol)) {
          const photo = element("img", "menu-card-image");
          photo.src = photoUrl.href;
          photo.alt = "";
          photo.loading = "lazy";
          photo.addEventListener("error", () => photo.remove(), { once: true });
          card.append(photo);
        }
      } catch { /* A missing or invalid product photo must not hide the menu. */ }
    }
    const top = element("div", "menu-card-top");
    top.append(element("h3", "", item.name));
    top.append(element("span", "product-price", money(item.price_cents)));
    card.append(top);
    if (item.description) card.append(element("p", "product-description", item.description));
    const batch = element("div", "batch-line");
    batch.append(element("span", "", `${item.batch_name} · ${timeRange(item.starts_at, item.ends_at)}`));
    const available = Math.max(0, Number(item.available_quantity || 0));
    batch.append(element("span", "stock-label", available > 0 ? `${available} disponibles` : "Agotado"));
    card.append(batch);
    const button = element("button", "button button-outline", "Añadir al pedido");
    button.type = "button";
    button.disabled = available < 1 || Boolean(state.pendingCheckout);
    button.setAttribute("aria-label", `Añadir ${item.name} al pedido`);
    button.addEventListener("click", () => changeCart(item, 1));
    card.append(button);
    menuItems.append(card);
  }
}

function cartCount() {
  return [...state.cart.values()].reduce((total, line) => total + line.quantity, 0);
}

function cartTotal() {
  return [...state.cart.values()].reduce((total, line) => total + line.quantity * Number(line.price_cents), 0);
}

function renderCart() {
  cartItems.replaceChildren();
  const count = cartCount();
  el("cart-count").textContent = String(count);
  el("cart-count").setAttribute("aria-label", `${count} ${count === 1 ? "producto" : "productos"}`);
  el("cart-total").textContent = money(cartTotal());
  const pendingForCurrentUser = state.pendingCheckout && state.user?.id === state.pendingCheckout.userId;
  const canOrder = Boolean(state.user?.role === "student" && !state.checkoutInFlight && (pendingForCurrentUser || (state.establishmentId && count > 0 && !state.pendingCheckout)));
  checkoutButton.disabled = !canOrder;
  checkoutButton.textContent = state.pendingCheckout ? "Reintentar reserva" : "Reservar pedido";
  siteSelect.disabled = Boolean(state.pendingCheckout) || state.sites.length === 0;
  establishmentSelect.disabled = Boolean(state.pendingCheckout) || state.establishments.length === 0;
  el("reload-menu").disabled = Boolean(state.pendingCheckout) || !state.establishmentId;
  if (state.cart.size === 0) {
    cartItems.append(element("li", "empty-state", "Tu pedido está vacío. Añade algo del menú."));
  } else {
    for (const [key, line] of state.cart) {
      const item = element("li", "cart-line");
      const name = element("span", "cart-line-name", line.name);
      name.setAttribute("title", line.batch_name);
      const total = element("span", "cart-line-price", money(line.price_cents * line.quantity));
      const controls = element("div", "quantity-controls");
      const remove = element("button", "", "−");
      remove.type = "button";
      remove.disabled = Boolean(state.pendingCheckout);
      remove.setAttribute("aria-label", `Quitar una unidad de ${line.name}`);
      remove.addEventListener("click", () => changeCart(line, -1));
      const quantity = element("output", "", String(line.quantity));
      quantity.setAttribute("aria-label", `Cantidad: ${line.quantity}`);
      const add = element("button", "", "+");
      add.type = "button";
      add.disabled = Boolean(state.pendingCheckout) || line.quantity >= Number(line.available_quantity);
      add.setAttribute("aria-label", `Añadir una unidad de ${line.name}`);
      add.addEventListener("click", () => changeCart(line, 1));
      controls.append(remove, quantity, add);
      item.append(name, total, controls);
      cartItems.append(item);
    }
  }
  if (state.pendingCheckout) {
    setFeedback("checkout-status", pendingForCurrentUser
      ? "La respuesta anterior no confirmó el resultado. Reintenta sin modificar el pedido para conservar la misma clave segura."
      : "Este reintento está vinculado a otra cuenta. Inicia sesión con la cuenta que creó el pedido para continuar.", "warning");
  }
}

function persistCart() {
  try {
    if (state.cart.size === 0) sessionStorage.removeItem(CART_STORAGE_KEY);
    else sessionStorage.setItem(CART_STORAGE_KEY, JSON.stringify({
      site_id: state.siteId,
      establishment_id: state.establishmentId,
      lines: [...state.cart.entries()],
    }));
  } catch {
    setFeedback("global-status", "El navegador no pudo guardar el pedido en esta pestaña. No cierres ni recargues antes de confirmarlo.", "warning");
  }
}

function persistPendingCheckout() {
  try {
    if (!state.pendingCheckout) sessionStorage.removeItem(PENDING_CHECKOUT_KEY);
    else sessionStorage.setItem(PENDING_CHECKOUT_KEY, JSON.stringify(state.pendingCheckout));
  } catch {
    setFeedback("global-status", "No se pudo guardar el intento de reserva en esta pestaña. No recargues; reintenta desde aquí.", "warning");
  }
}

function changeCart(item, delta) {
  if (state.pendingCheckout) return;
  const key = `${item.product_id}:${item.batch_id}`;
  const current = state.cart.get(key);
  const available = Number(item.available_quantity || 0);
  const nextQuantity = (current ? current.quantity : 0) + delta;
  if (nextQuantity > available || nextQuantity > 30) {
    setFeedback("checkout-status", "No hay suficientes unidades disponibles para esa cantidad.");
    return;
  }
  let announcement;
  if (nextQuantity <= 0) {
    state.cart.delete(key);
    announcement = `Se quitó ${item.name} del pedido.`;
  } else {
    state.cart.set(key, { ...item, quantity: nextQuantity });
    announcement = delta > 0
      ? `${item.name} añadido. Cantidad: ${nextQuantity}.`
      : `Se quitó una unidad de ${item.name}. Cantidad: ${nextQuantity}.`;
  }
  persistCart();
  setFeedback("checkout-status", announcement, "info");
  renderCart();
}

function restoreCart() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(CART_STORAGE_KEY) || "[]");
    const lines = Array.isArray(saved) ? saved : saved?.lines;
    if (!Array.isArray(lines)) return;
    if (!Array.isArray(saved)) {
      state.siteId = typeof saved.site_id === "string" ? saved.site_id : "";
      state.establishmentId = typeof saved.establishment_id === "string" ? saved.establishment_id : "";
    }
    for (const [key, line] of lines) {
      if (typeof key === "string" && line && Number.isInteger(line.quantity) && line.quantity > 0 && line.quantity <= 30) {
        state.cart.set(key, line);
      }
    }
  } catch {
    try { sessionStorage.removeItem(CART_STORAGE_KEY); } catch { /* El almacenamiento de sesión puede estar bloqueado. */ }
  }
}

function restorePendingCheckout() {
  try {
    const pending = JSON.parse(sessionStorage.getItem(PENDING_CHECKOUT_KEY) || "null");
    if (pending && typeof pending.key === "string" && pending.key.length >= 8 && pending.key.length <= 128
      && typeof pending.userId === "string" && pending.payload
      && typeof pending.payload.establishment_id === "string" && Array.isArray(pending.payload.lines)) {
      state.pendingCheckout = pending;
    }
  } catch {
    try { sessionStorage.removeItem(PENDING_CHECKOUT_KEY); } catch { /* El almacenamiento de sesión puede estar bloqueado. */ }
  }
}

function renderSession() {
  const signedIn = Boolean(state.user);
  const preview = window.location.pathname === "/catalog" && signedIn && state.user.role !== "student";
  document.body.classList.toggle("catalog-preview", preview);
  el("catalog-preview-banner").hidden = !preview;
  if (preview) el("preview-return").href = state.user.redirect_path || "/empleados";
  el("session-label").textContent = signedIn ? `Hola, ${state.user.display_name}` : "Sesión no iniciada";
  el("login-link").hidden = signedIn;
  el("account-link").hidden = !signedIn || state.user?.role !== "student";
  el("order-history-link").hidden = !signedIn || state.user?.role !== "student";
  el("logout-button").hidden = !signedIn;
  el("logout-button").disabled = state.checkoutInFlight;
  authForm.hidden = signedIn;
  el("account-management").hidden = !signedIn;
  el("account-title").textContent = signedIn ? "Tu cuenta" : (state.authMode === "register" ? "Crea tu cuenta" : "Inicia sesión");
  if (!signedIn && state.cart.size > 0) setFeedback("checkout-status", "Inicia sesión para reservar. Tu selección se conserva en esta pestaña.", "warning");
  renderCart();
}

function clearPickupCredential() {
  state.pickupCredential = null;
  state.pickupQrDataUrl = null;
  state.pickupCredentialExpiresAt = null;
  state.pickupCredentialOrderId = "";
  el("pickup-qr").removeAttribute("src");
  el("pickup-credential").textContent = "";
  el("pickup-credential-expiry").textContent = "";
  el("pickup-credential-view").hidden = true;
}

function showOrder(order) {
  el("order-empty").hidden = true;
  el("order-details").hidden = false;
  el("refresh-order").hidden = false;
  state.lastOrderId = String(order.id || state.lastOrderId);
  if (state.pickupCredentialOrderId && state.pickupCredentialOrderId !== state.lastOrderId) {
    clearPickupCredential();
  }
  el("public-code").textContent = order.public_code || "—";
  const status = order.status || "";
  el("order-status").textContent = STATUS_LABELS[status] || status || "Estado no disponible";
  el("order-payment").textContent = PAYMENT_LABELS[order.payment_status] || "Estado de pago no disponible.";
  const lines = el("order-lines");
  lines.replaceChildren();
  for (const line of order.lines || []) {
    const row = element("li", "order-line");
    row.append(element("span", "", `${line.quantity} × ${line.product_name}`));
    row.append(element("strong", "", money(line.line_total_cents)));
    lines.append(row);
  }
  const canIssueCredential = status === "ready" && order.payment_status === "confirmed";
  el("cancel-order").hidden = status !== "pending_payment" || order.payment_status !== "pending";
  el("credential-panel").hidden = !canIssueCredential;
  el("issue-pickup-credential").hidden = !canIssueCredential;
  if (!canIssueCredential) clearPickupCredential();
  const storedExpiry = state.pickupCredentialExpiresAt
    ? new Date(state.pickupCredentialExpiresAt)
    : null;
  const credentialExpired = Boolean(storedExpiry && !Number.isNaN(storedExpiry.getTime())
    && storedExpiry.getTime() <= Date.now());
  if (credentialExpired) clearPickupCredential();
  if (canIssueCredential && state.pickupCredential && state.pickupCredentialOrderId === state.lastOrderId) {
    el("pickup-qr").src = state.pickupQrDataUrl || "";
    el("pickup-credential").textContent = state.pickupCredential;
    const expiresAt = state.pickupCredentialExpiresAt ? new Date(state.pickupCredentialExpiresAt) : null;
    const formattedExpiry = expiresAt && !Number.isNaN(expiresAt.getTime())
      ? new Intl.DateTimeFormat("es-PE", {
        dateStyle: "medium", timeStyle: "short", timeZone: "America/Lima",
      }).format(expiresAt)
      : "hora no disponible";
    el("pickup-credential-expiry").textContent = `Vence: ${formattedExpiry}. Puedes renovar la credencial si expiró.`;
    el("pickup-credential-view").hidden = false;
    el("issue-pickup-credential").textContent = "Renovar credencial privada";
    setFeedback("tracking-feedback", "Muestra este QR al personal de entrega. El código público no sirve para validar la entrega.", "success");
  } else {
    el("pickup-credential-view").hidden = true;
    el("issue-pickup-credential").textContent = "Generar credencial privada";
    if (status === "ready" && order.payment_status !== "confirmed") {
      setFeedback("tracking-feedback", "El QR requiere que el pedido esté listo y pagado.", "warning");
    } else if (status === "ready") {
      setFeedback("tracking-feedback", credentialExpired
        ? "El QR anterior venció y se ocultó. Genera una credencial nueva para recoger el pedido."
        : "Tu pedido está listo. Genera aquí el QR privado; el código público no sirve para validar la entrega.", "info");
    } else if (status === "delivered") {
      setFeedback("tracking-feedback", "Pedido entregado. La credencial privada quedó invalidada.", "success");
    } else {
      setFeedback("tracking-feedback", "La credencial privada estará disponible cuando el pedido esté listo y el pago confirmado.", "info");
    }
  }
}

async function issuePickupCredential() {
  const orderId = state.lastOrderId;
  const button = el("issue-pickup-credential");
  if (!state.user || !orderId || button.disabled) return;
  if (!window.confirm("Emitir una credencial nueva invalidará cualquier QR anterior de este pedido. ¿Quieres continuar?")) return;

  button.disabled = true;
  button.textContent = "Generando QR…";
  setFeedback("tracking-feedback", "Generando una credencial privada de uso limitado…", "info");
  try {
    const issued = await api(`/orders/${encodeURIComponent(orderId)}/pickup-credential`, {
      method: "POST",
      headers: { "X-CSRF-Token": state.csrfToken || readCookie("unifood_csrf") },
    });
    if (state.lastOrderId !== orderId) return;
    state.pickupCredential = issued.credential;
    state.pickupQrDataUrl = issued.qr_data_url;
    state.pickupCredentialExpiresAt = issued.expires_at;
    state.pickupCredentialOrderId = orderId;
    const order = await api(`/orders/${encodeURIComponent(orderId)}`);
    showOrder(order);
  } catch (error) {
    setFeedback("tracking-feedback", error.message || "No se pudo emitir la credencial. Actualiza el pedido e inténtalo otra vez.", "warning");
  } finally {
    button.disabled = false;
    if (state.lastOrderId === orderId && !el("credential-panel").hidden) {
      button.textContent = state.pickupCredential ? "Renovar credencial privada" : "Generar credencial privada";
    }
  }
}

async function loadOrder(orderId = state.lastOrderId, { silent = false } = {}) {
  if (!state.user || !orderId) return;
  if (!silent) setFeedback("tracking-feedback", "Consultando estado…", "info");
  try {
    const order = await api(`/orders/${encodeURIComponent(orderId)}`);
    if (!state.user || (silent && state.lastOrderId !== orderId)) return;
    showOrder(order);
  } catch (error) {
    setFeedback("tracking-feedback", error instanceof ApiError && error.status === 404
      ? "No se encontró ese pedido para esta cuenta."
      : (error.message || "No se pudo consultar el pedido."));
  }
}

async function cancelOrder() {
  const orderId = state.lastOrderId;
  if (!orderId || !state.user || !window.confirm("¿Cancelar este pedido y liberar la reserva?")) return;
  const button = el("cancel-order");
  button.disabled = true;
  try {
    await api(`/orders/${encodeURIComponent(orderId)}/cancel`, {
      method: "POST", headers: { "X-CSRF-Token": state.csrfToken || readCookie("unifood_csrf") },
    });
    await loadOrder(orderId);
    if (state.establishmentId) await loadMenu(state.establishmentId);
  } catch (error) {
    setFeedback("tracking-feedback", error.message || "No se pudo cancelar el pedido.");
  } finally {
    button.disabled = false;
  }
}

async function loadMenu(establishmentId) {
  const request = ++menuRequest;
  state.establishmentId = establishmentId || "";
  const selectedEstablishment = state.establishments.find((entry) => entry.id === state.establishmentId);
  if (selectedEstablishment) state.siteId = selectedEstablishment.site_id;
  state.menu = [];
  el("reload-menu").disabled = !state.establishmentId;
  menuItems.setAttribute("aria-busy", "true");
  renderMenu();
  if (!state.establishmentId) {
    menuItems.setAttribute("aria-busy", "false");
    renderCart();
    return;
  }
  setFeedback("catalog-status", "Cargando menú…", "info");
  try {
    const response = await api(`/catalog/establishments/${encodeURIComponent(state.establishmentId)}/menu`);
    if (request !== menuRequest) return;
    state.menu = Array.isArray(response.items) ? response.items : [];
    setFeedback("catalog-status", state.menu.length ? `${state.menu.length} opciones en el menú.` : "No hay productos disponibles por ahora.", "info");
    renderMenu();
    renderCart();
  } catch (error) {
    if (request !== menuRequest) return;
    setFeedback("catalog-status", error.message || "No se pudo cargar el menú.");
    menuItems.replaceChildren(element("p", "empty-state", "No se pudo cargar este menú. Comprueba tu conexión y vuelve a actualizar."));
  } finally {
    if (request === menuRequest) menuItems.setAttribute("aria-busy", "false");
  }
}

async function loadEstablishments(siteId, preferredId = "") {
  const request = ++establishmentsRequest;
  state.siteId = siteId || "";
  state.establishments = [];
  establishmentSelect.disabled = true;
  setSelectOptions(establishmentSelect, [], siteId ? "Cargando cafeterías…" : "Selecciona una sede");
  await loadMenu("");
  if (!siteId) return;
  setFeedback("catalog-status", "Cargando cafeterías…", "info");
  try {
    const query = new URLSearchParams({ site_id: siteId });
    const establishments = await api(`/catalog/establishments?${query.toString()}`);
    if (request !== establishmentsRequest) return;
    state.establishments = Array.isArray(establishments) ? establishments : [];
    setSelectOptions(establishmentSelect, state.establishments, "Elige una cafetería", preferredId);
    establishmentSelect.disabled = Boolean(state.pendingCheckout) || state.establishments.length === 0;
    if (state.establishments.length === 0) {
      setFeedback("catalog-status", "No hay cafeterías activas en esta sede.", "info");
      return;
    }
    const selected = establishmentSelect.value || state.establishments[0].id;
    establishmentSelect.value = selected;
    await loadMenu(selected);
  } catch (error) {
    if (request !== establishmentsRequest) return;
    setFeedback("catalog-status", error.message || "No se pudieron cargar las cafeterías.");
    setSelectOptions(establishmentSelect, [], "No se pudieron cargar");
  }
}

async function loadSites() {
  const preferredSiteId = state.siteId;
  const preferredEstablishmentId = state.establishmentId;
  siteSelect.disabled = true;
  try {
    const sites = await api("/catalog/sites");
    state.sites = Array.isArray(sites) ? sites : [];
    setSelectOptions(siteSelect, state.sites, "Elige una sede");
    siteSelect.disabled = Boolean(state.pendingCheckout) || state.sites.length === 0;
    if (state.sites.length === 0) {
      setFeedback("catalog-status", "No hay sedes activas configuradas. Pide al administrador que inicialice el catálogo.", "warning");
      return;
    }
    siteSelect.value = state.sites.some((site) => site.id === preferredSiteId) ? preferredSiteId : state.sites[0].id;
    await loadEstablishments(siteSelect.value, preferredEstablishmentId);
  } catch (error) {
    setFeedback("catalog-status", error.message || "No se pudieron cargar las sedes.");
    setSelectOptions(siteSelect, [], "No se pudieron cargar");
    siteSelect.disabled = true;
  }
}

function buildOrderPayload() {
  return {
    establishment_id: state.establishmentId,
    lines: [...state.cart.values()].map((line) => ({
      product_id: line.product_id,
      batch_id: line.batch_id,
      quantity: line.quantity,
    })),
  };
}

async function checkout() {
  if (!state.user) {
    setFeedback("checkout-status", "Inicia sesión para reservar tu pedido.", "warning");
    el("email").focus();
    return;
  }
  if (state.pendingCheckout) {
    if (state.pendingCheckout.userId !== state.user.id) {
      setFeedback("checkout-status", "Inicia sesión con la cuenta que creó este intento para evitar duplicados.", "warning");
      return;
    }
    await submitPendingCheckout();
    return;
  }
  if (!state.establishmentId || state.cart.size === 0) return;
  try {
    state.pendingCheckout = { key: createIdempotencyKey(), userId: state.user.id, payload: buildOrderPayload() };
    persistPendingCheckout();
  } catch (error) {
    setFeedback("checkout-status", error.message || "No se pudo preparar la reserva.");
    return;
  }
  renderCart();
  renderMenu();
  await submitPendingCheckout();
}

async function submitPendingCheckout() {
  const pending = state.pendingCheckout;
  if (!pending || state.checkoutInFlight || !state.user || pending.userId !== state.user.id) return;
  state.checkoutInFlight = true;
  el("logout-button").disabled = true;
  checkoutButton.disabled = true;
  checkoutButton.textContent = "Enviando…";
  setFeedback("checkout-status", "Solicitando reserva…", "info");
  try {
    const order = await api("/orders", {
      method: "POST",
      headers: {
        "X-CSRF-Token": state.csrfToken || readCookie("unifood_csrf"),
        "Idempotency-Key": pending.key,
      },
      body: JSON.stringify(pending.payload),
    });
    clearPickupCredential();
    state.lastOrderId = order.id;
    try { sessionStorage.setItem(RECENT_ORDER_KEY, order.id); } catch { /* El seguimiento seguirá activo hasta cerrar esta pestaña. */ }
    state.pendingCheckout = null;
    persistPendingCheckout();
    state.cart.clear();
    persistCart();
    renderCart();
    renderMenu();
    setFeedback("checkout-status", order.replayed
      ? "Se recuperó la confirmación anterior. El QR privado se genera cuando el pedido esté listo y pagado."
      : "Reserva confirmada. El QR privado aparecerá cuando el pedido esté listo y pagado.", order.replayed ? "warning" : "success");
    showOrder(order);
    await loadOrder(order.id);
    if (state.establishmentId) await loadMenu(state.establishmentId);
    const behavior = globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
    el("my-order").scrollIntoView({ behavior, block: "start" });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      state.user = null;
      state.csrfToken = null;
      renderSession();
    }
    if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 401 && error.status !== 403) {
      state.pendingCheckout = null;
      persistPendingCheckout();
      renderCart();
      renderMenu();
    }
    if (!(error instanceof ApiError) || error.status >= 500) renderCart();
    setFeedback("checkout-status", error.message || "No se recibió una respuesta. Reintenta con el mismo pedido.");
  } finally {
    state.checkoutInFlight = false;
    el("logout-button").disabled = false;
    if (state.pendingCheckout) {
      checkoutButton.disabled = !state.user || state.pendingCheckout.userId !== state.user.id;
      checkoutButton.textContent = "Reintentar reserva";
    } else {
      renderCart();
    }
  }
}

async function submitAuthentication(event) {
  event.preventDefault();
  setFeedback("auth-feedback", "");
  const form = new FormData(authForm);
  const email = String(form.get("email") || "").trim();
  const password = String(form.get("password") || "");
  const submit = el("auth-submit");
  submit.disabled = true;
  submit.textContent = state.authMode === "register" ? "Creando cuenta…" : "Iniciando sesión…";
  try {
    if (state.authMode === "register") {
      const displayName = String(form.get("display_name") || "").trim();
      await api("/auth/register", {
        method: "POST",
        body: JSON.stringify({ email, display_name: displayName, password }),
      });
    }
    const session = await api("/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email,
        password,
        portal: "student",
        remember_me: Boolean(form.get("remember_me")),
      }),
    });
    state.user = session.user;
    state.csrfToken = session.csrf_token;
    const serverRedirect = session.user.redirect_path;
    const studentPwa = window.location.pathname.startsWith("/estudiantes/");
    if (
      AUTH_DESTINATIONS.has(serverRedirect)
      && serverRedirect !== window.location.pathname
      && !(studentPwa && serverRedirect === "/student/dashboard")
    ) {
      window.location.assign(serverRedirect);
      return;
    }
    el("password").value = "";
    renderSession();
    if (window.location.pathname === "/estudiantes/cuenta") {
      window.location.assign("/estudiantes/");
      return;
    }
    setFeedback("auth-feedback", state.authMode === "register" ? "Cuenta creada e inicio de sesión listo." : "Sesión iniciada.", "success");
    let rememberedOrder = requestedOrderId();
    try { rememberedOrder ||= sessionStorage.getItem(RECENT_ORDER_KEY) || ""; } catch { /* No se requiere almacenamiento para consultar el catálogo. */ }
    if (rememberedOrder) {
      state.lastOrderId = rememberedOrder;
      await loadOrder(rememberedOrder);
    }
  } catch (error) {
    setFeedback("auth-feedback", error.message || "No se pudo iniciar sesión.");
  } finally {
    submit.disabled = false;
    submit.textContent = state.authMode === "register" ? "Crear cuenta e iniciar sesión" : "Iniciar sesión";
  }
}

function requestedOrderId() {
  const value = new URLSearchParams(window.location.search).get("order") || "";
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value) ? value : "";
}

async function restoreSession() {
  state.csrfToken = readCookie("unifood_csrf") || null;
  try {
    const user = await api("/auth/me");
    if (window.location.pathname.startsWith("/estudiantes/") && user.role !== "student") {
      const destination = AUTH_DESTINATIONS.has(user.redirect_path) ? user.redirect_path : "/empleados";
      window.location.replace(destination);
      return;
    }
    state.user = user;
    renderSession();
    let rememberedOrder = requestedOrderId();
    try { rememberedOrder ||= sessionStorage.getItem(RECENT_ORDER_KEY) || ""; } catch { /* Opcional. */ }
    if (rememberedOrder) {
      state.lastOrderId = rememberedOrder;
      await loadOrder(rememberedOrder);
    }
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) {
      setFeedback("global-status", "No se pudo validar la sesión. Actualiza la página o inicia sesión de nuevo.", "warning");
    }
    state.user = null;
    renderSession();
  }
}

async function logout() {
  const button = el("logout-button");
  button.disabled = true;
  try {
    const csrf = state.csrfToken || readCookie("unifood_csrf");
    await api("/auth/logout", { method: "POST", headers: { "X-CSRF-Token": csrf } });
    state.user = null;
    state.csrfToken = null;
    clearPickupCredential();
    state.lastOrderId = "";
    try { sessionStorage.removeItem(RECENT_ORDER_KEY); } catch { /* Opcional. */ }
    el("order-details").hidden = true;
    el("order-empty").hidden = false;
    el("refresh-order").hidden = true;
    el("credential-panel").hidden = true;
    renderSession();
    setFeedback("auth-feedback", "Sesión cerrada.", "success");
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      state.user = null;
      state.csrfToken = null;
      clearPickupCredential();
      renderSession();
      window.location.assign("/estudiantes/?expired=1");
      return;
    }
    setFeedback("global-status", error.message || "No se pudo cerrar la sesión. Vuelve a intentarlo.");
  } finally {
    button.disabled = false;
  }
}

async function updatePassword(event) {
  event.preventDefault();
  const form = new FormData(el("password-change-form"));
  setFeedback("password-change-feedback", "Actualizando contraseña…", "info");
  try {
    const session = await api("/auth/change-password", {
      method: "POST",
      headers: { "X-CSRF-Token": state.csrfToken || readCookie("unifood_csrf") },
      body: JSON.stringify({
        current_password: String(form.get("current_password") || ""),
        new_password: String(form.get("new_password") || ""),
      }),
    });
    state.user = session.user;
    state.csrfToken = session.csrf_token;
    el("current-password").value = "";
    el("new-password").value = "";
    renderSession();
    setFeedback("password-change-feedback", "Contraseña actualizada. Las demás sesiones se cerraron.", "success");
  } catch (error) {
    setFeedback("password-change-feedback", error.message || "No se pudo actualizar la contraseña.");
  }
}

async function deactivateAccount(event) {
  event.preventDefault();
  if (!window.confirm("Se cerrarán tus sesiones y no podrás volver a iniciar sesión. ¿Desactivar la cuenta?")) return;
  const password = String(new FormData(el("deactivate-form")).get("password") || "");
  setFeedback("deactivate-feedback", "Desactivando cuenta…", "info");
  try {
    await api("/auth/deactivate", {
      method: "POST",
      headers: { "X-CSRF-Token": state.csrfToken || readCookie("unifood_csrf") },
      body: JSON.stringify({ password }),
    });
    state.user = null;
    state.csrfToken = null;
    clearPickupCredential();
    state.lastOrderId = "";
    el("deactivate-password").value = "";
    el("order-details").hidden = true;
    el("order-empty").hidden = false;
    el("refresh-order").hidden = true;
    el("credential-panel").hidden = true;
    setAuthMode("login");
    renderSession();
    setFeedback("auth-feedback", "La cuenta fue desactivada y las sesiones revocadas.", "success");
  } catch (error) {
    setFeedback("deactivate-feedback", error.message || "No se pudo desactivar la cuenta.");
  }
}

function setAuthMode(mode) {
  state.authMode = mode;
  const registering = mode === "register";
  el("display-name-group").hidden = !registering;
  el("display-name").required = registering;
  el("account-title").textContent = registering ? "Crea tu cuenta" : "Inicia sesión";
  el("auth-submit").textContent = registering ? "Crear cuenta e iniciar sesión" : "Iniciar sesión";
  el("auth-mode-toggle").textContent = registering ? "Ya tengo una cuenta" : "Crear una cuenta de estudiante";
  el("password").autocomplete = registering ? "new-password" : "current-password";
  el("password").minLength = registering ? 12 : 1;
  el("password-help").textContent = registering
    ? "Usa al menos 12 caracteres. Puedes pegarla o usar un gestor de contraseñas."
    : "Puedes pegarla o usar un gestor de contraseñas.";
  setFeedback("auth-feedback", "");
}

siteSelect.addEventListener("change", async () => {
  if (state.pendingCheckout) {
    const current = state.establishments.find((entry) => entry.id === state.establishmentId);
    siteSelect.value = current?.site_id || "";
    return;
  }
  if (state.cart.size && !window.confirm("Cambiar de sede vaciará el pedido actual. ¿Quieres continuar?")) {
    const current = state.establishments.find((entry) => entry.id === state.establishmentId);
    siteSelect.value = current?.site_id || "";
    return;
  }
  if (state.cart.size) {
    state.cart.clear();
    persistCart();
    setFeedback("checkout-status", "Se vació el pedido al cambiar de sede.", "info");
  }
  await loadEstablishments(siteSelect.value);
});

establishmentSelect.addEventListener("change", async () => {
  if (state.pendingCheckout) {
    establishmentSelect.value = state.establishmentId;
    return;
  }
  const nextId = establishmentSelect.value;
  if (state.cart.size && nextId !== state.establishmentId && !window.confirm("Cambiar de cafetería vaciará el pedido actual. ¿Quieres continuar?")) {
    establishmentSelect.value = state.establishmentId;
    return;
  }
  if (state.cart.size && nextId !== state.establishmentId) {
    state.cart.clear();
    persistCart();
    setFeedback("checkout-status", "Se vació el pedido al cambiar de cafetería.", "info");
  }
  await loadMenu(nextId);
});

el("reload-menu").addEventListener("click", () => loadMenu(state.establishmentId));
el("refresh-order").addEventListener("click", () => loadOrder());
el("cancel-order").addEventListener("click", cancelOrder);
el("issue-pickup-credential").addEventListener("click", issuePickupCredential);
el("auth-mode-toggle").addEventListener("click", () => setAuthMode(state.authMode === "login" ? "register" : "login"));
authForm.addEventListener("submit", submitAuthentication);
el("password-change-form").addEventListener("submit", updatePassword);
el("deactivate-form").addEventListener("submit", deactivateAccount);
checkoutButton.addEventListener("click", checkout);
el("logout-button").addEventListener("click", logout);
window.addEventListener("pagehide", clearPickupCredential, { once: true });
window.setInterval(() => {
  if (document.visibilityState === "visible" && state.user?.role === "student" && state.lastOrderId && !state.pickupCredential) {
    loadOrder(state.lastOrderId, { silent: true });
  }
}, 10000);

setAuthMode(state.authMode);
restoreCart();
restorePendingCheckout();
renderCart();
Promise.all([restoreSession(), loadSites()]);
