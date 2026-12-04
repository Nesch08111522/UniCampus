from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from unifood.controller.admin import router as admin_router
from unifood.controller.auth import router as auth_router
from unifood.controller.catalog import router as catalog_router
from unifood.controller.dashboard_api import router as dashboard_api_router
from unifood.controller.dashboards import router as dashboards_router
from unifood.controller.health import router as health_router
from unifood.controller.orders import router as orders_router
from unifood.controller.reports import router as reports_router
from unifood.controller.support import router as support_router
from unifood.settings import settings

app = FastAPI(
    title="UniFood Campus API",
    version="0.1.0",
    docs_url="/api/docs" if settings.env == "development" else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if settings.env == "development" else None,
)
static_dir = Path(__file__).resolve().parent / "ui" / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/", include_in_schema=False)
def homepage() -> FileResponse:
    return FileResponse(static_dir / "login.html")


@app.get("/catalog", include_in_schema=False)
def catalog_page() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.get("/login", include_in_schema=False)
def login_page() -> FileResponse:
    return FileResponse(static_dir / "login.html")


_HTML_AUTH_PATHS = {
    "/student/dashboard",
    "/cashier/dashboard",
    "/kitchen/dashboard",
    "/delivery/dashboard",
    "/business/dashboard",
    "/business/catalog",
    "/business/reports",
    "/platform/dashboard",
    "/platform/catalog",
    "/platform/reports",
    "/platform/support",
    "/context/select",
}


@app.exception_handler(HTTPException)
async def browser_auth_error(request: Request, exc: HTTPException):
    if request.url.path in _HTML_AUTH_PATHS and exc.status_code in {401, 403}:
        if exc.status_code == 401:
            title = "401 · Inicia sesión"
            message = "Tu sesión no está activa o venció. Inicia sesión para volver a tu espacio autorizado."
            target = "/login"
            action = "Iniciar sesión"
        else:
            title = "403 · Acceso no disponible"
            message = "Tu rol o pertenencia actual no autoriza esta pantalla. No se cambió tu contexto."
            target = "/catalog"
            action = "Volver al catálogo"
        content = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#18332e"><link rel="stylesheet" href="/static/app.css">
<title>{title} | UniFood Campus</title></head><body class="context-page">
<main class="context-card"><p class="eyebrow">UniFood Campus · acceso</p><h1>{title}</h1>
<p>{message}</p><a class="button button-primary" href="{target}">{action}</a></main></body></html>"""
        return HTMLResponse(content, status_code=exc.status_code)
    return await http_exception_handler(request, exc)


app.include_router(health_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(admin_router, prefix="/api/v1")
app.include_router(catalog_router, prefix="/api/v1")
app.include_router(orders_router, prefix="/api/v1")
app.include_router(dashboard_api_router, prefix="/api/v1")
app.include_router(reports_router, prefix="/api/v1")
app.include_router(support_router, prefix="/api/v1")
app.include_router(dashboards_router)
