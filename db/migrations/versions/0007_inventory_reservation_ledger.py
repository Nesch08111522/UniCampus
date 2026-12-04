"""Add inventory movement history and bounded reservation expiration worker.

Revision ID: 0007_inventory_ledger
Revises: 0005_catalog_administration, 0006_reservation_expiration
Create Date: 2026-12-02
"""
from __future__ import annotations

from alembic import op

from unifood.persistence.models import InventoryMovement
from unifood.persistence.rls import apply_rls

revision = "0007_inventory_ledger"
down_revision = ("0005_catalog_administration", "0006_reservation_expiration")
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    InventoryMovement.__table__.create(bind=bind, checkfirst=True)
    apply_rls(bind)

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.unifood_expire_due_reservations(
            batch_limit integer,
            target_tenant uuid
        )
        RETURNS integer
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        SET row_security = on
        AS $$
        DECLARE
            candidate record;
            v_now timestamptz := clock_timestamp();
            v_line_count integer;
            v_restored_count integer;
            v_released_count integer;
            v_order_count integer;
            v_expired_count integer := 0;
        BEGIN
            IF batch_limit IS NULL OR batch_limit < 1 OR batch_limit > 1000 THEN
                RAISE EXCEPTION 'batch_limit must be between 1 and 1000'
                    USING ERRCODE = '22023';
            END IF;
            IF target_tenant IS NULL THEN
                RAISE EXCEPTION 'target_tenant is required for the runtime role'
                    USING ERRCODE = '22023';
            END IF;

            FOR candidate IN
                SELECT o.tenant_id,
                       o.id AS order_id,
                       o.public_code,
                       r.id AS reservation_id
                  FROM public.orders AS o
                  JOIN public.reservations AS r
                    ON r.tenant_id = o.tenant_id
                   AND r.order_id = o.id
                 WHERE r.status = 'active'
                   AND r.expires_at <= v_now
                   AND o.status = 'pending_payment'
                   AND o.payment_status = 'pending'
                   AND o.tenant_id = target_tenant
                 ORDER BY r.expires_at, r.id
                 LIMIT batch_limit
                 FOR UPDATE OF o SKIP LOCKED
            LOOP
                PERFORM 1
                  FROM public.reservations AS r
                 WHERE r.tenant_id = candidate.tenant_id
                   AND r.id = candidate.reservation_id
                   AND r.status = 'active'
                   AND r.expires_at <= v_now
                 FOR UPDATE;
                IF NOT FOUND THEN
                    CONTINUE;
                END IF;

                SELECT count(*)
                  INTO v_line_count
                  FROM public.reservation_lines AS rl
                 WHERE rl.tenant_id = candidate.tenant_id
                   AND rl.reservation_id = candidate.reservation_id;
                IF v_line_count = 0 THEN
                    RAISE EXCEPTION 'Expired reservation % has no inventory lines',
                        candidate.reservation_id;
                END IF;

                UPDATE public.batch_products AS bp
                   SET available_quantity = bp.available_quantity + rl.quantity
                  FROM public.reservation_lines AS rl
                 WHERE rl.tenant_id = candidate.tenant_id
                   AND rl.reservation_id = candidate.reservation_id
                   AND bp.tenant_id = rl.tenant_id
                   AND bp.batch_id = rl.batch_id
                   AND bp.product_id = rl.product_id;
                GET DIAGNOSTICS v_restored_count = ROW_COUNT;
                IF v_restored_count <> v_line_count THEN
                    RAISE EXCEPTION
                        'Could not restore every inventory line for reservation %',
                        candidate.reservation_id;
                END IF;

                INSERT INTO public.inventory_movements (
                    id, tenant_id, batch_id, product_id, order_id, reservation_id,
                    movement_type, quantity_delta, actor_user_id, reason
                )
                SELECT gen_random_uuid(), rl.tenant_id, rl.batch_id, rl.product_id,
                       candidate.order_id, candidate.reservation_id, 'release', rl.quantity,
                       NULL, 'reservation_expired'
                  FROM public.reservation_lines AS rl
                 WHERE rl.tenant_id = candidate.tenant_id
                   AND rl.reservation_id = candidate.reservation_id;

                UPDATE public.reservations
                   SET status = 'released', released_at = v_now
                 WHERE tenant_id = candidate.tenant_id
                   AND id = candidate.reservation_id
                   AND status = 'active'
                   AND expires_at <= v_now;
                GET DIAGNOSTICS v_released_count = ROW_COUNT;
                IF v_released_count <> 1 THEN
                    RAISE EXCEPTION 'Reservation % changed during expiration',
                        candidate.reservation_id;
                END IF;

                UPDATE public.orders
                   SET status = 'expired', updated_at = v_now
                 WHERE tenant_id = candidate.tenant_id
                   AND id = candidate.order_id
                   AND status = 'pending_payment'
                   AND payment_status = 'pending';
                GET DIAGNOSTICS v_order_count = ROW_COUNT;
                IF v_order_count <> 1 THEN
                    RAISE EXCEPTION 'Order % changed during expiration', candidate.order_id;
                END IF;

                INSERT INTO public.audit_events
                    (id, tenant_id, actor_user_id, action, entity_type, entity_id, details)
                VALUES
                    (gen_random_uuid(), candidate.tenant_id, NULL, 'reservation.expired', 'order',
                     candidate.order_id::text,
                     json_build_object(
                         'reservation_id', candidate.reservation_id,
                         'line_count', v_line_count
                     ));

                INSERT INTO public.outbox_events (id, tenant_id, event_type, payload, attempts)
                VALUES
                    (gen_random_uuid(), candidate.tenant_id, 'order.reservation_expired',
                     json_build_object(
                         'order_id', candidate.order_id,
                         'public_code', candidate.public_code,
                         'reservation_id', candidate.reservation_id
                     ), 0);

                v_expired_count := v_expired_count + 1;
            END LOOP;

            RETURN v_expired_count;
        END
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.unifood_expire_due_reservations(integer, uuid) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.unifood_expire_due_reservations(integer, uuid) TO unifood_app"
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.unifood_expire_all_due_reservations(
            batch_limit integer
        )
        RETURNS integer
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        SET row_security = on
        AS $$
        DECLARE
            candidate_tenant uuid;
            v_total integer := 0;
        BEGIN
            IF batch_limit IS NULL OR batch_limit < 1 OR batch_limit > 1000 THEN
                RAISE EXCEPTION 'batch_limit must be between 1 and 1000'
                    USING ERRCODE = '22023';
            END IF;
            FOR candidate_tenant IN
                SELECT DISTINCT r.tenant_id
                  FROM public.reservations r
                  JOIN public.orders o
                    ON o.tenant_id = r.tenant_id AND o.id = r.order_id
                 WHERE r.status = 'active'
                   AND r.expires_at <= clock_timestamp()
                   AND o.status = 'pending_payment'
                   AND o.payment_status = 'pending'
                 ORDER BY r.tenant_id
            LOOP
                v_total := v_total + public.unifood_expire_due_reservations(
                    batch_limit, candidate_tenant
                );
            END LOOP;
            RETURN v_total;
        END
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.unifood_expire_all_due_reservations(integer) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.unifood_expire_all_due_reservations(integer) TO unifood_app"
    )


def downgrade() -> None:
    raise RuntimeError(
        "No se revierte el ledger de inventario: eliminaría historial operativo y reservas. "
        "Use una migración correctiva que preserve los movimientos."
    )
