from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from unifood.controller.auth_schemas import (
    AccountDeactivationRequest,
    AuthSessionResponse,
    LoginRequest,
    PasswordChangeRequest,
    RegisterRequest,
    SelectContextRequest,
    UserView,
)
from unifood.controller.dependencies import CurrentPrincipal, require_context_access
from unifood.logic_rules.access_rules import dashboard_path
from unifood.persistence.database import get_db
from unifood.persistence.models import User
from unifood.processor.authentication_service import (
    AuthenticatedPrincipal,
    AuthenticationError,
    ContextSelectionError,
    DuplicateAccountError,
    LoginRateLimitError,
    PortalAccessError,
    change_password,
    deactivate_account,
    login,
    logout,
    register_student,
    select_active_context,
)
from unifood.settings import settings

router = APIRouter(prefix="/auth", tags=["identidad"])


def _secure_cookies(request: Request) -> bool:
    return settings.cookie_secure or request.url.scheme == "https"


def _session_cookie_max_age(expires_at: datetime) -> int:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return max(1, int((expires_at - datetime.now(UTC)).total_seconds()))


def _user_view(
    user: User, roles: list[str], role: str | None, redirect_path: str
) -> UserView:
    return UserView(
        id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        roles=roles,
        role=role,
        redirect_path=redirect_path,
    )


def _principal_view(principal: AuthenticatedPrincipal) -> UserView:
    return _user_view(
        principal.user,
        principal.roles,
        principal.role,
        principal.redirect_path,
    )


@router.post("/register", response_model=UserView, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest, session: Session = Depends(get_db)
) -> UserView:
    try:
        user = register_student(
            session,
            email=str(payload.email),
            display_name=payload.display_name,
            password=payload.password.get_secret_value(),
        )
    except DuplicateAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No se pudo crear la cuenta con esos datos.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return _user_view(user, ["student"], "student", dashboard_path("student"))


@router.post("/login", response_model=AuthSessionResponse)
def sign_in(
    payload: LoginRequest,
    response: Response,
    request: Request,
    session: Session = Depends(get_db),
) -> AuthSessionResponse:
    try:
        principal, session_token, csrf_token = login(
            session,
            email=str(payload.email),
            password=payload.password.get_secret_value(),
            portal=payload.portal,
            remember_me=payload.remember_me,
        )
    except PortalAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta cuenta no corresponde a este portal. Entra por el acceso de estudiantes o el de empleados.",
        ) from exc
    except LoginRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados intentos. Espera antes de volver a intentarlo.",
            headers={"Retry-After": "900"},
        ) from exc
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Correo o contraseña incorrectos.",
        ) from exc

    max_age = _session_cookie_max_age(principal.session.expires_at)
    response.set_cookie(
        key="unifood_session",
        value=session_token,
        max_age=max_age,
        httponly=True,
        secure=_secure_cookies(request),
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key="unifood_csrf",
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=_secure_cookies(request),
        samesite="lax",
        path="/",
    )
    return AuthSessionResponse(user=_principal_view(principal), csrf_token=csrf_token)


@router.get("/me", response_model=UserView)
def me(principal: CurrentPrincipal) -> UserView:
    return _principal_view(principal)


@router.post("/select-context", response_model=AuthSessionResponse)
def select_context(
    payload: SelectContextRequest,
    principal: AuthenticatedPrincipal = Depends(require_context_access),
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> AuthSessionResponse:
    if not csrf_header:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token CSRF requerido.",
        )
    try:
        selected = select_active_context(
            session,
            principal=principal,
            membership_id=payload.membership_id,
            establishment_id=payload.establishment_id,
            csrf_token=csrf_header,
        )
    except (AuthenticationError, ContextSelectionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No se pudo seleccionar ese contexto.",
        ) from exc
    return AuthSessionResponse(user=_principal_view(selected), csrf_token=csrf_header)


@router.post("/change-password", response_model=AuthSessionResponse)
def update_password(
    payload: PasswordChangeRequest,
    response: Response,
    request: Request,
    principal: CurrentPrincipal,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> AuthSessionResponse:
    if not csrf_header:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token CSRF requerido.")
    try:
        updated, session_token, csrf_token = change_password(
            session,
            principal,
            current_password=payload.current_password.get_secret_value(),
            new_password=payload.new_password.get_secret_value(),
            csrf_token=csrf_header,
        )
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="La contraseña actual no es correcta o la sesión venció.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    max_age = _session_cookie_max_age(updated.session.expires_at)
    response.set_cookie(
        key="unifood_session", value=session_token, max_age=max_age, httponly=True,
        secure=_secure_cookies(request), samesite="lax", path="/",
    )
    response.set_cookie(
        key="unifood_csrf", value=csrf_token, max_age=max_age, httponly=False,
        secure=_secure_cookies(request), samesite="lax", path="/",
    )
    return AuthSessionResponse(user=_principal_view(updated), csrf_token=csrf_token)


@router.post("/deactivate", status_code=status.HTTP_204_NO_CONTENT)
def deactivate(
    payload: AccountDeactivationRequest,
    response: Response,
    request: Request,
    principal: CurrentPrincipal,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> Response:
    if not csrf_header:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token CSRF requerido.")
    try:
        deactivate_account(
            session,
            principal,
            password=payload.password.get_secret_value(),
            csrf_token=csrf_header,
        )
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="La contraseña actual no es correcta o la sesión venció.",
        ) from exc
    response.delete_cookie(
        "unifood_session", path="/", secure=_secure_cookies(request),
        httponly=True, samesite="lax",
    )
    response.delete_cookie(
        "unifood_csrf", path="/", secure=_secure_cookies(request),
        httponly=False, samesite="lax",
    )
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def sign_out(
    response: Response,
    request: Request,
    principal: CurrentPrincipal,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    session: Session = Depends(get_db),
) -> Response:
    if not csrf_header:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token CSRF requerido.")
    provided_hash = hashlib.sha256(csrf_header.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(provided_hash, principal.session.csrf_token_hash):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token CSRF inválido.")
    try:
        logout(session, principal, csrf_header)
    except AuthenticationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token CSRF inválido.") from exc
    response.delete_cookie("unifood_session", path="/", secure=_secure_cookies(request), httponly=True, samesite="lax")
    response.delete_cookie("unifood_csrf", path="/", secure=_secure_cookies(request), httponly=False, samesite="lax")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
