from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import distinct, extract, func, select
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role
from unifood.logic_rules.order_rules import OrderStatus, PaymentStatus
from unifood.persistence.database import set_rls_context
from unifood.persistence.models import (
    AuditEvent,
    AuthAuditEvent,
    Batch,
    BatchProduct,
    Establishment,
    Order,
    OrderIncident,
    OrderLine,
    Product,
    Tenant,
)
from unifood.processor.authentication_service import AuthenticatedPrincipal


_LIMA = ZoneInfo("America/Lima")
_MAX_REPORT_DAYS = 366
_MAX_REPORT_ROWS = 2_000
_SALES_EXCLUDED_STATUSES = (OrderStatus.CANCELLED.value, OrderStatus.EXPIRED.value)
_PREPARATION_STATUSES = (OrderStatus.READY.value, OrderStatus.DELIVERED.value)


class ReportError(Exception):
    pass


class ReportAuthorizationError(ReportError):
    pass


class ReportNotFound(ReportError):
    pass


class ReportInvalid(ReportError):
    pass


@dataclass(frozen=True)
class ReportFilters:
    from_date: date | None = None
    to_date: date | None = None
    establishment_id: UUID | None = None
    product_id: UUID | None = None
    status: str | None = None
    payment_status: str | None = None


@dataclass(frozen=True)
class _ReportContext:
    role: Role
    tenant_id: UUID | None
    establishment_id: UUID | None


def _authorized_report_context(
    session: Session, principal: AuthenticatedPrincipal
) -> _ReportContext:
    try:
        role = Role(principal.role) if principal.role is not None else None
    except ValueError:
        role = None

    if role is Role.SAAS_ADMIN:
        if not principal.saas_admin_granted or not principal.has_permission("metrics:read"):
            raise ReportAuthorizationError("Los reportes globales requieren un grant SaaS y metrics:read.")
        set_rls_context(
            session,
            user_id=principal.user.id,
            session_token_hash=principal.session.token_hash,
        )
        return _ReportContext(role=role, tenant_id=None, establishment_id=None)

    if role not in {Role.TENANT_ADMIN, Role.ESTABLISHMENT_ADMIN}:
        raise ReportAuthorizationError("Este perfil no puede consultar reportes administrativos.")
    if not principal.has_permission("reports:read"):
        raise ReportAuthorizationError("Se requiere el permiso reports:read.")

    memberships = principal.active_memberships
    membership = next(
        (item for item in memberships if item.id == principal.session.active_membership_id),
        None,
    )
    if membership is None and len(memberships) == 1:
        membership = memberships[0]
    if membership is None:
        raise ReportAuthorizationError("Selecciona una pertenencia autorizada antes de consultar reportes.")

    authorized_establishments = principal.establishments_by_membership.get(membership.id, ())
    establishment_id = principal.session.active_establishment_id
    if establishment_id is not None and establishment_id not in authorized_establishments:
        raise ReportAuthorizationError("El establecimiento activo está fuera de tu ámbito autorizado.")
    if establishment_id is None and len(authorized_establishments) == 1:
        establishment_id = authorized_establishments[0]
    if role is Role.ESTABLISHMENT_ADMIN and establishment_id is None:
        raise ReportAuthorizationError("Selecciona un establecimiento autorizado.")

    set_rls_context(
        session,
        user_id=principal.user.id,
        tenant_id=membership.tenant_id,
        establishment_id=establishment_id,
        session_token_hash=principal.session.token_hash,
    )
    return _ReportContext(
        role=role,
        tenant_id=membership.tenant_id,
        establishment_id=establishment_id,
    )


def _date_window(filters: ReportFilters) -> tuple[date, date, datetime, datetime]:
    today = datetime.now(_LIMA).date()
    start_day = filters.from_date or today - timedelta(days=29)
    end_day = filters.to_date or today
    if start_day > end_day:
        raise ReportInvalid("La fecha inicial no puede ser posterior a la fecha final.")
    if (end_day - start_day).days + 1 > _MAX_REPORT_DAYS:
        raise ReportInvalid("El periodo máximo de consulta es de 366 días.")
    if end_day == date.max:
        raise ReportInvalid("La fecha final no es válida para construir el periodo.")
    start = datetime.combine(start_day, time.min, tzinfo=_LIMA).astimezone(UTC)
    end = datetime.combine(end_day + timedelta(days=1), time.min, tzinfo=_LIMA).astimezone(UTC)
    return start_day, end_day, start, end


