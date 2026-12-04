from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from unifood.persistence.database import get_db
from unifood.processor.catalog import (
    get_public_menu,
    list_active_establishments,
    list_active_sites,
)

router = APIRouter(prefix="/catalog", tags=["catálogo"])


@router.get("/sites")
def get_sites(session: Session = Depends(get_db)) -> list[dict[str, str]]:
    return list_active_sites(session)


@router.get("/establishments")
def get_establishments(
    site_id: UUID | None = Query(default=None),
    session: Session = Depends(get_db),
) -> list[dict[str, str]]:
    return list_active_establishments(session, site_id=site_id)


@router.get("/establishments/{establishment_id}/menu")
def get_menu(
    establishment_id: UUID, session: Session = Depends(get_db)
) -> dict[str, object]:
    menu = get_public_menu(session, establishment_id=establishment_id)
    if menu is None:
        raise HTTPException(status_code=404, detail="Establecimiento no disponible.")
    return menu
