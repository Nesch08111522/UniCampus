from __future__ import annotations

import re

import pytest

from unifood.processor.authentication import (
    generate_session_token,
    hash_password,
    normalize_email,
    verify_password,
)


def test_email_normalization_trims_whitespace_and_ignores_case() -> None:
    assert normalize_email("  Estudiante@Campus.edu  ") == "estudiante@campus.edu"


def test_password_hash_is_not_plaintext_and_verifies_only_matching_password() -> None:
    password = "UnaClaveLarga#2026"
    encoded = hash_password(password)

    assert encoded != password
    assert password not in encoded
    assert verify_password(password, encoded) is True
    assert verify_password("OtraClave#2026", encoded) is False


def test_password_shorter_than_twelve_characters_is_rejected() -> None:
    with pytest.raises(ValueError, match="12 caracteres"):
        hash_password("Corta#123")


def test_session_tokens_are_url_safe_and_independently_random() -> None:
    first = generate_session_token()
    second = generate_session_token()

    assert first != second
    assert len(first) >= 40
    assert re.fullmatch(r"[A-Za-z0-9_-]+", first)
