"""Bind RLS context claims to an application HMAC and transaction.

Revision ID: 0010_signed_rls_context
Revises: 0009_manual_payments
Create Date: 2026-12-03
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

from unifood.persistence.rls import apply_rls
from unifood.persistence.rls_context import derive_rls_context_key
from unifood.settings import settings

revision = "0010_signed_rls_context"
down_revision = "0009_manual_payments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    secret = settings.secret_key.get_secret_value()
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError("UNIFOOD_SECRET_KEY debe contener al menos 32 bytes para firmar contexto RLS.")

    bind.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public")
    hmac_available = bind.scalar(
        sa.text("SELECT to_regprocedure('public.hmac(bytea,bytea,text)') IS NOT NULL")
    )
    if not hmac_available:
        raise RuntimeError("pgcrypto.hmac debe estar disponible en el esquema public.")

    bind.exec_driver_sql(
        "CREATE SCHEMA IF NOT EXISTS unifood_private AUTHORIZATION unifood_migrator"
    )
    bind.exec_driver_sql("REVOKE ALL ON SCHEMA unifood_private FROM PUBLIC, unifood_app")
    bind.exec_driver_sql("GRANT USAGE ON SCHEMA unifood_private TO unifood_migrator")
    bind.exec_driver_sql(
        """CREATE TABLE unifood_private.rls_context_keys (
            id smallint PRIMARY KEY CHECK (id = 1),
            context_key bytea NOT NULL CHECK (octet_length(context_key) = 32),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )"""
    )
    bind.execute(
        sa.text(
            "INSERT INTO unifood_private.rls_context_keys (id, context_key) "
            "VALUES (1, :context_key)"
        ),
        {"context_key": derive_rls_context_key(secret)},
    )
    bind.exec_driver_sql(
        "REVOKE ALL ON TABLE unifood_private.rls_context_keys FROM PUBLIC, unifood_app"
    )
    bind.exec_driver_sql(
        "GRANT SELECT ON TABLE unifood_private.rls_context_keys TO unifood_migrator"
    )

    # Reinstall every policy and SECURITY DEFINER function against the verified claim helper.
    apply_rls(bind)


def downgrade() -> None:
    raise RuntimeError(
        "No se permite volver a claims GUC falsificables; recupere con una migración correctiva."
    )
