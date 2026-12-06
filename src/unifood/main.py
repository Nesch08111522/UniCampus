from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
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
def homepage() -> RedirectResponse:
    return RedirectResponse("/estudiantes/", status_code=307)


@app.get("/estudiantes", include_in_schema=False)
def student_portal_redirect() -> RedirectResponse:
    return RedirectResponse("/estudiantes/", status_code=307)


@app.get("/estudiantes/", include_in_schema=False)
def student_portal() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.get("/estudiantes/cuenta", include_in_schema=False)
def student_account_page() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.get("/estudiantes/manifest.webmanifest", include_in_schema=False)
def student_manifest() -> FileResponse:
    return FileResponse(
        static_dir / "student-manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/estudiantes/service-worker.js", include_in_schema=False)
def student_service_worker() -> FileResponse:
    return FileResponse(
        static_dir / "student-service-worker.js",
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/estudiantes/",
        },
    )


@app.get("/empleados", include_in_schema=False)
def employee_portal() -> FileResponse:
    return FileResponse(static_dir / "login.html")


@app.get("/restaurantes", include_in_schema=False)
def restaurants_portal() -> RedirectResponse:
    return RedirectResponse("/empleados", status_code=307)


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
        student_space = request.url.path == "/student/dashboard"
        if exc.status_code == 401:
            title = "401 · Inicia sesión"
            message = "Tu sesión no está activa o venció. Inicia sesión para volver a tu espacio autorizado."
            target = "/estudiantes/" if student_space else "/empleados"
            action = "Entrar como estudiante" if student_space else "Entrar como personal"
        else:
            title = "403 · Acceso no disponible"
            message = "Tu rol o pertenencia actual no autoriza esta pantalla. No se cambió tu contexto."
            target = "/estudiantes/" if student_space else "/empleados"
            action = "Volver al portal estudiantil" if student_space else "Volver al acceso del personal"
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
