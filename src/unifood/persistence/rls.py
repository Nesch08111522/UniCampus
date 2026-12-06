from __future__ import annotations

from sqlalchemy import inspect
from sqlalchemy.engine import Connection


RBAC_TABLES = (
    "roles",
    "permissions",
    "role_permissions",
    "user_memberships",
    "membership_roles",
    "establishment_memberships",
    "saas_admin_grants",
)

TENANT_SCOPED_TABLES = (
    "user_memberships",
    "membership_roles",
    "establishment_memberships",
    "product_categories",
    "products",
    "batches",
    "batch_products",
    "orders",
    "order_lines",
    "order_incidents",
    "reservations",
    "reservation_lines",
    "inventory_movements",
    "payment_attempts",
    "refund_requests",
    "audit_events",
    "outbox_events",
)

RLS_TABLES = (
    "tenants",
    "campuses",
    "establishments",
    *RBAC_TABLES,
    *TENANT_SCOPED_TABLES,
    "users",
    "sessions",
    "login_throttles",
    "auth_audit_events",
)

_USER_ID = "NULLIF(public.unifood_context_claims() ->> 'user_id', '')::uuid"
_TENANT_ID = "NULLIF(public.unifood_context_claims() ->> 'tenant_id', '')::uuid"
_ESTABLISHMENT_ID = "NULLIF(public.unifood_context_claims() ->> 'establishment_id', '')::uuid"
_SESSION_HASH = "NULLIF(public.unifood_context_claims() ->> 'session_token_hash', '')"
_LOOKUP_EMAIL = "NULLIF(public.unifood_context_claims() ->> 'lookup_email', '')"
_LOGIN_KEY = "NULLIF(public.unifood_context_claims() ->> 'login_attempt_key', '')"
_SAAS_GRANT = "public.unifood_has_saas_admin_grant()"


def _table_exists(connection: Connection, table: str) -> bool:
    dialect = getattr(connection, "dialect", None)
    if dialect is None:
        return True
    return dialect.has_table(connection, table, schema="public")


def _column_exists(connection: Connection, table: str, column: str) -> bool:
    if not _table_exists(connection, table):
        return False
    if getattr(connection, "dialect", None) is None:
        return True
    return any(
        item["name"] == column
        for item in inspect(connection).get_columns(table, schema="public")
    )


def _install_policy(
    connection: Connection,
    table: str,
    name: str,
    command: str,
    *,
    using: str | None = None,
    check: str | None = None,
    role: str | None = None,
) -> None:
    connection.exec_driver_sql(f'DROP POLICY IF EXISTS "{name}" ON "{table}"')
    role_clause = f" TO {role}" if role else ""
    using_clause = f" USING ({using})" if using is not None else ""
    check_clause = f" WITH CHECK ({check})" if check is not None else ""
    connection.exec_driver_sql(
        f'CREATE POLICY "{name}" ON "{table}" FOR {command}{role_clause}'
        f"{using_clause}{check_clause}"
    )


def _ensure_runtime_object_privileges(connection: Connection) -> None:
    """Reconcile grants on legacy volumes whose init scripts did not rerun."""
    dialect = getattr(connection, "dialect", None)
    if dialect is None or dialect.name != "postgresql":
        return
    connection.exec_driver_sql(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO unifood_app"
    )
    connection.exec_driver_sql(
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO unifood_app"
    )
    connection.exec_driver_sql(
        "ALTER DEFAULT PRIVILEGES FOR ROLE unifood_migrator IN SCHEMA public "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO unifood_app"
    )
    connection.exec_driver_sql(
        "ALTER DEFAULT PRIVILEGES FOR ROLE unifood_migrator IN SCHEMA public "
        "GRANT USAGE, SELECT ON SEQUENCES TO unifood_app"
    )


def _context_key_table_exists(connection: Connection) -> bool:
    dialect = getattr(connection, "dialect", None)
    return bool(
        dialect is not None
        and dialect.has_table(connection, "rls_context_keys", schema="unifood_private")
    )


def _create_context_claims_function(connection: Connection) -> None:
    if not _context_key_table_exists(connection):
        definition = """CREATE OR REPLACE FUNCTION public.unifood_context_claims()
        RETURNS jsonb
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT jsonb_build_object(
                'user_id', NULLIF(current_setting('app.user_id', true), ''),
                'tenant_id', NULLIF(current_setting('app.tenant_id', true), ''),
                'establishment_id', NULLIF(current_setting('app.establishment_id', true), ''),
                'lookup_email', NULLIF(current_setting('app.lookup_email', true), ''),
                'session_token_hash', NULLIF(current_setting('app.session_token_hash', true), ''),
                'login_attempt_key', NULLIF(current_setting('app.login_attempt_key', true), '')
            )
        $$"""
    else:
        definition = """CREATE OR REPLACE FUNCTION public.unifood_context_claims()
        RETURNS jsonb
        LANGUAGE plpgsql
        VOLATILE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            raw_payload text := current_setting('app.context_payload', true);
            raw_signature text := current_setting('app.context_signature', true);
            context_key bytea;
            supplied_signature bytea;
            expected_signature bytea;
            claims jsonb;
            mismatch integer := 0;
            byte_index integer;
            now_epoch bigint := floor(extract(epoch FROM clock_timestamp()))::bigint;
        BEGIN
            IF raw_payload IS NULL OR length(raw_payload) > 8192
               OR raw_signature IS NULL OR raw_signature !~ '^[0-9a-f]{64}$' THEN
                RETURN NULL;
            END IF;

            SELECT k.context_key INTO context_key
              FROM unifood_private.rls_context_keys k
             WHERE k.id = 1;
            IF context_key IS NULL THEN
                RETURN NULL;
            END IF;

            supplied_signature := decode(raw_signature, 'hex');
            expected_signature := public.hmac(
                convert_to(raw_payload, 'UTF8'), context_key, 'sha256'
            );
            IF length(supplied_signature) <> length(expected_signature) THEN
                RETURN NULL;
            END IF;
            FOR byte_index IN 0..length(expected_signature) - 1 LOOP
                mismatch := mismatch | (
                    get_byte(supplied_signature, byte_index)
                    # get_byte(expected_signature, byte_index)
                );
            END LOOP;
            IF mismatch <> 0 THEN
                RETURN NULL;
            END IF;

            claims := raw_payload::jsonb;
            IF jsonb_typeof(claims) IS DISTINCT FROM 'object'
               OR claims ->> 'version' IS DISTINCT FROM '1'
               OR claims ->> 'transaction_id' IS NULL
               OR (claims ->> 'transaction_id')::bigint IS DISTINCT FROM txid_current()
               OR claims ->> 'issued_at' IS NULL
               OR claims ->> 'expires_at' IS NULL
               OR (claims ->> 'issued_at')::bigint > now_epoch + 30
               OR (claims ->> 'expires_at')::bigint <= now_epoch
               OR (claims ->> 'expires_at')::bigint <= (claims ->> 'issued_at')::bigint
               OR (claims ->> 'expires_at')::bigint - (claims ->> 'issued_at')::bigint > 300
               OR now_epoch - (claims ->> 'issued_at')::bigint > 300 THEN
                RETURN NULL;
            END IF;
            RETURN claims;
        EXCEPTION WHEN OTHERS THEN
            RETURN NULL;
        END
        $$"""
    connection.exec_driver_sql(definition)
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_context_claims() FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_context_claims() TO unifood_app, unifood_migrator"
    )


