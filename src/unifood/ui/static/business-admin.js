const API = "/api/v1";
const state = { principal: null, establishments: [], establishmentId: "", categories: [], products: [], batches: [] };
const el = (id) => document.getElementById(id);
let resourceRequest = 0;

function node(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined && text !== null) item.textContent = String(text);
  return item;
}

function csrfToken() {
  const row = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith("unifood_csrf="));
  if (!row) return "";
  try { return decodeURIComponent(row.slice("unifood_csrf=".length)); } catch { return ""; }
}

class AdminRequestError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function api(path, { method = "GET", body } = {}) {
  const headers = new Headers();
  if (body !== undefined) headers.set("Content-Type", "application/json");
  if (method !== "GET") {
    const token = csrfToken();
    if (!token) throw new AdminRequestError("No se encontró el token CSRF. Actualiza la página antes de guardar.", 403);
    headers.set("X-CSRF-Token", token);
  }
  const response = await fetch(`${API}${path}`, {
    method, headers, credentials: "same-origin",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const result = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401) window.location.assign("/login?expired=1");
    const detail = typeof result?.detail === "string" ? result.detail : `La solicitud no se completó (HTTP ${response.status}).`;
    throw new AdminRequestError(detail, response.status);
  }
  return result;
}

function feedback(target, message, kind = "info") {
  const area = typeof target === "string" ? el(target) : target;
  area.textContent = message || "";
  area.dataset.kind = message ? kind : "";
}

function money(cents) {
  return new Intl.NumberFormat("es-PE", { style: "currency", currency: "PEN" }).format(Number(cents || 0) / 100);
}

function establishPath(suffix = "") {
  if (!state.establishmentId) throw new AdminRequestError("Selecciona primero un establecimiento.", 422);
  return `/admin/establishments/${encodeURIComponent(state.establishmentId)}${suffix}`;
}

function setSelect(select, items, label, selected = "") {
  select.replaceChildren();
  const placeholder = node("option", "", label);
  placeholder.value = "";
  select.append(placeholder);
  for (const item of items) {
    const option = node("option", "", item.name);
    option.value = item.id;
    select.append(option);
  }
  select.value = items.some((item) => item.id === selected) ? selected : "";
}

function recordCard(title, details = []) {
  const article = node("article", "admin-record");
  const content = node("div", "admin-record-copy");
  content.append(node("h4", "", title));
  for (const detail of details) content.append(node("p", "", detail));
  article.append(content);
  return article;
}

