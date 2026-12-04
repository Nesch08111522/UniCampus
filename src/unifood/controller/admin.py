from __future__ import annotations

import hashlib
import hmac
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from unifood.controller.admin_schemas import (
    BatchCreate,
    BatchInventoryWrite,
    BatchPatch,
    CampusPatch,
    CampusWrite,
    CategoryCreate,
    CategoryPatch,
    EstablishmentCreate,
    EstablishmentPatch,
    ProductCreate,
    ProductPatch,
    StaffCreate,
    TenantWrite,
    TenantPatch,
)
from unifood.controller.dependencies import CurrentPrincipal, require_access
from unifood.logic_rules.access_rules import Role
from unifood.persistence.database import get_db
from unifood.processor.authentication_service import AuthenticatedPrincipal
from unifood.processor.catalog_admin import (
    AdminConflict,
    AdminForbidden,
    AdminInvalid,
    AdminNotFound,
    create_establishment,
    create_staff,
    create_tenant,
    deactivate_establishment,
    deactivate_product,
    deactivate_staff,
    list_batches,
    list_campuses,
    list_categories,
    list_establishments,
    list_products,
    list_staff,
    list_tenants,
    patch_tenant,
    patch_establishment,
    save_batch,
    save_campus,
    save_category,
    save_product,
    set_batch_inventory,
)

router = APIRouter(prefix="/admin", tags=["administración de catálogo"])
_BusinessAdmin = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(
        allowed_roles=(Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value),
        required_permissions=("catalog:manage",),
    )),
]
_SaasAdmin = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(
        allowed_roles=(Role.SAAS_ADMIN.value,), required_permissions=("tenants:manage",)
    )),
]
_CampusAdmin = Annotated[
    AuthenticatedPrincipal,
    Depends(require_access(
        allowed_roles=(Role.SAAS_ADMIN.value,), required_permissions=("campuses:manage",)
    )),
]


