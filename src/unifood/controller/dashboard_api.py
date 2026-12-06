from __future__ import annotations

import hashlib
import hmac
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from unifood.controller.dashboard_schemas import (
    KitchenTransitionRequest,
    ManualPaymentRequest,
    ManualPaymentReconciliationRequest,
    ManualPaymentRejectionRequest,
    ManualRefundRequest,
    OperationalOrderDetailResponse,
    PickupValidationRequest,
)
from unifood.controller.dependencies import CurrentPrincipal, require_access
from unifood.logic_rules.access_rules import Role
from unifood.persistence.database import get_db
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.order_service import OrderConflict, OrderNotAvailable, cancel_assisted_order
from unifood.processor.dashboard_service import (
    DashboardAuthorizationError,
    DashboardConflict,
    DashboardNotFound,
    advance_kitchen_order,
    get_dashboard_summary,
    get_operational_order_details,
    validate_pickup,
)
from unifood.processor.payment_service import (
    confirm_manual_payment,
    get_payment_history,
    list_payment_reconciliations,
    reconcile_manual_payment,
    reject_manual_payment,
    request_manual_refund,
)

router = APIRouter(prefix="/dashboard", tags=["paneles"])

_Cashier = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(allowed_roles=(Role.CASHIER.value,), required_permissions=("payments:confirm",))),
]
_CashierRejecter = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(allowed_roles=(Role.CASHIER.value,), required_permissions=("payments:reject",))),
]
_AssistedOrderCanceller = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(allowed_roles=(Role.CASHIER.value,), required_permissions=("orders:assisted_create",))),
]
_PaymentReader = Annotated[
    AuthenticatedPrincipal,
    Depends(
        require_access(
            allowed_roles=(Role.CASHIER.value, Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value),
            required_permissions=("payments:read",),
        )
    ),
]
_PaymentReconciler = Annotated[
    AuthenticatedPrincipal,
    Depends(
        require_access(
            allowed_roles=(Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value),
            required_permissions=("payments:reconcile",),
        )
    ),
]
_RefundRequester = Annotated[
    AuthenticatedPrincipal,
    Depends(
        require_access(
            allowed_roles=(Role.CASHIER.value, Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value),
            required_permissions=("refunds:request",),
        )
    ),
]
_Kitchen = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(allowed_roles=(Role.KITCHEN.value,), required_permissions=("orders:advance_preparation",))),
]
_Delivery = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(allowed_roles=(Role.DELIVERY.value,), required_permissions=("pickup:validate",))),
]
_OperationalOrderReader = Annotated[
    AuthenticatedPrincipal,
    Depends(
        require_access(
            allowed_roles=(
                Role.CASHIER.value,
                Role.DELIVERY.value,
                Role.TENANT_ADMIN.value,
                Role.ESTABLISHMENT_ADMIN.value,
            ),
            required_permissions=("orders:read",),
        )
    ),
]


def _check_csrf(principal: AuthenticatedPrincipal, token: str | None) -> None:
    if not token:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token CSRF requerido.")
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(token_hash, principal.session.csrf_token_hash):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token CSRF inválido.")


def _translate_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DashboardAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, DashboardNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DashboardConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="No se pudo completar la operación.")


@router.get("")
def dashboard_summary(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return get_dashboard_summary(session, principal)
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.get("/orders/{order_id}", response_model=OperationalOrderDetailResponse)
def operational_order_detail(
    order_id: UUID,
    principal: _OperationalOrderReader,
    session: Session = Depends(get_db),
) -> OperationalOrderDetailResponse:
    try:
        result = get_operational_order_details(session, principal, order_id)
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc
    return OperationalOrderDetailResponse.model_validate(result)


@router.post("/orders/{order_id}/payment")
def register_manual_payment(
    order_id: UUID,
    payload: ManualPaymentRequest,
    principal: _Cashier,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _check_csrf(principal, csrf_header)
    try:
        return confirm_manual_payment(
            session,
            principal,
            order_id,
            method=payload.method,
            amount_cents=payload.amount_cents,
            external_reference=payload.external_reference,
        )
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.post("/orders/{order_id}/payment/reject")
def reject_payment(
    order_id: UUID,
    payload: ManualPaymentRejectionRequest,
    principal: _CashierRejecter,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _check_csrf(principal, csrf_header)
    try:
        return reject_manual_payment(
            session,
            principal,
            order_id,
            method=payload.method,
            amount_cents=payload.amount_cents,
            reason=payload.reason,
            external_reference=payload.external_reference,
        )
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.post("/orders/{order_id}/cancel")
def cancel_assisted_order_endpoint(
    order_id: UUID,
    principal: _AssistedOrderCanceller,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _check_csrf(principal, csrf_header)
    try:
        result = cancel_assisted_order(session, actor_user_id=principal.user.id, order_id=order_id)
    except OrderNotAvailable as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pedido asistido no encontrado.") from exc
    except (OrderConflict, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return result.__dict__


@router.get("/orders/{order_id}/payments")
def payment_history(
    order_id: UUID,
    principal: _PaymentReader,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return get_payment_history(session, principal, order_id)
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.post("/orders/{order_id}/refund-requests", status_code=status.HTTP_201_CREATED)
def create_refund_request(
    order_id: UUID,
    payload: ManualRefundRequest,
    principal: _RefundRequester,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _check_csrf(principal, csrf_header)
    try:
        return request_manual_refund(session, principal, order_id, reason=payload.reason)
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.get("/payments/reconciliation")
def payment_reconciliation_queue(
    principal: _PaymentReconciler,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return list_payment_reconciliations(session, principal)
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.post("/orders/{order_id}/payments/reconcile")
def reconcile_payment(
    order_id: UUID,
    payload: ManualPaymentReconciliationRequest,
    principal: _PaymentReconciler,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _check_csrf(principal, csrf_header)
    try:
        return reconcile_manual_payment(
            session,
            principal,
            order_id,
            payment_attempt_id=payload.payment_attempt_id,
            outcome=payload.outcome,
            reason=payload.reason,
        )
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.post("/orders/{order_id}/preparation")
def update_preparation_status(
    order_id: UUID,
    payload: KitchenTransitionRequest,
    principal: _Kitchen,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _check_csrf(principal, csrf_header)
    try:
        return advance_kitchen_order(session, principal, order_id, next_status=payload.next_status)
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc


@router.post("/orders/{order_id}/delivery")
def deliver_order(
    order_id: UUID,
    payload: PickupValidationRequest,
    principal: _Delivery,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    _check_csrf(principal, csrf_header)
    try:
        return validate_pickup(
            session,
            principal,
            order_id,
            credential=payload.credential.get_secret_value(),
        )
    except (DashboardAuthorizationError, DashboardNotFound, DashboardConflict) as exc:
        raise _translate_error(exc) from exc
