from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from unifood.controller.dependencies import require_access, require_context_access
from unifood.logic_rules.access_rules import Role
from unifood.processor.authentication_service import AuthenticatedPrincipal

router = APIRouter(tags=["paneles"])

_ROLE_TITLES = {
    Role.STUDENT: "Estudiante",
    Role.CASHIER: "Caja",
    Role.KITCHEN: "Cocina",
    Role.DELIVERY: "Entrega",
    Role.TENANT_ADMIN: "Administración del concesionario",
    Role.ESTABLISHMENT_ADMIN: "Administración del establecimiento",
    Role.SAAS_ADMIN: "Administración de la plataforma",
}
_ROLE_DESCRIPTIONS = {
    Role.STUDENT: "Revisa tus pedidos recientes y su estado actual.",
    Role.CASHIER: "Consulta los pedidos del establecimiento y registra pagos manuales verificados.",
    Role.KITCHEN: "Prepara en orden los pedidos con pago confirmado de este establecimiento.",
    Role.DELIVERY: "Entrega pedidos listos validando la credencial privada una sola vez.",
    Role.TENANT_ADMIN: "Consulta actividad y ventas registradas de tu concesionario.",
    Role.ESTABLISHMENT_ADMIN: "Consulta actividad y ventas registradas de tu establecimiento.",
    Role.SAAS_ADMIN: "Consulta el alcance global permitido por tu grant SaaS auditado.",
}


def _dashboard_page(principal: AuthenticatedPrincipal) -> HTMLResponse:
    role = Role(principal.role)
    title = escape(_ROLE_TITLES[role])
    description = escape(_ROLE_DESCRIPTIONS[role])
    safe_name = escape(principal.user.display_name)
    safe_context = escape(
        "Contexto autorizado" if role is not Role.SAAS_ADMIN else "Plataforma"
    )
    greeting = "Cola de cocina" if role is Role.KITCHEN else f"Hola, {safe_name}"
    switch_context = bool(principal.active_memberships and not principal.saas_admin_granted)
    work_nav_title = "Cola de preparación" if role is Role.KITCHEN else (
        "Mis pedidos" if role is Role.STUDENT else (
        "Cola de trabajo" if role in {Role.CASHIER, Role.KITCHEN, Role.DELIVERY} else "Actividad"
        )
    )
    work_title = "Cola de preparación" if role is Role.KITCHEN else (
        "Mis pedidos recientes" if role is Role.STUDENT else (
        "Pedidos y tareas" if role in {Role.CASHIER, Role.KITCHEN, Role.DELIVERY} else "Actividad reciente"
        )
    )
    context_link = (
        '<a class="dashboard-nav-link context-switch" href="/context/select">Cambiar de espacio</a>'
        if switch_context
        else ""
    )
    administration_link = (
        '<a class="dashboard-nav-link" href="/business/catalog">Administrar catálogo</a>'
        if role in {Role.TENANT_ADMIN, Role.ESTABLISHMENT_ADMIN}
        else '<a class="dashboard-nav-link" href="/platform/catalog">Campus y concesionarios</a>'
        if role is Role.SAAS_ADMIN
        else ""
    )
    reports_link = (
        '<a class="dashboard-nav-link" href="/business/reports">Reportes de ventas</a>'
        if role in {Role.TENANT_ADMIN, Role.ESTABLISHMENT_ADMIN}
        and principal.has_permission("reports:read")
        else '<a class="dashboard-nav-link" href="/platform/reports">Reportes globales</a>'
        if role is Role.SAAS_ADMIN
        and principal.saas_admin_granted
        and principal.has_permission("metrics:read")
        else ""
    )
    support_link = (
        '<a class="dashboard-nav-link" href="/platform/support">Soporte y auditoría</a>'
        if role is Role.SAAS_ADMIN
        and principal.saas_admin_granted
        and principal.has_permission("support:manage")
        else ""
    )
    business_nav = '''<a class="dashboard-nav-link is-current" href="/business/dashboard">Resumen</a>
        <a class="dashboard-nav-link" href="/business/dashboard#work">Actividad reciente</a>
        <a class="dashboard-nav-link" href="/business/catalog">Gestión de catálogo</a>
        <a class="dashboard-nav-link" href="/business/reports">Reporte de ventas</a>
        <a class="dashboard-nav-link" href="/catalog">Vista previa del catálogo</a>'''
    default_nav = f'''<a class="dashboard-nav-link is-current" href="#overview">Resumen</a>
        <a class="dashboard-nav-link" href="#work">{work_nav_title}</a>
        {administration_link}{reports_link}{support_link}{context_link}
        <a class="dashboard-nav-link" href="/catalog">Volver al catálogo</a>'''
    dashboard_nav = business_nav if role in {Role.TENANT_ADMIN, Role.ESTABLISHMENT_ADMIN} else default_nav
    assisted_order_markup = (
        f'''<section id="assisted-order" class="dashboard-assisted-order" aria-labelledby="assisted-order-title" data-user-id="{escape(str(principal.user.id), quote=True)}" data-establishment-id="{escape(str(principal.session.active_establishment_id), quote=True) if principal.session.active_establishment_id else ""}">
        <div class="section-heading"><div><p class="eyebrow">Atención en caja</p><h2 id="assisted-order-title">Crear pedido asistido</h2></div></div>
        <p class="helper-copy">Registra el pedido frente al cliente. El servidor volverá a validar disponibilidad, precios, permisos y el contexto activo.</p>
        <form id="assisted-order-form" class="admin-form">
          <div class="admin-form-grid">
            <div class="field-group"><label for="assisted-product">Producto disponible</label><select id="assisted-product" required><option value="">Cargando menú…</option></select></div>
            <div class="field-group"><label for="assisted-quantity">Cantidad</label><input id="assisted-quantity" type="number" min="1" max="30" value="1" required></div>
          </div>
          <button id="assisted-order-submit" class="button button-primary" type="submit">Registrar pedido asistido</button>
          <p id="assisted-order-feedback" class="form-feedback" role="status" aria-live="polite"></p>
        </form>
      </section>'''
        if role is Role.CASHIER
        else ""
    )
    role_value = escape(role.value, quote=True)
    content = f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#18332e">
  <meta name="description" content="Panel operativo UniFood Campus: {description}">
  <title>{title} | UniFood Campus</title>
  <link rel="stylesheet" href="/static/app.css?v=20261206b">
  <script defer src="/static/dashboard.js?v=20261206c"></script>
