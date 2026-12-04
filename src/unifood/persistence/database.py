from __future__ import annotations

import hashlib
from collections.abc import Generator
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from unifood.persistence.rls_context import sign_rls_context
from unifood.settings import settings

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
    pool_recycle=1800,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def digest_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def set_rls_context(
    session: Session,
    *,
    user_id: UUID | None = None,
    tenant_id: UUID | None = None,
    establishment_id: UUID | None = None,
    is_saas_admin: bool = False,
    lookup_email: str | None = None,
    session_token_hash: str | None = None,
    login_attempt_key: str | None = None,
) -> None:
    """Set transaction-local claims; SaaS privilege is checked from persisted grants."""
    _ = is_saas_admin  # Kept temporarily for callers compiled against the previous signature.
    if session.bind is not None and session.bind.dialect.name == "sqlite":
        return
    transaction_id = session.execute(text("SELECT txid_current()")).scalar_one()
    context_payload, context_signature = sign_rls_context(
        secret=settings.secret_key.get_secret_value(),
        transaction_id=transaction_id,
        user_id=user_id,
        tenant_id=tenant_id,
        establishment_id=establishment_id,
        lookup_email=lookup_email,
        session_token_hash=session_token_hash,
        login_attempt_key=login_attempt_key,
    )
    session.execute(
        text(
            "SELECT "
            "set_config('app.user_id', :user_id, true), "
            "set_config('app.tenant_id', :tenant_id, true), "
            "set_config('app.establishment_id', :establishment_id, true), "
            "set_config('app.lookup_email', :lookup_email, true), "
            "set_config('app.session_token_hash', :session_token_hash, true), "
            "set_config('app.login_attempt_key', :login_attempt_key, true), "
            "set_config('app.context_payload', :context_payload, true), "
            "set_config('app.context_signature', :context_signature, true)"
        ),
        {
            "user_id": str(user_id) if user_id else "",
            "tenant_id": str(tenant_id) if tenant_id else "",
            "establishment_id": str(establishment_id) if establishment_id else "",
            "lookup_email": lookup_email or "",
            "session_token_hash": session_token_hash or "",
            "login_attempt_key": login_attempt_key or "",
            "context_payload": context_payload,
            "context_signature": context_signature,
        },
    )