def _csrf(principal: AuthenticatedPrincipal, supplied: str | None) -> None:
    if not supplied:
        raise HTTPException(status_code=403, detail="Token CSRF requerido.")
    digest = hashlib.sha256(supplied.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(digest, principal.session.csrf_token_hash):
        raise HTTPException(status_code=403, detail="Token CSRF inválido.")


def _call(operation):
    try:
        return operation()
    except AdminForbidden as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except AdminNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdminConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdminInvalid as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/tenants")
def get_tenants(principal: _SaasAdmin, session: Session = Depends(get_db)):
    return _call(lambda: list_tenants(session, principal))


@router.post("/tenants", status_code=status.HTTP_201_CREATED)
def post_tenant(
    payload: TenantWrite,
    principal: _SaasAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: create_tenant(session, principal, payload.model_dump()))


@router.patch("/tenants/{tenant_id}")
def patch_tenant_route(
    tenant_id: UUID,
    payload: TenantPatch,
    principal: _SaasAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: patch_tenant(session, principal, tenant_id, payload.model_dump(exclude_unset=True)))


@router.get("/campuses")
def get_campuses(principal: _CampusAdmin, session: Session = Depends(get_db)):
    return _call(lambda: list_campuses(session, principal))


@router.post("/campuses", status_code=status.HTTP_201_CREATED)
def post_campus(
    payload: CampusWrite,
    principal: _CampusAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_campus(session, principal, payload.model_dump()))


@router.patch("/campuses/{campus_id}")
def patch_campus(
    campus_id: UUID,
    payload: CampusPatch,
    principal: _CampusAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_campus(session, principal, payload.model_dump(exclude_unset=True), campus_id))


@router.get("/establishments")
def get_establishments(principal: _BusinessAdmin, session: Session = Depends(get_db)):
    return _call(lambda: list_establishments(session, principal))


@router.post("/establishments", status_code=status.HTTP_201_CREATED)
def post_establishment(
    payload: EstablishmentCreate,
    principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: create_establishment(session, principal, payload.model_dump()))


@router.patch("/establishments/{establishment_id}")
def patch_establishment_route(
    establishment_id: UUID,
    payload: EstablishmentPatch,
    principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: patch_establishment(session, principal, establishment_id, payload.model_dump(exclude_unset=True)))


@router.delete("/establishments/{establishment_id}")
def disable_establishment_route(
    establishment_id: UUID,
    principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: deactivate_establishment(session, principal, establishment_id))


@router.get("/establishments/{establishment_id}/categories")
def get_categories(establishment_id: UUID, principal: _BusinessAdmin, session: Session = Depends(get_db)):
    return _call(lambda: list_categories(session, principal, establishment_id))


@router.post("/establishments/{establishment_id}/categories", status_code=status.HTTP_201_CREATED)
def post_category(
    establishment_id: UUID, payload: CategoryCreate, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_category(session, principal, establishment_id, payload.model_dump()))


@router.patch("/establishments/{establishment_id}/categories/{category_id}")
def patch_category(
    establishment_id: UUID, category_id: UUID, payload: CategoryPatch, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_category(session, principal, establishment_id, payload.model_dump(exclude_unset=True), category_id))


@router.get("/establishments/{establishment_id}/products")
def get_products(establishment_id: UUID, principal: _BusinessAdmin, session: Session = Depends(get_db)):
    return _call(lambda: list_products(session, principal, establishment_id))


@router.post("/establishments/{establishment_id}/products", status_code=status.HTTP_201_CREATED)
def post_product(
    establishment_id: UUID, payload: ProductCreate, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_product(session, principal, establishment_id, payload.model_dump()))


@router.patch("/establishments/{establishment_id}/products/{product_id}")
def patch_product(
    establishment_id: UUID, product_id: UUID, payload: ProductPatch, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_product(session, principal, establishment_id, payload.model_dump(exclude_unset=True), product_id))


@router.delete("/establishments/{establishment_id}/products/{product_id}")
def disable_product_route(
    establishment_id: UUID, product_id: UUID, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: deactivate_product(session, principal, establishment_id, product_id))


@router.get("/establishments/{establishment_id}/batches")
def get_batches(establishment_id: UUID, principal: _BusinessAdmin, session: Session = Depends(get_db)):
    return _call(lambda: list_batches(session, principal, establishment_id))


@router.post("/establishments/{establishment_id}/batches", status_code=status.HTTP_201_CREATED)
def post_batch(
    establishment_id: UUID, payload: BatchCreate, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_batch(session, principal, establishment_id, payload.model_dump()))


@router.patch("/establishments/{establishment_id}/batches/{batch_id}")
def patch_batch(
    establishment_id: UUID, batch_id: UUID, payload: BatchPatch, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: save_batch(session, principal, establishment_id, payload.model_dump(exclude_unset=True), batch_id))


@router.put("/establishments/{establishment_id}/batches/{batch_id}/inventory")
def put_batch_inventory(
    establishment_id: UUID, batch_id: UUID, payload: BatchInventoryWrite, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: set_batch_inventory(session, principal, establishment_id, batch_id, payload.product_id, payload.available_quantity))


@router.get("/establishments/{establishment_id}/staff")
def get_staff(establishment_id: UUID, principal: _BusinessAdmin, session: Session = Depends(get_db)):
    return _call(lambda: list_staff(session, principal, establishment_id))


@router.post("/establishments/{establishment_id}/staff", status_code=status.HTTP_201_CREATED)
def post_staff(
    establishment_id: UUID, payload: StaffCreate, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: create_staff(session, principal, establishment_id, str(payload.email).lower(), payload.role))


@router.delete("/establishments/{establishment_id}/staff/{user_id}")
def disable_staff_route(
    establishment_id: UUID, user_id: UUID, principal: _BusinessAdmin,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), session: Session = Depends(get_db),
):
    _csrf(principal, csrf_header)
    return _call(lambda: deactivate_staff(session, principal, establishment_id, user_id))
