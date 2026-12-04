from __future__ import annotations

import re
from pathlib import Path


def test_checkout_sends_csrf_token_with_idempotency_key() -> None:
    app_script = (
        Path(__file__).parents[2] / "src" / "unifood" / "ui" / "static" / "app.js"
    ).read_text(encoding="utf-8")
    checkout = app_script.split("async function submitPendingCheckout()", 1)[1].split(
        "async function submitAuthentication(", 1
    )[0]

    assert re.search(r'["\']X-CSRF-Token["\']\s*:', checkout)
    assert re.search(r'["\']Idempotency-Key["\']\s*:\s*pending\.key', checkout)