def _validate_statuses(filters: ReportFilters) -> None:
    if filters.status is not None and filters.status not in {item.value for item in OrderStatus}:
        raise ReportInvalid("El estado del pedido no es válido.")
    if filters.payment_status is not None and filters.payment_status not in {
        item.value for item in PaymentStatus
    }:
        raise ReportInvalid("El estado del pago no es válido.")


def _scope_filter_ids(
    session: Session,
    context: _ReportContext,
    filters: ReportFilters,
) -> tuple[UUID | None, UUID | None]:
    requested_establishment = filters.establishment_id
    if requested_establishment is not None:
        if context.establishment_id is not None and requested_establishment != context.establishment_id:
            raise ReportNotFound("No se encontró el establecimiento en el contexto autorizado.")
        establishment_statement = select(Establishment.id).where(
            Establishment.id == requested_establishment
        )
        if context.tenant_id is not None:
            establishment_statement = establishment_statement.where(
                Establishment.tenant_id == context.tenant_id
            )
        if session.scalar(establishment_statement) is None:
            raise ReportNotFound("No se encontró el establecimiento en el contexto autorizado.")
    effective_establishment = requested_establishment or context.establishment_id

    if filters.product_id is not None:
        product_statement = select(Product.id).where(Product.id == filters.product_id)
        if context.tenant_id is not None:
            product_statement = product_statement.where(Product.tenant_id == context.tenant_id)
        if effective_establishment is not None:
            product_statement = product_statement.where(
                Product.establishment_id == effective_establishment
            )
        if session.scalar(product_statement) is None:
            raise ReportNotFound("No se encontró el producto en el contexto autorizado.")
    return effective_establishment, filters.product_id


def _order_conditions(
    context: _ReportContext,
    filters: ReportFilters,
    start: datetime,
    end: datetime,
    *,
    effective_establishment: UUID | None,
) -> list[Any]:
    conditions: list[Any] = [Order.created_at >= start, Order.created_at < end]
    if context.tenant_id is not None:
        conditions.append(Order.tenant_id == context.tenant_id)
    if effective_establishment is not None:
        conditions.append(Order.establishment_id == effective_establishment)
    if filters.status is not None:
        conditions.append(Order.status == filters.status)
    if filters.payment_status is not None:
        conditions.append(Order.payment_status == filters.payment_status)
    if filters.product_id is not None:
        contains_product = (
            select(OrderLine.id)
            .where(
                OrderLine.tenant_id == Order.tenant_id,
                OrderLine.order_id == Order.id,
                OrderLine.product_id == filters.product_id,
            )
            .correlate(Order)
            .exists()
        )
        conditions.append(contains_product)
    return conditions


def _sales_conditions(order_conditions: list[Any]) -> list[Any]:
    return [
        *order_conditions,
        Order.payment_status == PaymentStatus.CONFIRMED.value,
        Order.status.notin_(_SALES_EXCLUDED_STATUSES),
    ]


def _metrics(
    session: Session,
    context: _ReportContext,
    filters: ReportFilters,
    *,
    start: datetime,
    end: datetime,
    effective_establishment: UUID | None,
) -> dict[str, int | None]:
    conditions = _order_conditions(
        context,
        filters,
        start,
        end,
        effective_establishment=effective_establishment,
    )
    order_count = int(session.scalar(select(func.count(Order.id)).where(*conditions)) or 0)

    line_sales = (
        select(
            func.coalesce(func.sum(OrderLine.quantity), 0),
            func.coalesce(
                func.sum(OrderLine.quantity * OrderLine.unit_price_cents), 0
            ),
            func.count(distinct(Order.id)),
        )
        .select_from(OrderLine)
        .join(
            Order,
            (Order.tenant_id == OrderLine.tenant_id)
            & (Order.id == OrderLine.order_id),
        )
        .where(*_sales_conditions(conditions))
    )
    if filters.product_id is not None:
        line_sales = line_sales.where(OrderLine.product_id == filters.product_id)
    units_sold, sales_cents, paid_orders = session.execute(line_sales).one()

    cancelled_conditions = [*conditions, Order.status == OrderStatus.CANCELLED.value]
    expired_conditions = [*conditions, Order.status == OrderStatus.EXPIRED.value]
    cancelled_orders = int(
        session.scalar(select(func.count(Order.id)).where(*cancelled_conditions)) or 0
    )
    expired_orders = int(
        session.scalar(select(func.count(Order.id)).where(*expired_conditions)) or 0
    )

    preparation_conditions = [
        *conditions,
        Order.status.in_(_PREPARATION_STATUSES),
        Order.preparation_started_at.is_not(None),
        Order.ready_at.is_not(None),
    ]
    if session.get_bind().dialect.name == "postgresql":
        duration_seconds = extract(
            "epoch", Order.ready_at - Order.preparation_started_at
        )
    else:
        duration_seconds = (
            func.julianday(Order.ready_at) - func.julianday(Order.preparation_started_at)
        ) * 86_400.0
    average_raw = session.scalar(
        select(func.avg(duration_seconds)).where(*preparation_conditions)
    )
    average_preparation = round(float(average_raw)) if average_raw is not None else None

    now = datetime.now(UTC)
    surplus_statement = (
        select(func.coalesce(func.sum(BatchProduct.available_quantity), 0))
        .select_from(BatchProduct)
        .join(
            Batch,
            (Batch.tenant_id == BatchProduct.tenant_id)
            & (Batch.id == BatchProduct.batch_id),
        )
        .where(
            Batch.ends_at >= start,
            Batch.ends_at < end,
            Batch.ends_at <= now,
        )
    )
    if context.tenant_id is not None:
        surplus_statement = surplus_statement.where(Batch.tenant_id == context.tenant_id)
    if effective_establishment is not None:
        surplus_statement = surplus_statement.where(
            Batch.establishment_id == effective_establishment
        )
    if filters.product_id is not None:
        surplus_statement = surplus_statement.where(
            BatchProduct.product_id == filters.product_id
        )
    surplus_units = int(session.scalar(surplus_statement) or 0)

    return {
        "orders_count": order_count,
        "paid_orders": int(paid_orders or 0),
        "sales_cents": int(sales_cents or 0),
        "units_sold": int(units_sold or 0),
        "average_preparation_seconds": average_preparation,
        "cancelled_orders": cancelled_orders,
        "expired_orders": expired_orders,
        "surplus_units": surplus_units,
    }