function actionButton(label, handler, variant = "button-outline") {
  const button = node("button", `button ${variant} admin-action`, label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

async function loadEstablishments(preferred = "") {
  const list = await api("/admin/establishments");
  state.establishments = Array.isArray(list) ? list : [];
  setSelect(el("establishment-select"), state.establishments, "Elige un establecimiento", preferred);
  if (!state.establishments.length) {
    state.establishmentId = "";
    el("admin-context").textContent = "No hay establecimientos disponibles para esta pertenencia.";
    return;
  }
  const chosen = el("establishment-select").value || state.establishments[0].id;
  el("establishment-select").value = chosen;
  await selectEstablishment(chosen);
}

async function selectEstablishment(id) {
  resourceRequest++;
  state.establishmentId = id || "";
  const establishment = state.establishments.find((item) => item.id === state.establishmentId);
  el("admin-context").textContent = establishment ? `${establishment.name} · ${establishment.address || "Ubicación por definir"}` : "Selecciona un establecimiento.";
  if (!establishment) return;
  el("establishment-name").value = establishment.name || "";
  el("establishment-description").value = establishment.description || "";
  el("establishment-email").value = establishment.contact_email || "";
  el("establishment-phone").value = establishment.phone || "";
  el("establishment-address").value = establishment.address || "";
  el("opening-hours").value = JSON.stringify(establishment.opening_hours || {}, null, 2);
  el("establishment-toggle").textContent = establishment.is_active ? "Suspender ventas" : "Reactivar ventas";
  await loadResourceLists();
}

async function loadResourceLists() {
  const request = ++resourceRequest;
  const establishmentId = state.establishmentId;
  const [categories, products, batches, staff] = await Promise.all([
    api(establishPath("/categories")), api(establishPath("/products")),
    api(establishPath("/batches")), api(establishPath("/staff")),
  ]);
  if (request !== resourceRequest || establishmentId !== state.establishmentId) return;
  state.categories = categories || [];
  state.products = products || [];
  state.batches = batches || [];
  renderCategories();
  renderProducts();
  renderBatches();
  renderStaff(staff || []);
  el("admin-updated").textContent = `Actualizado ${new Intl.DateTimeFormat("es-PE", { timeStyle: "short" }).format(new Date())}`;
}

function renderCategories() {
  const container = el("category-list");
  container.replaceChildren();
  const active = state.categories.filter((category) => category.is_active);
  setSelect(el("product-category"), active, "Sin categoría", el("product-category").value);
  if (!state.categories.length) {
    container.append(node("p", "empty-state", "No hay categorías. Añade una para ordenar la oferta."));
    return;
  }
  for (const category of state.categories) {
    const card = recordCard(category.name, [category.is_active ? "Activa" : "Desactivada"]);
    if (category.is_active) card.append(actionButton("Desactivar", async () => {
      try {
        await api(establishPath(`/categories/${encodeURIComponent(category.id)}`), { method: "PATCH", body: { is_active: false } });
        await loadResourceLists();
        feedback("category-feedback", "Categoría desactivada.", "success");
      } catch (error) { feedback("category-feedback", error.message); }
    }));
    else card.append(actionButton("Reactivar", async () => {
      try {
        await api(establishPath(`/categories/${encodeURIComponent(category.id)}`), { method: "PATCH", body: { is_active: true } });
        await loadResourceLists();
        feedback("category-feedback", "Categoría reactivada.", "success");
      } catch (error) { feedback("category-feedback", error.message); }
    }));
    container.append(card);
  }
}

function resetProductForm() {
  el("product-id").value = "";
  el("product-form").reset();
  el("product-available").checked = true;
  el("product-form-title").textContent = "Añadir producto";
  el("product-cancel-edit").hidden = true;
}

function editProduct(product) {
  el("product-id").value = product.id;
  el("product-name").value = product.name;
  el("product-description").value = product.description || "";
  el("product-price").value = (Number(product.price_cents) / 100).toFixed(2);
  el("product-category").value = product.category_id || "";
  el("product-photo").value = product.photo_url || "";
  el("product-available").checked = Boolean(product.is_available);
  el("product-form-title").textContent = `Editar ${product.name}`;
  el("product-cancel-edit").hidden = false;
  el("product-name").focus();
}

function renderProducts() {
  const container = el("product-list");
  container.replaceChildren();
  if (!state.products.length) {
    container.append(node("p", "empty-state", "Aún no hay productos. Añade una opción para publicar en el menú."));
    return;
  }
  for (const product of state.products) {
    const category = state.categories.find((entry) => entry.id === product.category_id)?.name || "Sin categoría";
    const stateLabel = !product.is_active ? "Desactivado" : product.is_available ? "Disponible para ofrecer" : "No disponible temporalmente";
    const details = [`${category} · ${money(product.price_cents)}`, stateLabel];
    const card = recordCard(product.name, details);
    if (product.photo_url) {
      const image = node("img", "admin-product-photo");
      image.src = product.photo_url;
      image.alt = `Fotografía de ${product.name}`;
      image.loading = "lazy";
      image.width = 96;
      image.height = 72;
      card.prepend(image);
    }
    card.append(actionButton("Editar", () => editProduct(product)));
    if (product.is_active) card.append(actionButton("Desactivar", async () => {
      try {
        await api(establishPath(`/products/${encodeURIComponent(product.id)}`), { method: "DELETE" });
        await loadResourceLists();
        feedback("product-feedback", "Producto desactivado; ya no se ofrecerá en pedidos nuevos.", "success");
      } catch (error) { feedback("product-feedback", error.message); }
    }, "button-quiet"));
    else card.append(actionButton("Reactivar", async () => {
      try {
        await api(establishPath(`/products/${encodeURIComponent(product.id)}`), { method: "PATCH", body: { is_active: true } });
        await loadResourceLists();
        feedback("product-feedback", "Producto reactivado.", "success");
      } catch (error) { feedback("product-feedback", error.message); }
    }));
    container.append(card);
  }
}

function renderBatches() {
  const container = el("batch-list");
  container.replaceChildren();
  if (!state.batches.length) {
    container.append(node("p", "empty-state", "No hay tandas programadas."));
    return;
  }
  for (const batch of state.batches) {
    const start = new Date(batch.starts_at);
    const end = new Date(batch.ends_at);
    const card = recordCard(batch.name, [
      `${new Intl.DateTimeFormat("es-PE", { dateStyle: "medium", timeStyle: "short" }).format(start)} – ${new Intl.DateTimeFormat("es-PE", { dateStyle: "medium", timeStyle: "short" }).format(end)}`,
      batch.max_orders ? `Cupo: ${batch.max_orders} pedidos` : "Sin cupo máximo configurado",
      batch.is_active ? "Activa" : "Desactivada",
    ]);
    card.classList.add("admin-batch-record");
    const inventoryForm = node("form", "admin-inventory-form");
    const productLabel = node("label", "field-group", "Producto");
    const productSelect = node("select", "");
    productSelect.required = true;
    for (const product of state.products.filter((entry) => entry.is_active)) {
      const option = node("option", "", product.name);
      option.value = product.id;
      productSelect.append(option);
    }
    productLabel.append(productSelect);
    const quantityLabel = node("label", "field-group", "Porciones disponibles");
    const quantityInput = node("input", "");
    quantityInput.type = "number";
    quantityInput.min = "0";
    quantityInput.max = "100000";
    quantityInput.required = true;
    const updateInventoryQuantity = () => {
      const line = (batch.inventory || []).find((entry) => entry.product_id === productSelect.value);
      quantityInput.value = line ? String(line.available_quantity) : "0";
    };
    productSelect.addEventListener("change", updateInventoryQuantity);
    updateInventoryQuantity();
    quantityLabel.append(quantityInput);
    const quantityButton = node("button", "button button-outline", "Guardar disponibilidad");
    quantityButton.type = "submit";
    inventoryForm.append(productLabel, quantityLabel, quantityButton);
    const inventorySummary = node("p", "helper-copy", (batch.inventory || []).map((line) => {
      const product = state.products.find((item) => item.id === line.product_id);
      return `${product?.name || "Producto"}: ${line.available_quantity}`;
    }).join(" · ") || "Aún no se han registrado porciones.");
    inventoryForm.prepend(inventorySummary);
    inventoryForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      quantityButton.disabled = true;
      try {
        await api(establishPath(`/batches/${encodeURIComponent(batch.id)}/inventory`), {
          method: "PUT", body: { product_id: productSelect.value, available_quantity: Number(quantityInput.value) },
        });
        await loadResourceLists();
        feedback("batch-feedback", "Disponibilidad registrada.", "success");
      } catch (error) { feedback("batch-feedback", error.message); }
      finally { quantityButton.disabled = false; }
    });
    card.append(inventoryForm);
    if (batch.is_active) card.append(actionButton("Suspender tanda", async () => {
      try {
        await api(establishPath(`/batches/${encodeURIComponent(batch.id)}`), { method: "PATCH", body: { is_active: false } });
        await loadResourceLists();
        feedback("batch-feedback", "Tanda suspendida.", "success");
      } catch (error) { feedback("batch-feedback", error.message); }
    }));
    else card.append(actionButton("Reactivar tanda", async () => {
      try {
        await api(establishPath(`/batches/${encodeURIComponent(batch.id)}`), { method: "PATCH", body: { is_active: true } });
        await loadResourceLists();
        feedback("batch-feedback", "Tanda reactivada.", "success");
      } catch (error) { feedback("batch-feedback", error.message); }
    }));
    container.append(card);
  }
}

