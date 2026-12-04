from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role
from unifood.persistence.database import set_rls_context
from unifood.persistence.models import (
    AuditEvent,
    AuthAuditEvent,
    OrderIncident,
    Tenant,
)
from unifood.processor.authentication_service import AuthenticatedPrincipal

_LIMA = ZoneInfo("America/Lima")
_MAX_PAGE_SIZE = 100
_MAX_OFFSET = 100_000
_MAX_DATE_RANGE_DAYS = 366
_AUDIT_DETAIL_KEYS = frozenset({
    "from_date", "to_date", "establishment_id", "product_id", "status",
    "payment_status", "row_count", "changed_fields", "previous_status",
    "new_status", "role_code", "permission_code", "reason_code",
})


class SupportError(Exception):
    pass


class SupportForbidden(SupportError):
    pass


class SupportNotFound(SupportError):
    pass


class SupportInvalid(SupportError):
    pass


@dataclass(frozen=True)
class _SupportScope:
    role: Role
    tenant_id: UUID | None
    establishment_id: UUID | None

    @property
    def is_platform(self) -> bool:
        return self.role is Role.SAAS_ADMIN


def _authorized_scope(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    tenant_permissions: tuple[str, ...],
    allow_establishment_admin: bool = True,
) -> _SupportScope:
    try:
        role = Role(principal.role) if principal.role is not None else None
    except ValueError:
        role = None

    if role is Role.SAAS_ADMIN:
        if not principal.saas_admin_granted or not principal.has_permission("support:manage"):
            raise SupportForbidden("La gestión global requiere un grant SaaS y support:manage.")
        set_rls_context(
            session,
            user_id=principal.user.id,
            session_token_hash=principal.session.token_hash,
        )
        return _SupportScope(role=role, tenant_id=None, establishment_id=None)

    allowed_roles = {Role.TENANT_ADMIN}
    if allow_establishment_admin:
        allowed_roles.add(Role.ESTABLISHMENT_ADMIN)
    if role not in allowed_roles or not any(
        principal.has_permission(permission) for permission in tenant_permissions
    ):
        raise SupportForbidden("Tu perfil no puede consultar este módulo de soporte.")

    membership = next(
        (item for item in principal.active_memberships if item.id == principal.session.active_membership_id),
        None,
    )
    if membership is None and len(principal.active_memberships) == 1:
        membership = principal.active_memberships[0]
    if membership is None:
        raise SupportForbidden("Selecciona una pertenencia autorizada antes de continuar.")

    allowed_establishments = principal.establishments_by_membership.get(membership.id, ())
    establishment_id = principal.session.active_establishment_id
    if establishment_id is not None and establishment_id not in allowed_establishments:
        raise SupportForbidden("El establecimiento activo está fuera de tu ámbito autorizado.")
    if role is Role.ESTABLISHMENT_ADMIN:
        if not allow_establishment_admin:
            raise SupportForbidden("Esta acción requiere administración del concesionario.")
        if establishment_id is None and len(allowed_establishments) == 1:
            establishment_id = allowed_establishments[0]
        if establishment_id is None:
            raise SupportForbidden("Selecciona un establecimiento autorizado.")

    set_rls_context(
        session,
        user_id=principal.user.id,
        tenant_id=membership.tenant_id,
        establishment_id=establishment_id,
        session_token_hash=principal.session.token_hash,
    )
    return _SupportScope(
        role=role,
        tenant_id=membership.tenant_id,
        establishment_id=establishment_id,
    )


def _check_tenant_filter(
    session: Session, scope: _SupportScope, requested_tenant_id: UUID | None
) -> UUID | None:
    if requested_tenant_id is None:
        return scope.tenant_id
    if scope.tenant_id is not None and requested_tenant_id != scope.tenant_id:
        raise SupportNotFound("No se encontró el concesionario dentro de tu ámbito autorizado.")
    if session.scalar(select(Tenant.id).where(Tenant.id == requested_tenant_id)) is None:
        raise SupportNotFound("No se encontró el concesionario dentro de tu ámbito autorizado.")
    return requested_tenant_id


def _incident_statement():
    return (
        select(OrderIncident, Tenant.name)
        .join(Tenant, Tenant.id == OrderIncident.tenant_id)
    )