</head>
<body class="dashboard-page" data-role="{role_value}">
  <a class="skip-link" href="#dashboard-main">Saltar al contenido</a>
  <header class="site-header dashboard-header">
    <a class="brand" href="/catalog" aria-label="UniFood Campus, catálogo">
      <span class="brand-mark" aria-hidden="true"><span>UF</span></span>
      <span class="brand-name">UniFood <span>Campus</span></span>
    </a>
    <nav class="primary-nav dashboard-top-nav" aria-label="Navegación de panel">
      <a href="/catalog">Catálogo</a>
      {context_link}
    </nav>
    <div class="session-area">
      <span class="session-label">{safe_name} · {safe_context}</span>
      <button id="logout-button" class="button button-quiet" type="button">Cerrar sesión</button>
    </div>
  </header>
  <div class="dashboard-layout">
    <aside class="dashboard-rail" aria-label="Secciones del panel">
      <p class="dashboard-rail-label">ESPACIO ACTIVO</p>
      <p class="dashboard-role-name">{title}</p>
      <nav class="dashboard-nav" aria-label="Navegación secundaria">
        {dashboard_nav}
      </nav>
      <p class="dashboard-rail-note">Tus datos se consultan dentro del ámbito autorizado por el servidor.</p>
      </aside>
    <main id="dashboard-main" class="dashboard-main">
      <section id="overview" class="dashboard-intro" aria-labelledby="dashboard-title">
        <div>
          <p class="eyebrow">{title} · UniFood Campus</p>
          <h1 id="dashboard-title">{greeting}</h1>
          <p class="dashboard-lede">{description}</p>
          <p id="active-context" class="context-caption">{safe_context}</p>
        </div>
        <div class="dashboard-actions">
          <span id="updated-at" class="updated-at">Cargando datos…</span>
          <button id="refresh-dashboard" class="button button-outline" type="button">Actualizar</button>
        </div>
      </section>
      <section class="dashboard-metrics-section" aria-labelledby="metrics-title">
        <div class="section-heading">
          <div>
            <p class="eyebrow">Datos de PostgreSQL</p>
            <h2 id="metrics-title">Indicadores</h2>
          </div>
        </div>
        <div id="dashboard-metrics" class="dashboard-metrics" aria-busy="true"></div>
      </section>
      {assisted_order_markup}
      <section id="work" class="dashboard-work-section" aria-labelledby="work-title">
        <div class="section-heading">
          <div>
            <p class="eyebrow">Operación</p>
          <h2 id="work-title">{work_title}</h2>
          </div>
          <span id="work-count" class="count-badge" aria-label="Pedidos en la lista">—</span>
        </div>
        <div id="dashboard-alert" class="dashboard-alert" role="status" aria-live="polite" hidden></div>
        <div id="dashboard-orders" class="dashboard-work-list" aria-busy="true">
          <p class="empty-state">Cargando información operativa…</p>
        </div>
      </section>
      <p id="dashboard-feedback" class="form-feedback" role="status" aria-live="polite"></p>
    </main>
  </div>
  <footer class="site-footer dashboard-footer">
    <p>UniFood Campus · Panel de {title}</p>
    <p>La credencial privada de recojo no se muestra en los tableros. Solicita al estudiante que la presente al entregar.</p>
  </footer>