def _enable_force_rls(connection: Connection, table: str) -> None:
    connection.exec_driver_sql(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    connection.exec_driver_sql(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    for legacy_policy in (
        "tenant_access",
        "public_catalog_read",
        "public_site_read",
        "saas_site_admin",
        "session_self_or_lookup",
        "user_self_or_login",
    ):
        connection.exec_driver_sql(
            f'DROP POLICY IF EXISTS "{legacy_policy}" ON "{table}"'
        )
    _install_policy(
        connection,
        table,
        "migration_all",
        "ALL",
        using="current_user = 'unifood_migrator'",
        check="current_user = 'unifood_migrator'",
        role="unifood_migrator",
    )


def _create_authorization_functions(connection: Connection) -> None:
    _create_context_claims_function(connection)
    connection.exec_driver_sql(
        """CREATE OR REPLACE FUNCTION public.unifood_tenant_is_active(target_tenant uuid)
        RETURNS boolean
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM public.tenants t
                WHERE t.id = target_tenant AND t.status = 'active'
            )
        $$"""
    )
    connection.exec_driver_sql(
        f"""CREATE OR REPLACE FUNCTION public.unifood_has_saas_admin_grant()
        RETURNS boolean
        LANGUAGE sql
        STABLE
        SET search_path = pg_catalog, public
        AS $$
            SELECT EXISTS (
                SELECT 1
                FROM public.saas_admin_grants g
                WHERE g.user_id = {_USER_ID}
                  AND g.revoked_at IS NULL
            )
        $$"""
    )
    connection.exec_driver_sql(
        f"""CREATE OR REPLACE FUNCTION public.unifood_has_permission(
            required_permission text,
            target_tenant uuid,
            target_establishment uuid DEFAULT NULL
        )
        RETURNS boolean
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT EXISTS (
                SELECT 1
                FROM public.user_memberships m
                JOIN public.membership_roles mr
                  ON mr.tenant_id = m.tenant_id
                 AND mr.membership_id = m.id
                 AND mr.user_id = m.user_id
                JOIN public.roles r ON r.id = mr.role_id
                JOIN public.role_permissions rp ON rp.role_id = r.id
                JOIN public.permissions p ON p.id = rp.permission_id
                LEFT JOIN public.establishment_memberships em
                  ON em.tenant_id = m.tenant_id
                 AND em.membership_id = m.id
                 AND em.user_id = m.user_id
                 AND em.establishment_id = target_establishment
                 AND em.is_active
                WHERE m.user_id = {_USER_ID}
                  AND m.tenant_id = target_tenant
                  AND m.is_active
                  AND p.code = required_permission
                  AND (
                    (target_establishment IS NULL AND m.establishment_id IS NULL)
                    OR (
                      target_establishment IS NOT NULL
                      AND (
                        (m.establishment_id IS NULL AND r.code = 'tenant_admin')
                        OR (
                          target_establishment = {_ESTABLISHMENT_ID}
                          AND (
                            m.establishment_id = target_establishment
                            OR em.establishment_id IS NOT NULL
                          )
                        )
                      )
                    )
                  )
            )
        $$"""
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_tenant_is_active(uuid) FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_tenant_is_active(uuid) TO unifood_app, unifood_migrator"
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_has_saas_admin_grant() FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_has_saas_admin_grant() TO unifood_app, unifood_migrator"
    )
    connection.exec_driver_sql(
        f"""CREATE OR REPLACE FUNCTION public.unifood_has_saas_permission(
            required_permission text
        )
        RETURNS boolean
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT EXISTS (
                SELECT 1
                FROM public.saas_admin_grants g
                JOIN public.roles r ON r.code = 'saas_admin'
                JOIN public.role_permissions rp ON rp.role_id = r.id
                JOIN public.permissions p ON p.id = rp.permission_id
                WHERE g.user_id = {_USER_ID}
                  AND g.revoked_at IS NULL
                  AND p.code = required_permission
            )
        $$"""
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_has_saas_permission(text) FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_has_saas_permission(text) TO unifood_app, unifood_migrator"
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_has_permission(text, uuid, uuid) FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_has_permission(text, uuid, uuid) TO unifood_app, unifood_migrator"
    )


def _create_order_reservation_function(connection: Connection) -> None:
    capacity_check = ""
    if _column_exists(connection, "batches", "max_orders"):
        capacity_check = """
            SELECT b.max_orders
              INTO max_allowed_orders
              FROM public.batches b
             WHERE b.tenant_id = order_tenant
               AND b.id = target_batch
               AND b.establishment_id = order_establishment
                AND b.is_active
                AND b.starts_at <= clock_timestamp()
                AND b.ends_at > clock_timestamp()
              FOR UPDATE;
            IF NOT FOUND THEN
                RETURN false;
            END IF;
            IF max_allowed_orders IS NOT NULL THEN
                SELECT COUNT(DISTINCT r.id)
                  INTO active_batch_orders
                  FROM public.reservation_lines rl
                  JOIN public.reservations r
                    ON r.tenant_id = rl.tenant_id AND r.id = rl.reservation_id
                  JOIN public.orders o
                    ON o.tenant_id = r.tenant_id AND o.id = r.order_id
                 WHERE rl.tenant_id = order_tenant
                   AND rl.batch_id = target_batch
                   AND r.status = 'active'
                   AND o.id <> target_order
                   AND o.status IN ('pending_payment', 'enabled', 'in_preparation', 'ready');
            IF active_batch_orders >= max_allowed_orders THEN
                    RETURN false;
                END IF;
            END IF;
        """
    product_availability = (
        " AND p.is_available" if _column_exists(connection, "products", "is_available") else ""
    )
    reservation_guard = ""
    inventory_ledger_insert = ""
    if _table_exists(connection, "inventory_movements"):
        reservation_guard = """
            IF EXISTS (
                SELECT 1 FROM public.inventory_movements im
                 WHERE im.tenant_id = order_tenant
                   AND im.reservation_id = order_reservation
                   AND im.batch_id = target_batch
                   AND im.product_id = target_product
                   AND im.movement_type = 'reservation'
            ) THEN
                RETURN false;
            END IF;
        """
        inventory_ledger_insert = f"""
            INSERT INTO public.inventory_movements (
                id, tenant_id, batch_id, product_id, order_id, reservation_id,
                movement_type, quantity_delta, actor_user_id, reason
            ) VALUES (
                gen_random_uuid(), order_tenant, target_batch, target_product,
                target_order, order_reservation, 'reservation', -requested_quantity,
                {_USER_ID}, 'order_created'
            );
        """
    connection.exec_driver_sql(
        f"""CREATE OR REPLACE FUNCTION public.unifood_reserve_batch_product_for_order(
            target_order uuid,
            target_batch uuid,
            target_product uuid,
            requested_quantity integer
        )
        RETURNS boolean
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            order_tenant uuid;
            order_establishment uuid;
            order_reservation uuid;
            order_quantity integer;
            reservation_line_quantity integer;
            inventory_reserved boolean;
            max_allowed_orders integer;
            active_batch_orders bigint;
        BEGIN
            IF requested_quantity <= 0 THEN
                RETURN false;
            END IF;
            SELECT o.tenant_id, o.establishment_id
              INTO order_tenant, order_establishment
              FROM public.orders o
             WHERE o.id = target_order
               AND o.user_id = {_USER_ID}
               AND o.tenant_id = {_TENANT_ID}
               AND o.establishment_id = {_ESTABLISHMENT_ID}
               AND o.user_id = {_USER_ID}
               AND (
                    o.channel = 'digital'
                    OR (
                        o.channel = 'assisted'
                        AND public.unifood_has_permission(
                            'orders:assisted_create', o.tenant_id, o.establishment_id
                        )
                    )
               )
               AND o.status = 'pending_payment';
            IF NOT FOUND THEN
                RETURN false;
            END IF;
            SELECT r.id
              INTO order_reservation
              FROM public.reservations r
             WHERE r.tenant_id = order_tenant
               AND r.order_id = target_order
               AND r.status = 'active'
               AND r.expires_at > clock_timestamp()
             FOR UPDATE;
            IF NOT FOUND THEN
                RETURN false;
            END IF;
            SELECT COALESCE(SUM(ol.quantity), 0)
              INTO order_quantity
              FROM public.order_lines ol
             WHERE ol.tenant_id = order_tenant
               AND ol.order_id = target_order
               AND ol.batch_id = target_batch
               AND ol.product_id = target_product;
            IF order_quantity <> requested_quantity THEN
                RETURN false;
            END IF;
            SELECT COALESCE(SUM(rl.quantity), 0)
              INTO reservation_line_quantity
              FROM public.reservation_lines rl
             WHERE rl.tenant_id = order_tenant
               AND rl.reservation_id = order_reservation
               AND rl.batch_id = target_batch
               AND rl.product_id = target_product;
            IF reservation_line_quantity <> requested_quantity THEN
                RETURN false;
            END IF;
            {reservation_guard}
            {capacity_check}
            UPDATE public.batch_products bp
               SET available_quantity = bp.available_quantity - requested_quantity
             WHERE bp.tenant_id = order_tenant
               AND bp.batch_id = target_batch
               AND bp.product_id = target_product
               AND bp.available_quantity >= requested_quantity
               AND EXISTS (
                   SELECT 1 FROM public.batches b
                    WHERE b.tenant_id = bp.tenant_id
                      AND b.id = bp.batch_id
                      AND b.establishment_id = order_establishment
                       AND b.is_active
                       AND b.starts_at <= clock_timestamp()
                       AND b.ends_at > clock_timestamp()
                )
               AND EXISTS (
                   SELECT 1 FROM public.products p
                    WHERE p.tenant_id = bp.tenant_id
                      AND p.id = bp.product_id
                      AND p.establishment_id = order_establishment
                      AND p.is_active
                      {product_availability}
               );
            inventory_reserved := FOUND;
            IF NOT inventory_reserved THEN
                RETURN false;
            END IF;
            {inventory_ledger_insert}
            RETURN true;
        END
        $$"""
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_reserve_batch_product_for_order(uuid, uuid, uuid, integer) FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_reserve_batch_product_for_order(uuid, uuid, uuid, integer) TO unifood_app"
    )
    connection.exec_driver_sql(
        "GRANT UPDATE ON TABLE public.batch_products TO unifood_migrator"
    )


def _create_catalog_inventory_function(connection: Connection) -> None:
    ledger_adjustment = ""
    if _table_exists(connection, "inventory_movements"):
        ledger_adjustment = f"""
            IF quantity_delta <> 0 THEN
                INSERT INTO public.inventory_movements (
                    id, tenant_id, batch_id, product_id, movement_type,
                    quantity_delta, actor_user_id, reason
                ) VALUES (
                    gen_random_uuid(), target_tenant, target_batch, target_product,
                    'adjustment', quantity_delta,
                    {_USER_ID},
                    'manual_inventory_set'
                );
            END IF;
        """
    connection.exec_driver_sql(
        f"""CREATE OR REPLACE FUNCTION public.unifood_set_batch_product_quantity(
            target_row uuid,
            target_batch uuid,
            target_product uuid,
            requested_quantity integer
        )
        RETURNS boolean
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            target_tenant uuid;
            target_establishment uuid;
            previous_quantity integer;
            quantity_delta integer;
        BEGIN
            IF requested_quantity < 0 THEN
                RETURN false;
            END IF;
            SELECT b.tenant_id, b.establishment_id
              INTO target_tenant, target_establishment
              FROM public.batches b
              JOIN public.products p
                ON p.tenant_id = b.tenant_id
               AND p.establishment_id = b.establishment_id
             WHERE b.id = target_batch
               AND p.id = target_product
               AND b.tenant_id = {_TENANT_ID}
             FOR UPDATE OF b;
            IF NOT FOUND OR NOT public.unifood_has_permission(
                'batches:manage', target_tenant, target_establishment
            ) THEN
                RETURN false;
            END IF;
            SELECT bp.available_quantity
              INTO previous_quantity
              FROM public.batch_products bp
             WHERE bp.tenant_id = target_tenant
               AND bp.batch_id = target_batch
               AND bp.product_id = target_product
             FOR UPDATE;
            IF NOT FOUND THEN
                previous_quantity := 0;
            END IF;
            quantity_delta := requested_quantity - previous_quantity;
            INSERT INTO public.batch_products (
                id, tenant_id, batch_id, product_id, available_quantity
            ) VALUES (
                target_row, target_tenant, target_batch, target_product, requested_quantity
            )
            ON CONFLICT (tenant_id, batch_id, product_id)
            DO UPDATE SET available_quantity = EXCLUDED.available_quantity;
            {ledger_adjustment}
            RETURN true;
        END
        $$"""
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_set_batch_product_quantity(uuid, uuid, uuid, integer) FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_set_batch_product_quantity(uuid, uuid, uuid, integer) TO unifood_app, unifood_migrator"
    )
    if _table_exists(connection, "inventory_movements"):
        connection.exec_driver_sql(
            "REVOKE INSERT, UPDATE, DELETE ON TABLE public.inventory_movements FROM unifood_app"
        )


def _create_reservation_cancel_function(connection: Connection) -> None:
    if not _table_exists(connection, "inventory_movements"):
        return
    connection.exec_driver_sql(
        f"""CREATE OR REPLACE FUNCTION public.unifood_cancel_order_reservation(
            target_order uuid
        )
        RETURNS boolean
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        SET row_security = on
        AS $$
        DECLARE
            order_tenant uuid;
            order_establishment uuid;
            order_public_code text;
            order_current_status text;
            order_payment_status text;
            v_reservation_id uuid;
            reservation_status text;
            line_count integer;
            restored_count integer;
            released_count integer;
            updated_order_count integer;
            v_now timestamptz := clock_timestamp();
        BEGIN
            SELECT o.tenant_id, o.establishment_id, o.public_code, o.status, o.payment_status
              INTO order_tenant, order_establishment, order_public_code,
                   order_current_status, order_payment_status
              FROM public.orders o
             WHERE o.id = target_order
               AND o.tenant_id = {_TENANT_ID}
               AND o.user_id = {_USER_ID}
               AND (
                   (
                       o.channel = 'digital'
                       AND public.unifood_has_permission(
                           'orders:cancel_own', o.tenant_id, o.establishment_id
                       )
                   )
                   OR (
                       o.channel = 'assisted'
                       AND public.unifood_has_permission(
                           'orders:assisted_create', o.tenant_id, o.establishment_id
                       )
                   )
               )
             FOR UPDATE;
            IF NOT FOUND THEN
                RETURN false;
            END IF;

            SELECT r.id, r.status
              INTO v_reservation_id, reservation_status
              FROM public.reservations r
             WHERE r.tenant_id = order_tenant AND r.order_id = target_order
             FOR UPDATE;
            IF NOT FOUND THEN
                RETURN false;
            END IF;
            IF order_current_status = 'cancelled' AND reservation_status = 'released' THEN
                RETURN true;
            END IF;
            IF order_current_status <> 'pending_payment'
               OR order_payment_status <> 'pending'
               OR reservation_status <> 'active' THEN
                RETURN false;
            END IF;

            SELECT count(*) INTO line_count
              FROM public.reservation_lines rl
             WHERE rl.tenant_id = order_tenant AND rl.reservation_id = v_reservation_id;
            IF line_count = 0 THEN
                RAISE EXCEPTION USING MESSAGE =
                    'Reservation ' || v_reservation_id::text || ' has no inventory lines';
            END IF;

            UPDATE public.batch_products bp
               SET available_quantity = bp.available_quantity + rl.quantity
              FROM public.reservation_lines rl
             WHERE rl.tenant_id = order_tenant
               AND rl.reservation_id = v_reservation_id
               AND bp.tenant_id = rl.tenant_id
               AND bp.batch_id = rl.batch_id
               AND bp.product_id = rl.product_id;
            GET DIAGNOSTICS restored_count = ROW_COUNT;
            IF restored_count <> line_count THEN
                RAISE EXCEPTION USING MESSAGE =
                    'Could not restore every inventory line for reservation ' || v_reservation_id::text;
            END IF;

            INSERT INTO public.inventory_movements (
                id, tenant_id, batch_id, product_id, order_id, reservation_id,
                movement_type, quantity_delta, actor_user_id, reason
            )
            SELECT gen_random_uuid(), rl.tenant_id, rl.batch_id, rl.product_id,
                   target_order, v_reservation_id, 'release', rl.quantity,
                   {_USER_ID},
                   'customer_cancelled'
              FROM public.reservation_lines rl
             WHERE rl.tenant_id = order_tenant AND rl.reservation_id = v_reservation_id;

            UPDATE public.reservations
               SET status = 'released', released_at = v_now
             WHERE tenant_id = order_tenant AND id = v_reservation_id AND status = 'active';
            GET DIAGNOSTICS released_count = ROW_COUNT;
            IF released_count <> 1 THEN
                RAISE EXCEPTION USING MESSAGE =
                    'Reservation ' || v_reservation_id::text || ' changed during cancellation';
            END IF;

            UPDATE public.orders
               SET status = 'cancelled', updated_at = v_now
             WHERE tenant_id = order_tenant AND id = target_order
               AND status = 'pending_payment' AND payment_status = 'pending';
            GET DIAGNOSTICS updated_order_count = ROW_COUNT;
            IF updated_order_count <> 1 THEN
                RAISE EXCEPTION USING MESSAGE =
                    'Order ' || target_order::text || ' changed during cancellation';
            END IF;

            INSERT INTO public.audit_events
                (id, tenant_id, actor_user_id, action, entity_type, entity_id, details)
            VALUES
                (gen_random_uuid(), order_tenant,
                 {_USER_ID},
                 'reservation.cancelled', 'order', target_order::text,
                 json_build_object('reservation_id', v_reservation_id, 'line_count', line_count));
            INSERT INTO public.outbox_events (id, tenant_id, event_type, payload, attempts)
            VALUES
                (gen_random_uuid(), order_tenant, 'order.reservation_cancelled',
                 json_build_object('order_id', target_order, 'public_code', order_public_code,
                                   'reservation_id', v_reservation_id), 0);
            RETURN true;
        END
        $$"""
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.unifood_cancel_order_reservation(uuid) FROM PUBLIC"
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.unifood_cancel_order_reservation(uuid) TO unifood_app"
    )


def _install_global_and_identity_policies(connection: Connection) -> None:
    if _table_exists(connection, "tenants"):
        _install_policy(
            connection,
            "tenants",
            "tenant_read_scoped_or_saas",
            "SELECT",
            using=f"(id = {_TENANT_ID} AND public.unifood_has_permission('tenant:read', id, NULL)) OR {_SAAS_GRANT}",
        )
        write_scope = f"public.unifood_has_permission('tenants:manage', id, NULL) OR {_SAAS_GRANT}"
        _install_policy(connection, "tenants", "tenant_insert_saas", "INSERT", check=write_scope)
        _install_policy(
            connection,
            "tenants",
            "tenant_update_saas",
            "UPDATE",
            using=write_scope,
            check=write_scope,
        )
        _install_policy(connection, "tenants", "tenant_delete_saas", "DELETE", using=write_scope)

    if _table_exists(connection, "campuses"):
        _install_policy(
            connection,
            "campuses",
            "campus_public_read",
            "SELECT",
            using="is_active",
        )
        _install_policy(
            connection,
            "campuses",
            "campus_saas_read",
            "SELECT",
            using=_SAAS_GRANT,
        )
        _install_policy(
            connection,
            "campuses",
            "campus_insert_saas",
            "INSERT",
            check=_SAAS_GRANT,
        )
        _install_policy(
            connection,
            "campuses",
            "campus_update_saas",
            "UPDATE",
            using=_SAAS_GRANT,
            check=_SAAS_GRANT,
        )
        _install_policy(connection, "campuses", "campus_delete_saas", "DELETE", using=_SAAS_GRANT)

    if _table_exists(connection, "establishments"):
        _install_policy(
            connection,
            "establishments",
            "establishment_public_read",
            "SELECT",
            using=(
                "is_active AND EXISTS (SELECT 1 FROM public.campuses c "
                "WHERE c.id = establishments.site_id AND c.is_active) AND "
                "public.unifood_tenant_is_active(establishments.tenant_id)"
            ),
        )
        _install_policy(
            connection,
            "establishments",
            "establishment_staff_read",
            "SELECT",
            using=(
                f"tenant_id = {_TENANT_ID} AND "
                "(id = "
                f"{_ESTABLISHMENT_ID} OR public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
                "(public.unifood_has_permission('catalog:read', tenant_id, id) OR "
                "public.unifood_has_permission('establishments:manage', tenant_id, id) OR "
                f"{_SAAS_GRANT}) OR {_SAAS_GRANT}"
            ),
        )
        write_scope = (
            f"tenant_id = {_TENANT_ID} AND "
            "(public.unifood_has_permission('establishments:manage', tenant_id, id) OR "
            "public.unifood_has_permission('establishment:manage', tenant_id, id) OR "
            f"{_SAAS_GRANT})"
        )
        _install_policy(connection, "establishments", "establishment_insert_scoped", "INSERT", check=write_scope)
        _install_policy(
            connection,
            "establishments",
            "establishment_update_scoped",
            "UPDATE",
            using=write_scope,
            check=write_scope,
        )
        _install_policy(connection, "establishments", "establishment_delete_scoped", "DELETE", using=write_scope)

    if _table_exists(connection, "roles"):
        _install_policy(connection, "roles", "role_definition_read", "SELECT", using="true")
    if _table_exists(connection, "permissions"):
        _install_policy(connection, "permissions", "permission_definition_read", "SELECT", using="true")
    if _table_exists(connection, "role_permissions"):
        _install_policy(connection, "role_permissions", "role_permission_read", "SELECT", using="true")

    if _table_exists(connection, "user_memberships"):
        own = f"user_id = {_USER_ID}"
        _install_policy(
            connection,
            "user_memberships",
            "owner_read",
            "SELECT",
            using=own,
        )
        staff_scope = (
            f"tenant_id = {_TENANT_ID} AND "
            "public.unifood_has_permission('staff:manage', tenant_id, establishment_id)"
        )
        _install_policy(connection, "user_memberships", "membership_staff_read", "SELECT", using=staff_scope)
        _install_policy(connection, "user_memberships", "membership_staff_insert", "INSERT", check=staff_scope)
        _install_policy(connection, "user_memberships", "membership_staff_update", "UPDATE", using=staff_scope, check=staff_scope)

    if _table_exists(connection, "membership_roles"):
        own = f"user_id = {_USER_ID}"
        _install_policy(connection, "membership_roles", "membership_role_self_read", "SELECT", using=own)
        staff_scope = (
            f"tenant_id = {_TENANT_ID} AND EXISTS (SELECT 1 FROM public.user_memberships m "
            "WHERE m.tenant_id = membership_roles.tenant_id "
            "AND m.id = membership_roles.membership_id "
            "AND public.unifood_has_permission('staff:manage', m.tenant_id, m.establishment_id))"
        )
        _install_policy(connection, "membership_roles", "membership_role_staff_read", "SELECT", using=staff_scope)
        _install_policy(connection, "membership_roles", "membership_role_staff_insert", "INSERT", check=staff_scope)
        _install_policy(connection, "membership_roles", "membership_role_staff_delete", "DELETE", using=staff_scope)

    if _table_exists(connection, "establishment_memberships"):
        own = f"user_id = {_USER_ID}"
        _install_policy(
            connection,
            "establishment_memberships",
            "establishment_membership_self_read",
            "SELECT",
            using=own,
        )
        staff_scope = (
            f"tenant_id = {_TENANT_ID} AND "
            "public.unifood_has_permission('staff:manage', tenant_id, establishment_id)"
        )
        _install_policy(connection, "establishment_memberships", "establishment_membership_staff_read", "SELECT", using=staff_scope)
        _install_policy(connection, "establishment_memberships", "establishment_membership_staff_insert", "INSERT", check=staff_scope)
        _install_policy(connection, "establishment_memberships", "establishment_membership_staff_update", "UPDATE", using=staff_scope, check=staff_scope)

    if _table_exists(connection, "saas_admin_grants"):
        _install_policy(
            connection,
            "saas_admin_grants",
            "saas_grant_self_read",
            "SELECT",
            using=f"user_id = {_USER_ID}",
        )

    if _table_exists(connection, "users"):
        _install_policy(
            connection,
            "users",
            "user_self_or_login_lookup",
            "SELECT",
            using=f"id = {_USER_ID} OR email = {_LOOKUP_EMAIL}",
        )
        _install_policy(
            connection,
            "users",
            "user_self_insert",
            "INSERT",
            check=f"id = {_USER_ID}",
        )
        _install_policy(
            connection,
            "users",
            "user_self_update",
            "UPDATE",
            using=f"id = {_USER_ID}",
            check=f"id = {_USER_ID}",
        )
        staff_directory_scope = (
            f"EXISTS (SELECT 1 FROM public.user_memberships m WHERE m.user_id = users.id "
            f"AND m.tenant_id = {_TENANT_ID} AND "
            "public.unifood_has_permission('staff:manage', m.tenant_id, m.establishment_id))"
        )
        _install_policy(connection, "users", "user_staff_directory_read", "SELECT", using=staff_directory_scope)

    if _table_exists(connection, "sessions"):
        own = f"user_id = {_USER_ID} OR token_hash = {_SESSION_HASH}"
        _install_policy(connection, "sessions", "session_self_read", "SELECT", using=own)
        _install_policy(
            connection,
            "sessions",
            "session_self_insert",
            "INSERT",
            check=f"user_id = {_USER_ID}",
        )
        _install_policy(
            connection,
            "sessions",
            "session_self_update",
            "UPDATE",
            using=f"user_id = {_USER_ID}",
            check=f"user_id = {_USER_ID}",
        )

    if _table_exists(connection, "login_throttles"):
        throttle_scope = f"subject_hash = {_LOGIN_KEY}"
        _install_policy(
            connection,
            "login_throttles",
            "login_throttle_subject",
            "ALL",
            using=throttle_scope,
            check=throttle_scope,
        )

    if _table_exists(connection, "auth_audit_events"):
        _install_policy(
            connection,
            "auth_audit_events",
            "auth_audit_insert_actor",
            "INSERT",
            check=f"actor_user_id IS NULL OR actor_user_id = {_USER_ID}",
        )
        _install_policy(
            connection,
            "auth_audit_events",
            "auth_audit_owner_read",
            "SELECT",
            using=f"actor_user_id = {_USER_ID}",
        )
        _install_policy(
            connection,
            "auth_audit_events",
            "auth_audit_saas_read",
            "SELECT",
            using=_SAAS_GRANT,
        )


def _install_tenant_data_policies(
    connection: Connection, *, include_saas_reporting: bool = True
) -> None:
    availability_filter = (
        " AND is_available" if _column_exists(connection, "products", "is_available") else ""
    )
    availability_alias_filter = (
        " AND p.is_available"
        if _column_exists(connection, "products", "is_available")
        else ""
    )
    if _table_exists(connection, "product_categories"):
        _install_policy(
            connection,
            "product_categories",
            "public_catalog_read",
            "SELECT",
            using=(
                "is_active AND EXISTS (SELECT 1 FROM public.establishments e "
                "WHERE e.tenant_id = product_categories.tenant_id "
                "AND e.id = product_categories.establishment_id AND e.is_active)"
            ),
        )
        staff_scope = (
            f"tenant_id = {_TENANT_ID} AND "
            f"(establishment_id = {_ESTABLISHMENT_ID} OR "
            "public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
            "public.unifood_has_permission('catalog:read', tenant_id, establishment_id)"
        )
        write_scope = (
            f"tenant_id = {_TENANT_ID} AND "
            f"(establishment_id = {_ESTABLISHMENT_ID} OR "
            "public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
            "public.unifood_has_permission('catalog:manage', tenant_id, establishment_id)"
        )
        _install_policy(connection, "product_categories", "category_staff_read", "SELECT", using=f"({staff_scope}) OR {_SAAS_GRANT}")
        _install_policy(connection, "product_categories", "category_insert_scoped", "INSERT", check=f"({write_scope}) OR {_SAAS_GRANT}")
        _install_policy(connection, "product_categories", "category_update_scoped", "UPDATE", using=f"({write_scope}) OR {_SAAS_GRANT}", check=f"({write_scope}) OR {_SAAS_GRANT}")

    if _table_exists(connection, "products"):
        _install_policy(
            connection,
            "products",
            "public_catalog_read",
            "SELECT",
            using=(
                f"is_active{availability_filter} AND EXISTS (SELECT 1 FROM public.establishments e "
                "WHERE e.tenant_id = products.tenant_id AND e.id = products.establishment_id "
                "AND e.is_active)"
            ),
        )
        _install_policy(
            connection,
            "products",
            "catalog_staff_read",
            "SELECT",
            using=(
                f"tenant_id = {_TENANT_ID} AND "
                f"(establishment_id = {_ESTABLISHMENT_ID} OR "
                "public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
                "public.unifood_has_permission('catalog:read', tenant_id, establishment_id) OR "
                f"{_SAAS_GRANT}"
            ),
        )
        write_scope = (
            "(" +
            f"tenant_id = {_TENANT_ID} AND "
            f"(establishment_id = {_ESTABLISHMENT_ID} OR "
            "public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
            "public.unifood_has_permission('catalog:manage', tenant_id, establishment_id)) OR "
            f"{_SAAS_GRANT}"
        )
        _install_policy(connection, "products", "product_insert_scoped", "INSERT", check=write_scope)
        _install_policy(connection, "products", "product_update_scoped", "UPDATE", using=write_scope, check=write_scope)
        _install_policy(connection, "products", "product_delete_scoped", "DELETE", using=write_scope)

    if _table_exists(connection, "batches"):
        _install_policy(
            connection,
            "batches",
            "public_catalog_read",
            "SELECT",
            using=(
                "is_active AND EXISTS (SELECT 1 FROM public.establishments e "
                "WHERE e.tenant_id = batches.tenant_id AND e.id = batches.establishment_id "
                "AND e.is_active)"
            ),
        )
        _install_policy(
            connection,
            "batches",
            "batch_staff_read",
            "SELECT",
            using=(
                f"tenant_id = {_TENANT_ID} AND "
                f"(establishment_id = {_ESTABLISHMENT_ID} OR "
                "public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
                "public.unifood_has_permission('catalog:read', tenant_id, establishment_id) OR "
                f"{_SAAS_GRANT}"
            ),
        )
        write_scope = (
            "(" +
            f"tenant_id = {_TENANT_ID} AND "
            f"(establishment_id = {_ESTABLISHMENT_ID} OR "
            "public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
            "public.unifood_has_permission('batches:manage', tenant_id, establishment_id)) OR "
            f"{_SAAS_GRANT}"
        )
        _install_policy(connection, "batches", "batch_insert_scoped", "INSERT", check=write_scope)
        _install_policy(connection, "batches", "batch_update_scoped", "UPDATE", using=write_scope, check=write_scope)
        _install_policy(connection, "batches", "batch_delete_scoped", "DELETE", using=write_scope)

    if _table_exists(connection, "batch_products"):
        _install_policy(
            connection,
            "batch_products",
            "public_catalog_read",
            "SELECT",
            using=(
                "EXISTS (SELECT 1 FROM public.batches b WHERE b.tenant_id = batch_products.tenant_id "
                "AND b.id = batch_products.batch_id AND b.is_active) AND "
                "EXISTS (SELECT 1 FROM public.products p JOIN public.establishments e "
                "ON e.tenant_id = p.tenant_id AND e.id = p.establishment_id "
                "WHERE p.tenant_id = batch_products.tenant_id AND p.id = batch_products.product_id "
                f"AND p.is_active{availability_alias_filter} AND e.is_active)"
            ),
        )
        batch_product_staff_scope = (
            f"tenant_id = {_TENANT_ID} AND EXISTS (SELECT 1 FROM public.products p "
            "WHERE p.tenant_id = batch_products.tenant_id "
            "AND p.id = batch_products.product_id AND "
            f"(p.establishment_id = {_ESTABLISHMENT_ID} OR "
            "public.unifood_has_permission('tenant:read', p.tenant_id, NULL)) AND "
            "public.unifood_has_permission('catalog:read', p.tenant_id, p.establishment_id))"
        )
        if include_saas_reporting:
            batch_product_staff_scope = (
                f"({batch_product_staff_scope}) OR "
                "public.unifood_has_saas_permission('metrics:read')"
            )
        _install_policy(
            connection,
            "batch_products",
            "batch_product_staff_read",
            "SELECT",
            using=batch_product_staff_scope,
        )
        write_scope = (
            f"tenant_id = {_TENANT_ID} AND EXISTS (SELECT 1 FROM public.products p "
            "WHERE p.tenant_id = batch_products.tenant_id "
            "AND p.id = batch_products.product_id AND "
            f"(p.establishment_id = {_ESTABLISHMENT_ID} OR "
            "public.unifood_has_permission('tenant:read', p.tenant_id, NULL)) AND "
            "public.unifood_has_permission('batches:manage', p.tenant_id, p.establishment_id))"
        )
        _install_policy(connection, "batch_products", "batch_product_insert_scoped", "INSERT", check=write_scope)
        _install_policy(connection, "batch_products", "batch_product_delete_scoped", "DELETE", using=write_scope)

    if _table_exists(connection, "orders"):
        _install_policy(
            connection,
            "orders",
            "owner_read",
            "SELECT",
            using=f"user_id = {_USER_ID}",
        )
        staff_read = (
            f"tenant_id = {_TENANT_ID} AND "
            "(establishment_id = "
            f"{_ESTABLISHMENT_ID} OR public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
            "public.unifood_has_permission('orders:read', tenant_id, establishment_id)"
        )
        if include_saas_reporting:
            staff_read = (
                f"({staff_read}) OR public.unifood_has_saas_permission('metrics:read')"
            )
        _install_policy(connection, "orders", "orders_staff_read", "SELECT", using=staff_read)
        order_insert = (
            f"tenant_id = {_TENANT_ID} AND establishment_id = {_ESTABLISHMENT_ID} AND "
            "EXISTS (SELECT 1 FROM public.establishments e WHERE e.tenant_id = orders.tenant_id "
            "AND e.id = orders.establishment_id AND e.is_active) AND "
            f"((channel = 'digital' AND user_id = {_USER_ID}) OR "
            "public.unifood_has_permission('orders:assisted_create', tenant_id, establishment_id))"
        )
        _install_policy(connection, "orders", "orders_insert_scoped", "INSERT", check=order_insert)
        order_update = (
            f"tenant_id = {_TENANT_ID} AND "
            "(establishment_id = "
            f"{_ESTABLISHMENT_ID} OR public.unifood_has_permission('tenant:read', tenant_id, NULL)) AND "
            "(public.unifood_has_permission('orders:advance_preparation', tenant_id, establishment_id) OR "
            "public.unifood_has_permission('payments:confirm', tenant_id, establishment_id) OR "
            "public.unifood_has_permission('payments:reject', tenant_id, establishment_id) OR "
            "public.unifood_has_permission('payments:reconcile', tenant_id, establishment_id) OR "
            "public.unifood_has_permission('refunds:request', tenant_id, establishment_id) OR "
            "public.unifood_has_permission('pickup:validate', tenant_id, establishment_id))"
        )
        _install_policy(connection, "orders", "orders_update_staff", "UPDATE", using=order_update, check=order_update)

    if _table_exists(connection, "order_lines"):
        linked_order = (
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = order_lines.tenant_id "
            "AND o.id = order_lines.order_id AND "
            f"(o.user_id = {_USER_ID} OR public.unifood_has_permission('orders:read', o.tenant_id, o.establishment_id)))"
        )
        if include_saas_reporting:
            linked_order = (
                "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = order_lines.tenant_id "
                "AND o.id = order_lines.order_id AND "
                f"(o.user_id = {_USER_ID} OR "
                "public.unifood_has_permission('orders:read', o.tenant_id, o.establishment_id) OR "
                "public.unifood_has_saas_permission('metrics:read')))"
            )
        _install_policy(connection, "order_lines", "order_line_read_via_order", "SELECT", using=linked_order)
        create_scope = (
            f"tenant_id = {_TENANT_ID} AND "
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = order_lines.tenant_id "
            "AND o.id = order_lines.order_id AND "
            f"(o.user_id = {_USER_ID} OR public.unifood_has_permission('orders:assisted_create', o.tenant_id, o.establishment_id)))"
        )
        _install_policy(connection, "order_lines", "order_line_insert_via_order", "INSERT", check=create_scope)

    if _table_exists(connection, "order_incidents"):
        incident_order_permission = (
            "EXISTS (SELECT 1 FROM public.orders o "
            "WHERE o.tenant_id = order_incidents.tenant_id "
            "AND o.id = order_incidents.order_id AND ("
            "public.unifood_has_permission('incidents:create', o.tenant_id, o.establishment_id) "
            "OR public.unifood_has_permission('incidents:manage', o.tenant_id, o.establishment_id)))"
        )
        incident_insert_scope = (
            f"tenant_id = {_TENANT_ID} AND reporter_user_id = {_USER_ID} AND "
            f"{incident_order_permission}"
        )
        incident_manager_read = (
            "EXISTS (SELECT 1 FROM public.orders o "
            "WHERE o.tenant_id = order_incidents.tenant_id "
            "AND o.id = order_incidents.order_id "
            "AND public.unifood_has_permission('incidents:manage', o.tenant_id, o.establishment_id))"
        )
        incident_read_scope = (
            f"tenant_id = {_TENANT_ID} AND "
            f"((reporter_user_id = {_USER_ID} AND {incident_order_permission}) OR {incident_manager_read})"
        )
        if include_saas_reporting:
            incident_read_scope = (
                f"({incident_read_scope}) OR "
                "public.unifood_has_saas_permission('support:manage')"
            )
        _install_policy(
            connection,
            "order_incidents",
            "order_incident_read_scoped",
            "SELECT",
            using=incident_read_scope,
        )
        _install_policy(
            connection,
            "order_incidents",
            "order_incident_insert_scoped",
            "INSERT",
            check=incident_insert_scope,
        )
        if include_saas_reporting:
            incident_update_scope = (
                f"(tenant_id = {_TENANT_ID} AND {incident_manager_read}) OR "
                "public.unifood_has_saas_permission('support:manage')"
            )
            _install_policy(
                connection,
                "order_incidents",
                "order_incident_update_scoped",
                "UPDATE",
                using=incident_update_scope,
                check=incident_update_scope,
            )
        else:
            connection.exec_driver_sql(
                'DROP POLICY IF EXISTS "order_incident_update_scoped" ON "order_incidents"'
            )

    if _table_exists(connection, "reservations"):
        reservation_scope = (
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = reservations.tenant_id "
            "AND o.id = reservations.order_id AND "
            f"(o.user_id = {_USER_ID} OR public.unifood_has_permission('orders:read', o.tenant_id, o.establishment_id)))"
        )
        _install_policy(connection, "reservations", "reservation_read_via_order", "SELECT", using=reservation_scope)
        reservation_write = (
            f"tenant_id = {_TENANT_ID} AND "
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = reservations.tenant_id "
            "AND o.id = reservations.order_id AND "
            f"(o.user_id = {_USER_ID} OR public.unifood_has_permission('orders:assisted_create', o.tenant_id, o.establishment_id)))"
        )
        _install_policy(connection, "reservations", "reservation_insert_via_order", "INSERT", check=reservation_write)
        _install_policy(connection, "reservations", "reservation_update_via_order", "UPDATE", using=reservation_write, check=reservation_write)

    if _table_exists(connection, "reservation_lines"):
        line_scope = (
            "EXISTS (SELECT 1 FROM public.reservations r JOIN public.orders o "
            "ON o.tenant_id = r.tenant_id AND o.id = r.order_id "
            "WHERE r.tenant_id = reservation_lines.tenant_id AND r.id = reservation_lines.reservation_id "
            f"AND (o.user_id = {_USER_ID} OR public.unifood_has_permission('orders:read', o.tenant_id, o.establishment_id)))"
        )
        _install_policy(connection, "reservation_lines", "reservation_line_read_via_order", "SELECT", using=line_scope)
        _install_policy(connection, "reservation_lines", "reservation_line_insert_via_order", "INSERT", check=line_scope)
        _install_policy(connection, "reservation_lines", "reservation_line_update_via_order", "UPDATE", using=line_scope, check=line_scope)

    if _table_exists(connection, "inventory_movements"):
        movement_read = (
            f"tenant_id = {_TENANT_ID} AND ("
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = inventory_movements.tenant_id "
            "AND o.id = inventory_movements.order_id AND "
            f"(o.user_id = {_USER_ID} OR public.unifood_has_permission('orders:read', o.tenant_id, o.establishment_id))) "
            "OR EXISTS (SELECT 1 FROM public.batches b WHERE b.tenant_id = inventory_movements.tenant_id "
            "AND b.id = inventory_movements.batch_id AND "
            "public.unifood_has_permission('batches:manage', b.tenant_id, b.establishment_id)))"
        )
        _install_policy(
            connection,
            "inventory_movements",
            "inventory_movement_read_scoped",
            "SELECT",
            using=movement_read,
        )

    if _table_exists(connection, "payment_attempts"):
        payment_read = (
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = payment_attempts.tenant_id "
            "AND o.id = payment_attempts.order_id AND "
            f"(o.user_id = {_USER_ID} OR public.unifood_has_permission('payments:read', o.tenant_id, o.establishment_id)))"
        )
        _install_policy(connection, "payment_attempts", "payment_attempt_read_via_order", "SELECT", using=payment_read)
        payment_insert = (
            f"tenant_id = {_TENANT_ID} AND "
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = payment_attempts.tenant_id "
            "AND o.id = payment_attempts.order_id AND "
            "(public.unifood_has_permission('payments:confirm', o.tenant_id, o.establishment_id) OR "
            "public.unifood_has_permission('payments:reject', o.tenant_id, o.establishment_id) OR "
            "public.unifood_has_permission('payments:reconcile', o.tenant_id, o.establishment_id)))"
        )
        _install_policy(connection, "payment_attempts", "payment_attempt_insert_staff", "INSERT", check=payment_insert)
        payment_reconcile = (
            f"tenant_id = {_TENANT_ID} AND "
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = payment_attempts.tenant_id "
            "AND o.id = payment_attempts.order_id AND "
            "public.unifood_has_permission('payments:reconcile', o.tenant_id, o.establishment_id))"
        )
        _install_policy(
            connection,
            "payment_attempts",
            "payment_attempt_update_staff",
            "UPDATE",
            using=payment_reconcile,
            check=payment_reconcile,
        )

    if _table_exists(connection, "refund_requests"):
        refund_read = (
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = refund_requests.tenant_id "
            "AND o.id = refund_requests.order_id AND "
            f"(refund_requests.requested_by = {_USER_ID} OR "
            "public.unifood_has_permission('payments:read', o.tenant_id, o.establishment_id)))"
        )
        _install_policy(
            connection,
            "refund_requests",
            "refund_request_read_scoped",
            "SELECT",
            using=refund_read,
        )
        refund_insert = (
            f"tenant_id = {_TENANT_ID} AND requested_by = {_USER_ID} AND "
            "EXISTS (SELECT 1 FROM public.orders o WHERE o.tenant_id = refund_requests.tenant_id "
            "AND o.id = refund_requests.order_id AND "
            "public.unifood_has_permission('refunds:request', o.tenant_id, o.establishment_id))"
        )
        _install_policy(
            connection,
            "refund_requests",
            "refund_request_insert_staff",
            "INSERT",
            check=refund_insert,
        )

    if _table_exists(connection, "audit_events"):
        audit_tenant_read = (
            f"tenant_id = {_TENANT_ID} AND "
            "(public.unifood_has_permission('reports:read', tenant_id, NULL) OR "
            "public.unifood_has_permission('staff:manage', tenant_id, NULL) OR "
            f"{_SAAS_GRANT})"
        )
        if include_saas_reporting:
            audit_tenant_read = (
                f"({audit_tenant_read}) OR "
                "public.unifood_has_saas_permission('support:manage')"
            )
        _install_policy(connection, "audit_events", "audit_event_read_scoped", "SELECT", using=audit_tenant_read)
        audit_self_read = f"tenant_id = {_TENANT_ID} AND actor_user_id = {_USER_ID}"
        _install_policy(
            connection,
            "audit_events",
            "audit_event_self_read",
            "SELECT",
            using=audit_self_read,
        )
        audit_write = (
            f"tenant_id = {_TENANT_ID} AND "
            f"(actor_user_id IS NULL OR actor_user_id = {_USER_ID})"
        )
        _install_policy(connection, "audit_events", "audit_event_insert_scoped", "INSERT", check=audit_write)

    if _table_exists(connection, "outbox_events"):
        outbox_tenant = f"tenant_id = {_TENANT_ID}"
        _install_policy(connection, "outbox_events", "outbox_read_scoped", "SELECT", using=outbox_tenant)
        _install_policy(connection, "outbox_events", "outbox_insert_scoped", "INSERT", check=outbox_tenant)


def apply_rls(connection: Connection, *, include_saas_reporting: bool = True) -> None:
    """Enable forced RLS and install deny-by-default policies for PostgreSQL tables."""
    required_rbac = ("roles", "permissions", "role_permissions", *RBAC_TABLES[3:])
    if not all(_table_exists(connection, table) for table in required_rbac):
        # The legacy schema is upgraded in a later revision; keep this migration call harmless.
        return

    _ensure_runtime_object_privileges(connection)

    for table in RLS_TABLES:
        if _table_exists(connection, table):
            _enable_force_rls(connection, table)

    _create_authorization_functions(connection)
    _create_order_reservation_function(connection)
    _create_catalog_inventory_function(connection)
    _create_reservation_cancel_function(connection)
    _install_global_and_identity_policies(connection)
    _install_tenant_data_policies(
        connection, include_saas_reporting=include_saas_reporting
    )
    if not include_saas_reporting:
        connection.exec_driver_sql(
            "DROP FUNCTION IF EXISTS public.unifood_has_saas_permission(text)"
        )