def _detail_rows(
    session: Session,
    context: _ReportContext,
    filters: ReportFilters,
    *,
    start: datetime,
    end: datetime,
    effective_establishment: UUID | None,
) -> list[dict[str, Any]]:
    conditions = _sales_conditions(
        _order_conditions(
            context,
            filters,
            start,
            end,
            effective_establishment=effective_establishment,
        )
    )
    statement = (
        select(
            Establishment.id,
            Establishment.name,
            Batch.id,
            Batch.name,
            OrderLine.product_id,
            OrderLine.product_name_snapshot,
            func.sum(OrderLine.quantity),
            func.sum(OrderLine.quantity * OrderLine.unit_price_cents),
            func.count(distinct(Order.id)),
        )
        .select_from(OrderLine)
        .join(
            Order,
            (Order.tenant_id == OrderLine.tenant_id)
            & (Order.id == OrderLine.order_id),
        )
        .join(
            Batch,
            (Batch.tenant_id == OrderLine.tenant_id)
            & (Batch.id == OrderLine.batch_id),
        )
        .join(
            Establishment,
            (Establishment.tenant_id == Order.tenant_id)
            & (Establishment.id == Order.establishment_id),
        )
        .where(*conditions)
        .group_by(
            Establishment.id,
            Establishment.name,
            Batch.id,
            Batch.name,
            Batch.starts_at,
            OrderLine.product_id,
            OrderLine.product_name_snapshot,
        )
        .order_by(
            Establishment.name,
            Batch.starts_at,
            OrderLine.product_name_snapshot,
        )
        .limit(_MAX_REPORT_ROWS + 1)
    )
    if filters.product_id is not None:
        statement = statement.where(OrderLine.product_id == filters.product_id)
    rows = session.execute(statement).all()
    if len(rows) > _MAX_REPORT_ROWS:
        raise ReportInvalid("El reporte contiene demasiadas filas; reduce el periodo o agrega filtros.")
    return [
        {
            "establishment_id": str(establishment_id),
            "establishment_name": establishment_name,
            "batch_id": str(batch_id),
            "batch_name": batch_name,
            "product_id": str(product_id),
            "product_name": product_name,
            "units_sold": int(units or 0),
            "sales_cents": int(sales or 0),
            "orders_count": int(orders or 0),
        }
        for (
            establishment_id,
            establishment_name,
            batch_id,
            batch_name,
            product_id,
            product_name,
            units,
            sales,
            orders,
        ) in rows
    ]