def _incident_view(
    row: tuple[OrderIncident, str], scope: _SupportScope
) -> dict[str, Any]:
    incident, tenant_name = row
    return {
        "id": str(incident.id),
        "tenant_id": str(incident.tenant_id),
        "tenant_name": tenant_name if scope.is_platform else None,
        "order_id": str(incident.order_id),
        "category": incident.category,
        "priority": incident.priority,
        "description": incident.description,
        "status": incident.status,
        "created_at": incident.created_at,
    }


def list_incidents(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    status: str | None = None,
    priority: str | None = None,
    tenant_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    if status not in {None, "open", "resolved"}:
        raise SupportInvalid("El estado de incidencia no es válido.")
    if priority not in {None, "low", "medium", "high", "critical"}:
        raise SupportInvalid("La prioridad de incidencia no es válida.")
    if not 1 <= limit <= _MAX_PAGE_SIZE or not 0 <= offset <= _MAX_OFFSET:
        raise SupportInvalid("La paginación excede los límites permitidos.")

    with session.begin():
        scope = _authorized_scope(
            session,
            principal,
            tenant_permissions=("incidents:manage",),
            allow_establishment_admin=False,
        )
        effective_tenant = _check_tenant_filter(session, scope, tenant_id)
        conditions: list[Any] = []
        if effective_tenant is not None:
            conditions.append(OrderIncident.tenant_id == effective_tenant)
        if status is not None:
            conditions.append(OrderIncident.status == status)
        if priority is not None:
            conditions.append(OrderIncident.priority == priority)
        count_query = select(func.count(OrderIncident.id)).where(*conditions)
        total = int(session.scalar(count_query) or 0)
        priority_order = case(
            (OrderIncident.priority == "critical", 0),
            (OrderIncident.priority == "high", 1),
            (OrderIncident.priority == "medium", 2),
            else_=3,
        )
        rows = session.execute(
            _incident_statement()
            .where(*conditions)
            .order_by(priority_order, OrderIncident.created_at.desc(), OrderIncident.id)
            .limit(limit)
            .offset(offset)
        ).all()
        return {
            "scope": "platform" if scope.is_platform else "tenant",
            "items": [_incident_view(row, scope) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }


def resolve_incident(
    session: Session,
    principal: AuthenticatedPrincipal,
    incident_id: UUID,
    *,
    target_status: str,
) -> dict[str, Any]:
    if target_status not in {"open", "resolved"}:
        raise SupportInvalid("El estado de incidencia no es válido.")
    with session.begin():
        scope = _authorized_scope(
            session,
            principal,
            tenant_permissions=("incidents:manage",),
            allow_establishment_admin=False,
        )
        incident_query = select(OrderIncident).where(OrderIncident.id == incident_id).with_for_update()
        if scope.tenant_id is not None:
            incident_query = incident_query.where(OrderIncident.tenant_id == scope.tenant_id)
        incident = session.scalar(incident_query)
        if incident is None:
            raise SupportNotFound("No se encontró la incidencia dentro de tu ámbito autorizado.")

        previous_status = incident.status
        if previous_status != target_status:
            incident.status = target_status
            action = "support.incident_resolved" if target_status == "resolved" else "support.incident_reopened"
            details = {
                "incident_id": str(incident.id),
                "tenant_id": str(incident.tenant_id),
                "previous_status": previous_status,
                "new_status": target_status,
            }
            if scope.is_platform:
                session.add(
                    AuthAuditEvent(
                        actor_user_id=principal.user.id,
                        action=action,
                        details=details,
                    )
                )
            else:
                session.add(
                    AuditEvent(
                        tenant_id=incident.tenant_id,
                        actor_user_id=principal.user.id,
                        action=action,
                        entity_type="order_incident",
                        entity_id=str(incident.id),
                        details={
                            "previous_status": previous_status,
                            "new_status": target_status,
                        },
                    )
                )
        session.flush()
        row = session.execute(
            _incident_statement().where(OrderIncident.id == incident.id)
        ).one()
        return _incident_view(row, scope)


def _date_bounds(from_date: date | None, to_date: date | None) -> tuple[datetime | None, datetime | None]:
    if from_date is not None and to_date is not None and from_date > to_date:
        raise SupportInvalid("La fecha inicial no puede ser posterior a la fecha final.")
    if from_date is not None and to_date is not None and (to_date - from_date).days + 1 > _MAX_DATE_RANGE_DAYS:
        raise SupportInvalid("El periodo máximo de auditoría es de 366 días.")
    start = datetime.combine(from_date, time.min, tzinfo=_LIMA).astimezone(UTC) if from_date else None
    end = (
        datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=_LIMA).astimezone(UTC)
        if to_date is not None and to_date < date.max
        else None
    )
    if to_date == date.max:
        raise SupportInvalid("La fecha final no es válida.")
    return start, end


def _safe_details(details: dict[str, object] | None) -> dict[str, object]:
    safe: dict[str, object] = {}
    if not isinstance(details, dict):
        return safe
    for key in _AUDIT_DETAIL_KEYS:
        if key not in details:
            continue
        value = details[key]
        if key == "changed_fields" and isinstance(value, list):
            safe[key] = [item[:64] for item in value[:20] if isinstance(item, str)]
        elif isinstance(value, (str, int, float, bool)) or value is None:
            safe[key] = value if not isinstance(value, str) else value[:256]
    return safe


def _tenant_audit_view(event: AuditEvent, scope: _SupportScope, tenant_name: str | None) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "tenant_id": str(event.tenant_id),
        "tenant_name": tenant_name if scope.is_platform else None,
        "actor_user_id": str(event.actor_user_id) if event.actor_user_id else None,
        "action": event.action,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "details": _safe_details(event.details),
        "created_at": event.created_at,
    }


