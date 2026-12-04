"""Persist the pickup-credential lifecycle and issue tokens through a scoped definer function.

Revision ID: 0013_pickup_credential_lifecycle
Revises: 0012_kds_preparation_timestamps
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_pickup_credential_lifecycle"
down_revision = "0012_kds_preparation_timestamps"
branch_labels = None
depends_on = None


def _column_exists(bind, table: str, column: str) -> bool:
    return any(
        item["name"] == column
        for item in sa.inspect(bind).get_columns(table, schema="public")
    )


def upgrade() -> None:
    bind = op.get_bind()
    if not _column_exists(bind, "orders", "pickup_credential_expires_at"):
        op.add_column(
            "orders",
            sa.Column("pickup_credential_expires_at", sa.DateTime(timezone=True), nullable=True),
            schema="public",
        )
    if not _column_exists(bind, "orders", "pickup_token_used_at"):
        op.add_column(
            "orders",
            sa.Column("pickup_token_used_at", sa.DateTime(timezone=True), nullable=True),
            schema="public",
        )

    op.alter_column(
        "orders",
        "pickup_token_hash",
        existing_type=sa.String(length=64),
        nullable=True,
        schema="public",
    )
    op.execute(
        """
        UPDATE public.orders
           SET pickup_token_used_at = COALESCE(delivered_at, updated_at, created_at)
         WHERE (status = 'delivered' OR delivered_at IS NOT NULL)
           AND pickup_token_used_at IS NULL
        """
    )
    op.execute(
        """
        UPDATE public.orders
           SET pickup_credential_expires_at =
               COALESCE(ready_at, updated_at, created_at) + interval '30 minutes'
         WHERE status = 'ready'
           AND delivered_at IS NULL
           AND pickup_token_hash IS NOT NULL
           AND pickup_credential_expires_at IS NULL
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.unifood_issue_pickup_credential(
            target_order uuid,
            target_token_hash text
        )
        RETURNS timestamptz
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        SET row_security = on
        AS $$
        DECLARE
            claims jsonb;
            actor_user_id uuid;
            order_tenant uuid;
            order_establishment uuid;
            order_public_code text;
            prior_token_hash text;
            v_now timestamptz := clock_timestamp();
            v_expires_at timestamptz;
        BEGIN
            IF target_order IS NULL OR target_token_hash IS NULL
               OR target_token_hash !~ '^[0-9a-f]{64}$' THEN
                RETURN NULL;
            END IF;

            claims := public.unifood_context_claims();
            IF claims IS NULL OR NULLIF(claims ->> 'user_id', '') IS NULL THEN
                RETURN NULL;
            END IF;
            actor_user_id := (claims ->> 'user_id')::uuid;

            SELECT o.tenant_id, o.establishment_id, o.public_code, o.pickup_token_hash
              INTO order_tenant, order_establishment, order_public_code, prior_token_hash
              FROM public.orders o
             WHERE o.id = target_order
               AND o.status = 'ready'
               AND o.payment_status = 'confirmed'
               AND o.delivered_at IS NULL
               AND o.pickup_token_used_at IS NULL
               AND (
                    (o.channel = 'digital' AND o.user_id = actor_user_id)
                    OR (
                        o.channel = 'assisted'
                        AND o.tenant_id = NULLIF(claims ->> 'tenant_id', '')::uuid
                        AND o.establishment_id = NULLIF(claims ->> 'establishment_id', '')::uuid
                        AND public.unifood_has_permission(
                            'orders:read', o.tenant_id, o.establishment_id
                        )
                    )
               )
             FOR UPDATE;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;

            v_expires_at := v_now + interval '30 minutes';
            UPDATE public.orders
               SET pickup_token_hash = target_token_hash,
                   pickup_credential_expires_at = v_expires_at,
                   pickup_token_used_at = NULL,
                   updated_at = v_now
             WHERE id = target_order
               AND status = 'ready'
               AND payment_status = 'confirmed'
               AND delivered_at IS NULL
               AND pickup_token_used_at IS NULL;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;

            INSERT INTO public.audit_events
                (id, tenant_id, actor_user_id, action, entity_type, entity_id, details)
            VALUES
                (gen_random_uuid(), order_tenant, actor_user_id,
                 'pickup.credential_issued', 'order', target_order::text,
                 jsonb_build_object(
                     'expires_at', v_expires_at,
                     'rotated', prior_token_hash IS NOT NULL
                 ));
            INSERT INTO public.outbox_events (id, tenant_id, event_type, payload, attempts)
            VALUES
                (gen_random_uuid(), order_tenant, 'pickup.credential_issued',
                 jsonb_build_object(
                     'order_id', target_order,
                     'public_code', order_public_code,
                     'expires_at', v_expires_at
                 ), 0);

            RETURN v_expires_at;
        END
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.unifood_issue_pickup_credential(uuid, text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.unifood_issue_pickup_credential(uuid, text) TO unifood_app"
    )


def downgrade() -> None:
    raise RuntimeError(
        "No se permite eliminar la vigencia y el consumo de credenciales de recojo ya auditadas."
    )