</body>
</html>"""
    return HTMLResponse(content)


@router.get("/student/dashboard", response_class=HTMLResponse)
def student_dashboard(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(allowed_roles=(Role.STUDENT.value,), required_permissions=("orders:read_own",))),
    ],
) -> HTMLResponse:
    return _dashboard_page(principal)


@router.get("/cashier/dashboard", response_class=HTMLResponse)
def cashier_dashboard(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(allowed_roles=(Role.CASHIER.value,), required_permissions=("orders:read",))),
    ],
) -> HTMLResponse:
    return _dashboard_page(principal)


@router.get("/kitchen/dashboard", response_class=HTMLResponse)
def kitchen_dashboard(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(allowed_roles=(Role.KITCHEN.value,), required_permissions=("kds:read", "orders:read"))),
    ],
) -> HTMLResponse:
    return _dashboard_page(principal)


@router.get("/delivery/dashboard", response_class=HTMLResponse)
def delivery_dashboard(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(allowed_roles=(Role.DELIVERY.value,), required_permissions=("pickup:validate", "orders:read"))),
    ],
) -> HTMLResponse:
    return _dashboard_page(principal)


@router.get("/business/dashboard", response_class=HTMLResponse)
def business_dashboard(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(
            allowed_roles=(Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value),
            required_permissions=("orders:read", "reports:read"),
        )),
    ],
    ) -> HTMLResponse:
    return _dashboard_page(principal)


@router.get("/business/catalog", response_class=HTMLResponse)
def business_catalog_page(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(
            allowed_roles=(Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value),
            required_permissions=("catalog:manage",),
        )),
    ],
) -> FileResponse:
    page = Path(__file__).resolve().parent.parent / "ui" / "static" / "business-admin.html"
    return FileResponse(page)


@router.get("/business/reports", response_class=HTMLResponse)
def business_reports_page(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(
            allowed_roles=(Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value),
            required_permissions=("reports:read",),
        )),
    ],
) -> FileResponse:
    page = Path(__file__).resolve().parent.parent / "ui" / "static" / "reports.html"
    return FileResponse(page)


@router.get("/platform/dashboard", response_class=HTMLResponse)
def platform_dashboard(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(
            allowed_roles=(Role.SAAS_ADMIN.value,),
            required_permissions=("tenants:manage", "metrics:read"),
        )),
    ],
    ) -> HTMLResponse:
    return _dashboard_page(principal)


@router.get("/platform/catalog", response_class=HTMLResponse)
def platform_catalog_page(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(
            allowed_roles=(Role.SAAS_ADMIN.value,),
            required_permissions=("campuses:manage",),
        )),
    ],
) -> FileResponse:
    page = Path(__file__).resolve().parent.parent / "ui" / "static" / "platform-admin.html"
    return FileResponse(page)


@router.get("/platform/reports", response_class=HTMLResponse)
def platform_reports_page(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(
            allowed_roles=(Role.SAAS_ADMIN.value,),
            required_permissions=("metrics:read",),
        )),
    ],
) -> FileResponse:
    if not principal.saas_admin_granted:
        raise HTTPException(status_code=403, detail="Se requiere un grant SaaS activo.")
    page = Path(__file__).resolve().parent.parent / "ui" / "static" / "reports.html"
    return FileResponse(page)


@router.get("/platform/support", response_class=HTMLResponse)
def platform_support_page(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_access(
            allowed_roles=(Role.SAAS_ADMIN.value,),
            required_permissions=("support:manage",),
        )),
    ],
) -> FileResponse:
    if not principal.saas_admin_granted:
        raise HTTPException(status_code=403, detail="Se requiere un grant SaaS activo.")
    page = Path(__file__).resolve().parent.parent / "ui" / "static" / "platform-support.html"
    return FileResponse(page)


@router.get("/context/select", response_class=HTMLResponse)
def context_selection_page(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_context_access)],
) -> HTMLResponse:
    options: list[str] = []
    for membership in principal.active_memberships:
        role_codes = principal.membership_roles.get(
            membership.id, frozenset({membership.role})
        )
        if len(role_codes) != 1:
            continue
        role_code = next(iter(role_codes))
        try:
            role_title = _ROLE_TITLES[Role(role_code)]
        except (ValueError, KeyError):
            continue
        establishment_ids = principal.establishments_by_membership.get(membership.id, ())
        if role_code == Role.TENANT_ADMIN.value or not establishment_ids:
            establishment_ids = (None,)
        for establishment_id in establishment_ids:
            scope_label = (
                f"establecimiento {str(establishment_id)[:8]}"
                if establishment_id
                else f"concesionario {str(membership.tenant_id)[:8]}"
            )
            establishment_attribute = (
                escape(str(establishment_id), quote=True) if establishment_id else ""
            )
            options.append(
                f'<option value="{escape(str(membership.id), quote=True)}" '
                f'data-establishment-id="{establishment_attribute}">{escape(role_title)} · {escape(scope_label)}</option>'
            )
    if not options:
        options.append('<option value="" disabled selected>No hay contextos operativos disponibles</option>')

    safe_name = escape(principal.user.display_name)
    cancel_target = principal.redirect_path
    if cancel_target in {"/context/select", "/forbidden"}:
        cancel_target = "/catalog"
    cancel_href = escape(cancel_target, quote=True)
    content = f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#18332e">
  <title>Selecciona tu espacio | UniFood Campus</title>
  <link rel="stylesheet" href="/static/app.css">
</head>
<body class="context-page">
  <a class="skip-link" href="#context-main">Saltar al contenido</a>
  <main id="context-main" class="context-card">
    <a class="brand" href="/catalog" aria-label="UniFood Campus, catálogo">
      <span class="brand-mark" aria-hidden="true"><span>UF</span></span>
      <span class="brand-name">UniFood <span>Campus</span></span>
    </a>
    <p class="eyebrow">Tu acceso, tu contexto</p>
    <h1>Selecciona tu espacio de trabajo</h1>
    <p>Hola, {safe_name}. Elige una pertenencia o establecimiento que ya está autorizado para tu cuenta. El servidor verificará la selección antes de cambiar tu sesión.</p>
    <form id="context-form" class="auth-form context-switch">
      <div class="field-group">
        <label for="membership">Función y establecimiento</label>
        <select id="membership" required>{''.join(options)}</select>
      </div>
      <button id="context-submit" class="button button-primary button-wide" type="submit">Continuar</button>
      <p id="context-status" class="form-feedback" role="status" aria-live="polite"></p>
    </form>
    <a class="context-cancel" href="{cancel_href}">Volver sin cambiar el espacio</a>
  </main>
  <script>
    const safePaths = new Set([
      "/student/dashboard", "/cashier/dashboard", "/kitchen/dashboard",
      "/delivery/dashboard", "/business/dashboard", "/platform/dashboard",
      "/context/select", "/forbidden"
    ]);
    const csrfCookie = () => document.cookie.split(";").map((part) => part.trim())
      .find((part) => part.startsWith("unifood_csrf="))?.slice("unifood_csrf=".length) || "";
    document.getElementById("context-form").addEventListener("submit", async (event) => {{
      event.preventDefault();
      const submit = document.getElementById("context-submit");
      const status = document.getElementById("context-status");
      const selected = document.getElementById("membership").selectedOptions[0];
      submit.disabled = true;
      status.textContent = "Verificando pertenencia…";
      try {{
        const response = await fetch("/api/v1/auth/select-context", {{
          method: "POST",
          credentials: "same-origin",
          headers: {{
            "Content-Type": "application/json",
            "X-CSRF-Token": decodeURIComponent(csrfCookie()),
          }},
          body: JSON.stringify({{
            membership_id: selected.value,
            establishment_id: selected.dataset.establishmentId || null,
          }}),
        }});
        const result = await response.json().catch(() => ({{}}));
        if (response.status === 401) {{ window.location.assign("/login?expired=1"); return; }}
        if (!response.ok) throw new Error(result.detail || "No se pudo seleccionar ese contexto autorizado.");
        const destination = result.user?.redirect_path;
        if (!safePaths.has(destination)) throw new Error("El servidor devolvió un destino de navegación no reconocido.");
        window.location.assign(destination);
      }} catch (error) {{
        status.textContent = error.message || "No se pudo cambiar el espacio.";
        submit.disabled = false;
      }}
    }});
  </script>
</body>
</html>"""
    return HTMLResponse(content)


@router.get("/forbidden", response_class=HTMLResponse)
def forbidden_page() -> HTMLResponse:
    content = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/static/app.css"><title>403 · Acceso no disponible | UniFood Campus</title></head>
<body class="context-page"><main class="context-card"><p class="eyebrow">403 · Acceso no disponible</p>
<h1>No se puede resolver tu espacio</h1><p>Tu sesión no tiene un rol operativo único o una pertenencia activa. Contacta al administrador del concesionario para revisar tus accesos.</p>
<a class="button button-primary" href="/login">Volver a iniciar sesión</a></main></body></html>"""
    return HTMLResponse(content, status_code=403)
