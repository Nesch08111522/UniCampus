from __future__ import annotations

import hashlib
import hmac
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session

from unifood.controller.dependencies import CurrentPrincipal
from unifood.controller.order_schemas import (
    AssistedOrderCreateRequest,
    OrderCreateRequest,
    OrderCreateResponse,
    OrderIncidentCreateRequest,
    OrderIncidentResponse,
    OrderTrackingResponse,
    PickupCredentialResponse,
)
from unifood.logic_rules.access_rules import Role
from unifood.persistence.database import get_db
from unifood.processor.order_service import (
    OrderConflict,
    OrderNotAvailable,
    RequestedLine,
    StockUnavailable,
    create_assisted_order,
    cancel_student_order,
    create_student_order,
    get_student_order,
    issue_pickup_credential as create_pickup_credential,
)
from unifood.processor.dashboard_service import (
    DashboardAuthorizationError,
    DashboardConflict,
    DashboardNotFound,
    report_order_incident,
)

router = APIRouter(prefix="/orders", tags=["pedidos"])


def _require_csrf(principal: CurrentPrincipal, token: str | None) -> None:
    supplied_hash = hashlib.sha256((token or "").encode("utf-8")).hexdigest()
    if not token or not hmac.compare_digest(supplied_hash, principal.session.csrf_token_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token CSRF requerido o inválido.",
        )


@router.post("", response_model=OrderCreateResponse, status_code=status.HTTP_201_CREATED)
def create_order(
    payload: OrderCreateRequest,
    response: Response,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
    principal: CurrentPrincipal,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    session: Session = Depends(get_db),
) -> OrderCreateResponse:
    _require_csrf(principal, csrf_header)
    if principal.role != Role.STUDENT.value or not principal.has_permission("orders:create"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo las cuentas de estudiante pueden realizar este pedido.")
    try:
        result = create_student_order(
            session,
            user_id=principal.user.id,
            establishment_id=payload.establishment_id,
            lines=[
                RequestedLine(
                    product_id=line.product_id,
                    batch_id=line.batch_id,
                    quantity=line.quantity,
                )
                for line in payload.lines
            ],
            idempotency_key=idempotency_key,
        )
    except OrderNotAvailable as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El establecimiento, producto o tanda no está disponible.",
        ) from exc
    except StockUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OrderConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return OrderCreateResponse.model_validate(result.__dict__)


@router.post("/assisted", response_model=OrderCreateResponse, status_code=status.HTTP_201_CREATED)
def create_assisted_order_endpoint(
    payload: AssistedOrderCreateRequest,
    response: Response,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
    principal: CurrentPrincipal,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    session: Session = Depends(get_db),
) -> OrderCreateResponse:
    _require_csrf(principal, csrf_header)
    membership_id = principal.session.active_membership_id
    membership = next(
        (
            item
            for item in principal.active_memberships
            if item.id == membership_id
        ),
        None,
    )
    establishment_id = principal.session.active_establishment_id
    if (
        membership is None
        or establishment_id is None
        or establishment_id not in principal.establishments_by_membership.get(membership.id, ())
        or not principal.has_permission("orders:assisted_create")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El contexto activo no autoriza pedidos asistidos.",
        )

    try:
        result = create_assisted_order(
            session,
            actor_user_id=principal.user.id,
            establishment_id=establishment_id,
            lines=[
                RequestedLine(
                    product_id=line.product_id,
                    batch_id=line.batch_id,
                    quantity=line.quantity,
                )
                for line in payload.lines
            ],
            idempotency_key=idempotency_key,
        )
    except OrderNotAvailable as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El establecimiento, producto o tanda no está disponible.",
        ) from exc
    except StockUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OrderConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return OrderCreateResponse.model_validate(result.__dict__)


@router.post("/{order_id}/cancel")
def cancel_order(
    order_id: UUID,
    principal: CurrentPrincipal,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _require_csrf(principal, csrf_header)
    try:
        result = cancel_student_order(session, user_id=principal.user.id, order_id=order_id)
    except OrderNotAvailable as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pedido no encontrado.") from exc
    except OrderConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return result.__dict__


@router.post(
    "/{order_id}/pickup-credential",
    response_model=PickupCredentialResponse,
)
def issue_pickup_credential_endpoint(
    order_id: UUID,
    response: Response,
    principal: CurrentPrincipal,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    session: Session = Depends(get_db),
) -> PickupCredentialResponse:
    _require_csrf(principal, csrf_header)

    tenant_id = None
    establishment_id = None
    if principal.role == Role.STUDENT.value and principal.has_permission("orders:read_own"):
        pass
    elif principal.role in {
        Role.CASHIER.value,
        Role.TENANT_ADMIN.value,
        Role.ESTABLISHMENT_ADMIN.value,
    } and principal.has_permission("orders:read"):
        membership_id = principal.session.active_membership_id
        membership = next(
            (item for item in principal.active_memberships if item.id == membership_id),
            None,
        )
        establishment_id = principal.session.active_establishment_id
        if (
            membership is None
            or establishment_id is None
            or establishment_id not in principal.establishments_by_membership.get(
                membership.id, ()
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Selecciona un establecimiento autorizado para emitir el QR.",
            )
        tenant_id = membership.tenant_id
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo la persona propietaria o caja autorizada puede emitir esta credencial.",
        )

    try:
        result = create_pickup_credential(
            session,
            user_id=principal.user.id,
            order_id=order_id,
            tenant_id=tenant_id,
            establishment_id=establishment_id,
        )
    except OrderNotAvailable as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pedido no encontrado en el ámbito autorizado.",
        ) from exc
    except OrderConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return PickupCredentialResponse.model_validate(result.__dict__)


@router.post(
    "/{order_id}/incidents",
    response_model=OrderIncidentResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_order_incident(
    order_id: UUID,
    payload: OrderIncidentCreateRequest,
    principal: CurrentPrincipal,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    session: Session = Depends(get_db),
) -> OrderIncidentResponse:
    _require_csrf(principal, csrf_header)
    try:
        result = report_order_incident(
            session,
            principal,
            order_id,
            category=payload.category,
            priority=payload.priority,
            description=payload.description,
        )
    except DashboardAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except DashboardNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DashboardConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return OrderIncidentResponse.model_validate(result)


@router.get("/{order_id}", response_model=OrderTrackingResponse)
def track_order(
    order_id: UUID,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> OrderTrackingResponse:
    result = get_student_order(session, user_id=principal.user.id, order_id=order_id)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pedido no encontrado.")
    return OrderTrackingResponse.model_validate(result)