def _auth_audit_view(event: AuthAuditEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "actor_user_id": str(event.actor_user_id) if event.actor_user_id else None,
        "action": event.action,
        "details": _safe_details(event.details),
        "created_at": event.created_at,
    }


def list_audit_events(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    tenant_id: UUID | None = None,
    action: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    if not 1 <= limit <= _MAX_PAGE_SIZE or not 0 <= offset <= _MAX_OFFSET:
        raise SupportInvalid("La paginación excede los límites permitidos.")
    start, end = _date_bounds(from_date, to_date)
    if action is not None and (not action.strip() or len(action) > 96):
        raise SupportInvalid("El filtro de acción no es válido.")

    with session.begin():
        scope = _authorized_scope(
            session,
            principal,
            tenant_permissions=("staff:manage", "reports:read"),
            allow_establishment_admin=False,
        )
        effective_tenant = _check_tenant_filter(session, scope, tenant_id)
        tenant_conditions: list[Any] = []
        if effective_tenant is not None:
            tenant_conditions.append(AuditEvent.tenant_id == effective_tenant)
        if action is not None:
            tenant_conditions.append(AuditEvent.action == action)
        if start is not None:
            tenant_conditions.append(AuditEvent.created_at >= start)
        if end is not None:
            tenant_conditions.append(AuditEvent.created_at < end)
        tenant_count = int(
            session.scalar(
                select(func.count(AuditEvent.id)).where(*tenant_conditions)
            ) or 0
        )
        tenant_query = select(AuditEvent, Tenant.name).join(
            Tenant, Tenant.id == AuditEvent.tenant_id
        ).where(*tenant_conditions)
        tenant_rows = session.execute(
            tenant_query.order_by(AuditEvent.created_at.desc(), AuditEvent.id)
            .limit(limit).offset(offset)
        ).all()

        authentication_rows: list[AuthAuditEvent] = []
        authentication_count = 0
        if scope.is_platform:
            auth_conditions: list[Any] = []
            if action is not None:
                auth_conditions.append(AuthAuditEvent.action == action)
            if start is not None:
                auth_conditions.append(AuthAuditEvent.created_at >= start)
            if end is not None:
                auth_conditions.append(AuthAuditEvent.created_at < end)
            authentication_count = int(
                session.scalar(
                    select(func.count(AuthAuditEvent.id)).where(*auth_conditions)
                ) or 0
            )
            authentication_rows = list(
                session.scalars(
                    select(AuthAuditEvent)
                    .where(*auth_conditions)
                    .order_by(AuthAuditEvent.created_at.desc(), AuthAuditEvent.id)
                    .limit(limit)
                    .offset(offset)
                ).all()
            )

        return {
            "scope": "platform" if scope.is_platform else "tenant",
            "tenant_events": [
                _tenant_audit_view(event, scope, tenant_name)
                for event, tenant_name in tenant_rows
            ],
            "authentication_events": [
                _auth_audit_view(event) for event in authentication_rows
            ],
            "totals": {
                "tenant_events": tenant_count,
                "authentication_events": authentication_count,
            },
            "limit": limit,
            "offset": offset,
            "period": {
                "from_date": from_date.isoformat() if from_date else None,
                "to_date": to_date.isoformat() if to_date else None,
            },
        }
