const API = "/api/v1";
const el = (id) => document.getElementById(id);

function node(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined && text !== null) item.textContent = String(text);
  return item;
}

function feedback(target, message, kind = "info") {
  const area = typeof target === "string" ? el(target) : target;
  area.textContent = message || "";
  area.dataset.kind = message ? kind : "";
}

function csrfToken() {
  const row = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith("unifood_csrf="));
  if (!row) return "";
  try { return decodeURIComponent(row.slice("unifood_csrf=".length)); } catch { return ""; }
}

async function api(path, { method = "GET", body } = {}) {
  const headers = new Headers();
  if (body !== undefined) headers.set("Content-Type", "application/json");
  if (method !== "GET") {
    const token = csrfToken();
    if (!token) throw new Error("No se encontró el token CSRF. Actualiza la página antes de guardar.");
    headers.set("X-CSRF-Token", token);
  }
  const response = await fetch(`${API}${path}`, { method, headers, credentials: "same-origin", ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
  const result = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401) window.location.assign("/login?expired=1");
    throw new Error(typeof result?.detail === "string" ? result.detail : `La solicitud no se completó (HTTP ${response.status}).`);
  }
  return result;
}

function record(title, details) {
  const card = node("article", "admin-record");
  const copy = node("div", "admin-record-copy");
  copy.append(node("h4", "", title));
  details.forEach((text) => copy.append(node("p", "", text)));
  card.append(copy);
  return card;
}

function action(label, onClick, variant = "button-outline") {
  const button = node("button", `button ${variant} admin-action`, label);
  button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}

async function loadAll() {
  const [campuses, tenants] = await Promise.all([api("/admin/campuses"), api("/admin/tenants")]);
  const campusList = el("campus-list");
  campusList.replaceChildren();
  if (!campuses.length) campusList.append(node("p", "empty-state", "No hay campus registrados."));
  for (const campus of campuses) {
    const card = record(campus.name, [`Código: ${campus.code}`, campus.is_active ? "Disponible en el catálogo" : "Desactivado"]);
    const label = campus.is_active ? "Desactivar" : "Reactivar";
    card.append(action(label, async () => {
      try {
        await api(`/admin/campuses/${encodeURIComponent(campus.id)}`, { method: "PATCH", body: { is_active: !campus.is_active } });
        await loadAll();
        feedback("campus-feedback", campus.is_active ? "Campus desactivado." : "Campus reactivado.", "success");
      } catch (error) { feedback("campus-feedback", error.message); }
    }));
    campusList.append(card);
  }

  const tenantList = el("tenant-list");
  tenantList.replaceChildren();
  if (!tenants.length) tenantList.append(node("p", "empty-state", "No hay concesionarios registrados."));
  for (const tenant of tenants) {
    const card = record(tenant.name, [`Identificador: ${tenant.id}`, tenant.status === "active" ? "Activo" : "Inactivo"]);
    const label = tenant.status === "active" ? "Desactivar" : "Reactivar";
    card.append(action(label, async () => {
      try {
        await api(`/admin/tenants/${encodeURIComponent(tenant.id)}`, { method: "PATCH", body: { status: tenant.status === "active" ? "inactive" : "active" } });
        await loadAll();
        feedback("tenant-feedback", tenant.status === "active" ? "Concesionario desactivado." : "Concesionario reactivado.", "success");
      } catch (error) { feedback("tenant-feedback", error.message); }
    }, tenant.status === "active" ? "button-quiet" : "button-outline"));
    tenantList.append(card);
  }
  el("platform-updated").textContent = `Actualizado ${new Intl.DateTimeFormat("es-PE", { timeStyle: "short" }).format(new Date())}`;
}

el("campus-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    await api("/admin/campuses", { method: "POST", body: { code: el("campus-code").value.trim(), name: el("campus-name").value.trim(), is_active: true } });
    el("campus-form").reset();
    await loadAll();
    feedback("campus-feedback", "Campus creado.", "success");
  } catch (error) { feedback("campus-feedback", error.message); }
  finally { button.disabled = false; }
});

el("tenant-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    await api("/admin/tenants", { method: "POST", body: { name: el("tenant-name").value.trim(), status: el("tenant-status").value } });
    el("tenant-form").reset();
    await loadAll();
    feedback("tenant-feedback", "Concesionario creado.", "success");
  } catch (error) { feedback("tenant-feedback", error.message); }
  finally { button.disabled = false; }
});

el("platform-refresh").addEventListener("click", async () => {
  const button = el("platform-refresh");
  button.disabled = true;
  try { await loadAll(); feedback("platform-global-feedback", "Datos actualizados.", "success"); }
  catch (error) { feedback("platform-global-feedback", error.message, "warning"); }
  finally { button.disabled = false; }
});

el("platform-logout").addEventListener("click", async () => {
  const button = el("platform-logout");
  button.disabled = true;
  try { await api("/auth/logout", { method: "POST" }); window.location.assign("/login?logged_out=1"); }
  catch (error) {
    if (error.status === 401) { window.location.assign("/login?expired=1"); return; }
    feedback("platform-global-feedback", error.message, "warning");
    el("platform-global-feedback").hidden = false;
    button.disabled = false;
  }
});

loadAll().catch((error) => {
  feedback("platform-global-feedback", error.message || "No se pudo cargar la administración de plataforma.", "warning");
  el("platform-global-feedback").hidden = false;
});