function renderStaff(staff) {
  const container = el("staff-list");
  container.replaceChildren();
  if (!staff.length) {
    container.append(node("p", "empty-state", "No hay personal operativo asignado a este establecimiento."));
    return;
  }
  const roleNames = { cashier: "Caja", kitchen: "Cocina", delivery: "Entrega", establishment_admin: "Administrador del establecimiento" };
  for (const person of staff) {
    const card = recordCard(person.display_name, [person.email, roleNames[person.role] || person.role, person.is_active ? "Acceso activo" : "Acceso desactivado"]);
    if (person.is_active) card.append(actionButton("Desactivar acceso", async () => {
      try {
        await api(establishPath(`/staff/${encodeURIComponent(person.user_id)}`), { method: "DELETE" });
        await loadResourceLists();
        feedback("staff-feedback", "El acceso operativo fue desactivado.", "success");
      } catch (error) { feedback("staff-feedback", error.message); }
    }, "button-quiet"));
    container.append(card);
  }
}

function toIso(value) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) throw new Error("Indica una fecha y hora válidas para la tanda.");
  return parsed.toISOString();
}

async function initialize() {
  try {
    state.principal = await api("/auth/me");
    document.body.dataset.role = state.principal.role || "";
    if (state.principal.role !== "tenant_admin") el("new-establishment-form").hidden = true;
    el("admin-context").textContent = state.principal.role === "tenant_admin" ? "Concesionario autorizado" : "Establecimiento autorizado";
    const [establishments, campuses] = await Promise.all([api("/admin/establishments"), api("/catalog/sites")]);
    state.establishments = establishments || [];
    setSelect(el("establishment-select"), state.establishments, "Elige un establecimiento");
    setSelect(el("new-establishment-site"), campuses || [], "Elige un campus");
    if (state.establishments.length) {
      const firstId = state.establishments[0].id;
      el("establishment-select").value = firstId;
      await selectEstablishment(firstId);
    } else {
      feedback("admin-global-feedback", "Tu pertenencia no tiene establecimientos activos. Si administras el concesionario, crea uno en el formulario lateral.", "warning");
      el("admin-global-feedback").hidden = false;
    }
  } catch (error) {
    if (error.status === 403) {
      feedback("admin-global-feedback", "El servidor no autoriza esta sección para tu contexto. Cambia a una pertenencia administrativa habilitada.", "warning");
      el("admin-global-feedback").hidden = false;
    } else {
      feedback("admin-global-feedback", error.message || "No se pudo cargar la administración.", "warning");
      el("admin-global-feedback").hidden = false;
    }
  }
}

