from __future__ import annotations

import secrets

from pwdlib import PasswordHash

_password_hasher = PasswordHash.recommended()


def normalize_email(email: str) -> str:
    """Normalize an account identifier before lookup or persistence."""
    normalized = email.strip().lower()
    if not normalized:
        raise ValueError("El correo no puede estar vacío.")
    return normalized


def hash_password(password: str) -> str:
    """Hash a password with the recommended password-hashing algorithm."""
    if len(password) < 12:
        raise ValueError("La contraseña debe tener al menos 12 caracteres.")
    return _password_hasher.hash(password)


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a password without disclosing whether the stored hash is malformed."""
    try:
        return _password_hasher.verify(password, encoded_hash)
    except Exception:
        return False


def generate_session_token() -> str:
    """Generate a high-entropy URL-safe opaque token; persist only its digest later."""
    return secrets.token_urlsafe(32)
