import hashlib
import hmac
import json
from types import SimpleNamespace
from uuid import uuid4

from pydantic import SecretStr

from unifood.persistence.database import set_rls_context
from unifood.settings import settings


class RecordingSession:
    bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def __init__(self) -> None:
        self.statement = None
        self.parameters = None

    def execute(self, statement, parameters=None):
        self.statement = str(statement)
        self.parameters = parameters
        if "txid_current()" in self.statement:
            return SimpleNamespace(scalar_one=lambda: 4242)


def test_rls_context_sets_establishment_claim_transaction_locally() -> None:
    session = RecordingSession()
    user_id, tenant_id, establishment_id = uuid4(), uuid4(), uuid4()

    set_rls_context(
        session,
        user_id=user_id,
        tenant_id=tenant_id,
        establishment_id=establishment_id,
    )

    assert "set_config('app.establishment_id', :establishment_id, true)" in session.statement
    assert session.parameters["user_id"] == str(user_id)
    assert session.parameters["tenant_id"] == str(tenant_id)
    assert session.parameters["establishment_id"] == str(establishment_id)


def test_rls_context_is_hmac_signed_and_bound_to_transaction(monkeypatch) -> None:
    secret = "independent-test-key-with-more-than-32-bytes"
    monkeypatch.setattr(settings, "secret_key", SecretStr(secret))
    session = RecordingSession()
    user_id, tenant_id, establishment_id = uuid4(), uuid4(), uuid4()

    set_rls_context(
        session,
        user_id=user_id,
        tenant_id=tenant_id,
        establishment_id=establishment_id,
    )

    assert "set_config('app.context_payload', :context_payload, true)" in session.statement
    assert "set_config('app.context_signature', :context_signature, true)" in session.statement
    payload = json.loads(session.parameters["context_payload"])
    assert payload["user_id"] == str(user_id)
    assert payload["tenant_id"] == str(tenant_id)
    assert payload["establishment_id"] == str(establishment_id)
    assert payload["transaction_id"] == 4242
    derived_key = hmac.new(
        secret.encode("utf-8"), b"unifood:postgres-rls-context:v1", hashlib.sha256
    ).digest()
    expected_signature = hmac.new(
        derived_key,
        session.parameters["context_payload"].encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert session.parameters["context_signature"] == expected_signature


def test_legacy_saas_flag_is_not_written_as_an_rls_bypass_claim() -> None:
    session = RecordingSession()
    set_rls_context(session, user_id=uuid4(), is_saas_admin=True)
    assert "app.is_saas_admin" not in session.statement
    assert "is_saas_admin" not in session.parameters