el("establishment-select").addEventListener("change", async () => {
  try { await selectEstablishment(el("establishment-select").value); }
  catch (error) { feedback("admin-global-feedback", error.message, "warning"); el("admin-global-feedback").hidden = false; }
});

el("establishment-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    let openingHours;
    try { openingHours = JSON.parse(el("opening-hours").value || "{}"); }
    catch { throw new Error("El horario debe ser JSON válido. Revisa el ejemplo debajo del campo."); }
    const body = {
      name: el("establishment-name").value.trim(),
      description: el("establishment-description").value.trim(),
      contact_email: el("establishment-email").value.trim() || null,
      phone: el("establishment-phone").value.trim() || null,
      address: el("establishment-address").value.trim(),
      opening_hours: openingHours,
    };
    await api(establishPath(), { method: "PATCH", body });
    await loadEstablishments(state.establishmentId);
    feedback("establishment-feedback", "Información del establecimiento guardada.", "success");
  } catch (error) { feedback("establishment-feedback", error.message); }
  finally { button.disabled = false; }
});

el("establishment-toggle").addEventListener("click", async () => {
  const item = state.establishments.find((entry) => entry.id === state.establishmentId);
  if (!item) return;
  const next = !item.is_active;
  if (!window.confirm(next ? "¿Reactivar este establecimiento?" : "Se dejarán de aceptar pedidos nuevos. ¿Suspender ventas en este establecimiento?")) return;
  try {
    await api(establishPath(), { method: "PATCH", body: { is_active: next } });
    await loadEstablishments(state.establishmentId);
    feedback("establishment-feedback", next ? "Establecimiento reactivado." : "Ventas suspendidas.", "success");
  } catch (error) { feedback("establishment-feedback", error.message); }
});

