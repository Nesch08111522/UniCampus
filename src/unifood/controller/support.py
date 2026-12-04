from __future__ import annotations

import hashlib
import hmac
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from unifood.controller.dependencies import CurrentPrincipal
from unifood.controller.support_schemas import IncidentStatusUpdateRequest
from unifood.persistence.database import get_db
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.support_service import (
    SupportForbidden,
    SupportInvalid,
    SupportNotFound,
    list_audit_events,
    list_incidents,
    resolve_incident,
)

router = APIRouter(prefix="/support", tags=["soporte y auditoría"])


def _csrf(principal: AuthenticatedPrincipal, supplied: str | None) -> None:
    if not supplied:
        raise HTTPException(status_code=403, detail="Token CSRF requerido.")
    digest = hashlib.sha256(supplied.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(digest, principal.session.csrf_token_hash):
        raise HTTPException(status_code=403, detail="Token CSRF inválido.")


def _call(operation):
    try:
        return operation()
    except SupportForbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SupportNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SupportInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/incidents")
def get_incidents(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
    incident_status: str | None = Query(default=None, alias="status", pattern="^(open|resolved)$"),
    priority: str | None = Query(default=None, pattern="^(low|medium|high|critical)$"),
    tenant_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
) -> dict[str, object]:
    return _call(lambda: list_incidents(
        session,
        principal,
        status=incident_status,
        priority=priority,
        tenant_id=tenant_id,
        limit=limit,
        offset=offset,
    ))


@router.patch("/incidents/{incident_id}")
def patch_incident(
    incident_id: UUID,
    payload: IncidentStatusUpdateRequest,
    principal: CurrentPrincipal,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _csrf(principal, csrf_header)
    return _call(lambda: resolve_incident(
        session, principal, incident_id, target_status=payload.status
    ))


@router.get("/audit")
def get_audit_events(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    tenant_id: UUID | None = Query(default=None),
    action: str | None = Query(default=None, max_length=96),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
) -> dict[str, object]:
    return _call(lambda: list_audit_events(
        session,
        principal,
        from_date=from_date,
        to_date=to_date,
        tenant_id=tenant_id,
        action=action,
        limit=limit,
        offset=offset,
    ))