def read_report(
    session: Session,
    principal: AuthenticatedPrincipal,
    filters: ReportFilters,
    *,
    record_export: bool = False,
) -> dict[str, Any]:
    _validate_statuses(filters)
    start_day, end_day, start, end = _date_window(filters)
    with session.begin():
        context = _authorized_report_context(session, principal)
        effective_establishment, _ = _scope_filter_ids(session, context, filters)
        metrics = _metrics(
            session,
            context,
            filters,
            start=start,
            end=end,
            effective_establishment=effective_establishment,
        )
        # SaaS gets the global aggregate unless an establishment was explicitly selected.
        rows = (
            _detail_rows(
                session,
                context,
                filters,
                start=start,
                end=end,
                effective_establishment=effective_establishment,
            )
            if context.role is not Role.SAAS_ADMIN or effective_establishment is not None
            else []
        )
        if record_export:
            audit_details: dict[str, object] = {
                "from_date": start_day.isoformat(),
                "to_date": end_day.isoformat(),
                "establishment_id": (
                    str(filters.establishment_id) if filters.establishment_id else None
                ),
                "product_id": str(filters.product_id) if filters.product_id else None,
                "status": filters.status,
                "payment_status": filters.payment_status,
                "row_count": len(rows),
            }
            if context.tenant_id is not None:
                session.add(
                    AuditEvent(
                        tenant_id=context.tenant_id,
                        actor_user_id=principal.user.id,
                        action="report.exported",
                        entity_type="report",
                        entity_id="sales-and-operations",
                        details=audit_details,
                    )
                )
            else:
                session.add(
                    AuthAuditEvent(
                        actor_user_id=principal.user.id,
                        action="reports.platform_exported",
                        details=audit_details,
                    )
                )
        return {
            "scope": "platform" if context.role is Role.SAAS_ADMIN else "tenant",
            "period": {"from_date": start_day.isoformat(), "to_date": end_day.isoformat()},
            "filters": {
                "establishment_id": (
                    str(filters.establishment_id) if filters.establishment_id else None
                ),
                "product_id": str(filters.product_id) if filters.product_id else None,
                "status": filters.status,
                "payment_status": filters.payment_status,
            },
            "definitions": {
                "sales": "Suma de subtotales de líneas de pedidos con pago confirmado; se excluyen cancelados, vencidos y reembolsados.",
                "preparation": "Promedio entre inicio de preparación y pedido listo, para pedidos listos o entregados.",
                "surplus": "Unidades disponibles actualmente en tandas cerradas dentro del periodo; no representa desperdicio alimentario.",
                "status_filter": "El estado del pedido y del pago filtra métricas de pedidos; el excedente solo usa fechas, establecimiento y producto.",
            },
            "metrics": metrics,
            "rows": rows,
            "updated_at": datetime.now(UTC).isoformat(),
        }


def report_options(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    establishment_id: UUID | None = None,
) -> dict[str, Any]:
    with session.begin():
        context = _authorized_report_context(session, principal)
        filter_establishment = establishment_id
        if filter_establishment is not None:
            _scope_filter_ids(
                session,
                context,
                ReportFilters(establishment_id=filter_establishment),
            )
        effective_establishment = filter_establishment or context.establishment_id
        establishment_query = (
            select(Establishment.id, Establishment.name, Tenant.name)
            .join(Tenant, Tenant.id == Establishment.tenant_id)
            .order_by(Tenant.name, Establishment.name)
            .limit(501)
        )
        product_query = (
            select(Product.id, Product.name, Establishment.name, Tenant.name)
            .join(
                Establishment,
                (Establishment.tenant_id == Product.tenant_id)
                & (Establishment.id == Product.establishment_id),
            )
            .join(Tenant, Tenant.id == Product.tenant_id)
            .order_by(Tenant.name, Establishment.name, Product.name)
            .limit(1_001)
        )
        if context.tenant_id is not None:
            establishment_query = establishment_query.where(
                Establishment.tenant_id == context.tenant_id
            )
            product_query = product_query.where(Product.tenant_id == context.tenant_id)
        if effective_establishment is not None:
            establishment_query = establishment_query.where(
                Establishment.id == effective_establishment
            )
            product_query = product_query.where(
                Product.establishment_id == effective_establishment
            )
        establishments = session.execute(establishment_query).all()
        products = session.execute(product_query).all()
        return {
            "establishments": [
                {
                    "id": str(item_id),
                    "name": name,
                    "tenant_name": tenant_name if context.role is Role.SAAS_ADMIN else None,
                }
                for item_id, name, tenant_name in establishments[:500]
            ],
            "products": [
                {
                    "id": str(item_id),
                    "name": name,
                    "establishment_name": establishment_name,
                    "tenant_name": tenant_name if context.role is Role.SAAS_ADMIN else None,
                }
                for item_id, name, establishment_name, tenant_name in products[:1_000]
            ],
            "truncated": len(establishments) > 500 or len(products) > 1_000,
        }
