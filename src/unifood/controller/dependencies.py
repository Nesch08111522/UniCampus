from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.orm import Session

from unifood.persistence.database import get_db
from unifood.processor.authentication_service import (
    AuthenticatedPrincipal,
    AuthenticationError,
    get_principal,
)


def get_current_principal(
    session_token: Annotated[str | None, Cookie(alias="unifood_session")] = None,
    session: Session = Depends(get_db),
) -> AuthenticatedPrincipal:
    if not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Inicia sesión para continuar.",
        )
    try:
        return get_principal(session, raw_session_token=session_token)
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="La sesión no es válida o venció.",
        ) from exc


CurrentPrincipal = Annotated[AuthenticatedPrincipal, Depends(get_current_principal)]


def require_roles(*allowed_roles: str) -> Callable[..., AuthenticatedPrincipal]:
    allowed = frozenset(allowed_roles)

    def dependency(principal: CurrentPrincipal) -> AuthenticatedPrincipal:
        if principal.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permiso para acceder a esta sección.",
            )
        return principal

    return dependency


def require_permissions(*required_permissions: str) -> Callable[..., AuthenticatedPrincipal]:
    required = frozenset(required_permissions)

    def dependency(principal: CurrentPrincipal) -> AuthenticatedPrincipal:
        if not required or not all(principal.has_permission(code) for code in required):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permiso para realizar esta acción.",
            )
        return principal

    return dependency


def require_access(
    *, allowed_roles: tuple[str, ...], required_permissions: tuple[str, ...]
) -> Callable[..., AuthenticatedPrincipal]:
    allowed = frozenset(allowed_roles)
    required = frozenset(required_permissions)

    def dependency(principal: CurrentPrincipal) -> AuthenticatedPrincipal:
        if principal.role not in allowed or not required or not all(
            principal.has_permission(code) for code in required
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permiso para acceder a esta sección.",
            )
        return principal

    return dependency


def require_context_selection(
    principal: CurrentPrincipal,
) -> AuthenticatedPrincipal:
    if not principal.context_required:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No hay una selección de contexto pendiente.",
        )
    return principal


def require_context_access(
    principal: CurrentPrincipal,
) -> AuthenticatedPrincipal:
    """Permit a verified member to open or revisit the context chooser."""
    if principal.saas_admin_granted or not principal.active_memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No hay pertenencias operativas para seleccionar.",
        )
    return principal
