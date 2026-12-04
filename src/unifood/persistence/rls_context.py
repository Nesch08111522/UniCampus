from __future__ import annotations

import hashlib
import hmac
import json
import time
from uuid import UUID

_CONTEXT_KEY_DOMAIN = b"unifood:postgres-rls-context:v1"
_CONTEXT_TTL_SECONDS = 300


def derive_rls_context_key(secret: str) -> bytes:
    """Derive a purpose-specific key for PostgreSQL context signatures."""
    return hmac.new(
        secret.encode("utf-8"), _CONTEXT_KEY_DOMAIN, hashlib.sha256
    ).digest()


def sign_rls_context(
    *,
    secret: str,
    transaction_id: int,
    user_id: UUID | None = None,
    tenant_id: UUID | None = None,
    establishment_id: UUID | None = None,
    lookup_email: str | None = None,
    session_token_hash: str | None = None,
    login_attempt_key: str | None = None,
    now: int | None = None,
) -> tuple[str, str]:
    """Return canonical JSON claims and their signature for one database transaction."""
    issued_at = int(time.time()) if now is None else int(now)
    claims = {
        "establishment_id": str(establishment_id) if establishment_id else None,
        "expires_at": issued_at + _CONTEXT_TTL_SECONDS,
        "issued_at": issued_at,
        "login_attempt_key": login_attempt_key,
        "lookup_email": lookup_email,
        "session_token_hash": session_token_hash,
        "tenant_id": str(tenant_id) if tenant_id else None,
        "transaction_id": int(transaction_id),
        "user_id": str(user_id) if user_id else None,
        "version": 1,
    }
    payload = json.dumps(claims, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    signature = hmac.new(
        derive_rls_context_key(secret), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return payload, signature
