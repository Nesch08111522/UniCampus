from __future__ import annotations

import csv
import io
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from unifood.controller.dependencies import CurrentPrincipal
from unifood.logic_rules.access_rules import Role
from unifood.persistence.database import get_db
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.reporting_service import (
    ReportAuthorizationError,
    ReportError,
    ReportFilters,
    ReportInvalid,
    ReportNotFound,
    read_report,
    report_options,
)

router = APIRouter(prefix="/reports", tags=["reportes"])


def _require_report_access(principal: CurrentPrincipal) -> AuthenticatedPrincipal:
    if (
        principal.role == Role.SAAS_ADMIN.value
        and principal.saas_admin_granted
        and principal.has_permission("metrics:read")
    ):
        return principal
    if (
        principal.role in {Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value}
        and principal.has_permission("reports:read")
    ):
        return principal
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No tienes permiso para consultar reportes administrativos.",
    )


_ReportReader = Annotated[
    AuthenticatedPrincipal,
    Depends(_require_report_access),
]


def _translate_error(exc: ReportError) -> HTTPException:
    if isinstance(exc, ReportAuthorizationError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ReportNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ReportInvalid):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=500, detail="No se pudo completar el reporte.")


def _filters(
    from_date: date | None,
    to_date: date | None,
    establishment_id: UUID | None,
    product_id: UUID | None,
    order_status: str | None,
    payment_status: str | None,
) -> ReportFilters:
    return ReportFilters(
        from_date=from_date,
        to_date=to_date,
        establishment_id=establishment_id,
        product_id=product_id,
        status=order_status,
        payment_status=payment_status,
    )


def _csv_text(value: object) -> str:
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _csv_response(report: dict[str, object]) -> Response:
    output = io.StringIO(newline="")
    writer = csv.writer(output, dialect="excel", lineterminator="\r\n")
    metrics = report["metrics"]
    period = report["period"]
    writer.writerow(["Indicador", "Valor", "Unidad"])
    writer.writerow(["Periodo desde", period["from_date"], "fecha local America/Lima"])
    writer.writerow(["Periodo hasta", period["to_date"], "fecha local America/Lima"])
    writer.writerow(["Ventas confirmadas", metrics["sales_cents"], "céntimos de sol"])
    writer.writerow(["Unidades vendidas", metrics["units_sold"], "unidades"])
    writer.writerow(["Pedidos con pago confirmado", metrics["paid_orders"], "pedidos"])
    writer.writerow(["Pedidos cancelados", metrics["cancelled_orders"], "pedidos"])
    writer.writerow(["Pedidos vencidos", metrics["expired_orders"], "pedidos"])
    writer.writerow([
        "Tiempo medio de preparación",
        metrics["average_preparation_seconds"]
        if metrics["average_preparation_seconds"] is not None
        else "",
        "segundos",
    ])
    writer.writerow([
        "Excedente disponible en tandas cerradas",
        metrics["surplus_units"],
        "unidades; no equivale a desperdicio",
    ])
    writer.writerow([])
    writer.writerow([
        "Establecimiento",
        "Tanda",
        "Producto",
        "Unidades vendidas",
        "Ventas (céntimos)",
        "Pedidos",
    ])
    for row in report["rows"]:
        writer.writerow([
            _csv_text(row["establishment_name"]),
            _csv_text(row["batch_name"]),
            _csv_text(row["product_name"]),
            row["units_sold"],
            row["sales_cents"],
            row["orders_count"],
        ])

    content = output.getvalue().encode("utf-8-sig")
    start = period["from_date"]
    end = period["to_date"]
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="unifood-reporte-{start}-{end}.csv"',
            "Cache-Control": "no-store, private",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/summary")
def report_summary(
    principal: _ReportReader,
    session: Session = Depends(get_db),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    establishment_id: UUID | None = Query(default=None),
    product_id: UUID | None = Query(default=None),
    order_status: str | None = Query(default=None, alias="status"),
    payment_status: str | None = Query(default=None),
) -> dict[str, object]:
    try:
        return read_report(
            session,
            principal,
            _filters(
                from_date,
                to_date,
                establishment_id,
                product_id,
                order_status,
                payment_status,
            ),
        )
    except (ReportAuthorizationError, ReportNotFound, ReportInvalid) as exc:
        raise _translate_error(exc) from exc


@router.get("/options")
def report_filter_options(
    principal: _ReportReader,
    session: Session = Depends(get_db),
    establishment_id: UUID | None = Query(default=None),
) -> dict[str, object]:
    try:
        return report_options(session, principal, establishment_id=establishment_id)
    except (ReportAuthorizationError, ReportNotFound, ReportInvalid) as exc:
        raise _translate_error(exc) from exc


@router.get("/export.csv")
def report_export_csv(
    principal: _ReportReader,
    session: Session = Depends(get_db),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    establishment_id: UUID | None = Query(default=None),
    product_id: UUID | None = Query(default=None),
    order_status: str | None = Query(default=None, alias="status"),
    payment_status: str | None = Query(default=None),
) -> Response:
    try:
        report = read_report(
            session,
            principal,
            _filters(
                from_date,
                to_date,
                establishment_id,
                product_id,
                order_status,
                payment_status,
            ),
            record_export=True,
        )
    except (ReportAuthorizationError, ReportNotFound, ReportInvalid) as exc:
        raise _translate_error(exc) from exc
    return _csv_response(report)