el("new-establishment-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const result = await api("/admin/establishments", { method: "POST", body: {
      site_id: el("new-establishment-site").value,
      slug: el("new-establishment-slug").value.trim(),
      name: el("new-establishment-name").value.trim(),
      address: el("new-establishment-address").value.trim(),
    } });
    el("new-establishment-form").reset();
    await loadEstablishments(result.id);
    feedback("new-establishment-feedback", "Establecimiento creado.", "success");
  } catch (error) { feedback("new-establishment-feedback", error.message); }
  finally { button.disabled = false; }
});

el("category-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    await api(establishPath("/categories"), { method: "POST", body: { name: el("category-name").value.trim() } });
    el("category-form").reset();
    await loadResourceLists();
    feedback("category-feedback", "Categoría añadida.", "success");
  } catch (error) { feedback("category-feedback", error.message); }
  finally { button.disabled = false; }
});

el("product-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const productId = el("product-id").value;
    const body = {
      name: el("product-name").value.trim(),
      description: el("product-description").value.trim(),
      price_cents: Math.round(Number(el("product-price").value) * 100),
      category_id: el("product-category").value || null,
      photo_url: el("product-photo").value.trim() || null,
      is_available: el("product-available").checked,
    };
    await api(establishPath(`/products${productId ? `/${encodeURIComponent(productId)}` : ""}`), { method: productId ? "PATCH" : "POST", body });
    resetProductForm();
    await loadResourceLists();
    feedback("product-feedback", productId ? "Producto actualizado." : "Producto añadido.", "success");
  } catch (error) { feedback("product-feedback", error.message); }
  finally { button.disabled = false; }
});

el("product-cancel-edit").addEventListener("click", resetProductForm);

el("batch-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const maxOrders = el("batch-capacity").value;
    await api(establishPath("/batches"), { method: "POST", body: {
      name: el("batch-name").value.trim(),
      starts_at: toIso(el("batch-start").value),
      ends_at: toIso(el("batch-end").value),
      max_orders: maxOrders ? Number(maxOrders) : null,
    } });
    el("batch-form").reset();
    await loadResourceLists();
    feedback("batch-feedback", "Tanda programada. Registra ahora las porciones de cada producto.", "success");
  } catch (error) { feedback("batch-feedback", error.message); }
  finally { button.disabled = false; }
});

el("staff-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    await api(establishPath("/staff"), { method: "POST", body: {
      email: el("staff-email").value.trim(), role: el("staff-role").value,
    } });
    el("staff-form").reset();
    await loadResourceLists();
    feedback("staff-feedback", "Acceso operativo asignado.", "success");
  } catch (error) { feedback("staff-feedback", error.message); }
  finally { button.disabled = false; }
});

el("admin-refresh").addEventListener("click", async () => {
  const button = el("admin-refresh");
  button.disabled = true;
  try { await loadEstablishments(state.establishmentId); feedback("admin-global-feedback", "Datos actualizados.", "success"); }
  catch (error) { feedback("admin-global-feedback", error.message, "warning"); }
  finally { button.disabled = false; }
});

el("admin-logout").addEventListener("click", async () => {
  const button = el("admin-logout");
  button.disabled = true;
  try {
    await api("/auth/logout", { method: "POST" });
    window.location.assign("/login?logged_out=1");
  } catch (error) {
    if (error.status === 401) { window.location.assign("/login?expired=1"); return; }
    feedback("admin-global-feedback", error.message, "warning");
    el("admin-global-feedback").hidden = false;
    button.disabled = false;
  }
});

initialize();
