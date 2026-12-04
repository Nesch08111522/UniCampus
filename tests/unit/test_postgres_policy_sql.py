from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Iterator
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from unifood.persistence.rls import _install_policy

@contextmanager
def _rollback_connection(engine) -> Iterator:
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()


def _create_scratch_database(url: str):
    admin_engine = create_engine(url)
    database_name = f"unifood_sql_{uuid4().hex}"
    with admin_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql(f'CREATE DATABASE "{database_name}"')
    test_engine = create_engine(make_url(url).set(database=database_name))
    return admin_engine, test_engine, database_name


ADMIN_URL = os.getenv("UNIFOOD_TEST_ADMIN_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL,
    reason="Define UNIFOOD_TEST_ADMIN_DATABASE_URL para probar DDL PostgreSQL real.",
)


def test_policy_with_role_clause_is_accepted_by_postgresql() -> None:
    engine = create_engine(ADMIN_URL)
    try:
        with _rollback_connection(engine) as connection:
            connection.exec_driver_sql("CREATE TEMP TABLE unifood_policy_order_probe (id integer)")
            _install_policy(
                connection,
                "unifood_policy_order_probe",
                "policy_role_order_probe",
                "SELECT",
                using="true",
                role="PUBLIC",
            )
            command = connection.scalar(
                text(
                    "SELECT cmd FROM pg_policies "
                    "WHERE tablename = 'unifood_policy_order_probe'"
                )
            )
        assert command == "SELECT"
    finally:
        engine.dispose()


def test_catalog_inventory_adjustment_executes_and_records_exact_delta() -> None:
    from uuid import uuid4

    from unifood.persistence.rls import _create_catalog_inventory_function

    admin_engine, engine, database_name = _create_scratch_database(ADMIN_URL)
    tenant_id, establishment_id, batch_id, product_id = (uuid4() for _ in range(4))
    try:
        with _rollback_connection(engine) as connection:
            connection.exec_driver_sql(
                "CREATE TABLE public.inventory_movements ("
                "id uuid, tenant_id uuid, batch_id uuid, product_id uuid, "
                "movement_type text, quantity_delta integer, actor_user_id uuid, reason text)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE public.batches (tenant_id uuid, id uuid, establishment_id uuid)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE public.products (tenant_id uuid, id uuid, establishment_id uuid)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE public.batch_products ("
                "id uuid, tenant_id uuid, batch_id uuid, product_id uuid, "
                "available_quantity integer, UNIQUE (tenant_id, batch_id, product_id))"
            )
            connection.exec_driver_sql(
                "CREATE FUNCTION public.unifood_has_permission(text, uuid, uuid) "
                "RETURNS boolean LANGUAGE sql IMMUTABLE AS 'SELECT true'"
            )
            connection.exec_driver_sql(
                """CREATE FUNCTION public.unifood_context_claims()
                RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
                    SELECT jsonb_build_object(
                        'tenant_id', NULLIF(current_setting('app.tenant_id', true), ''),
                        'user_id', NULLIF(current_setting('app.user_id', true), '')
                    )
                $$"""
            )
            _create_catalog_inventory_function(connection)
            connection.execute(
                text("INSERT INTO public.batches VALUES (:tenant, :batch, :establishment)"),
                {"tenant": tenant_id, "batch": batch_id, "establishment": establishment_id},
            )
            connection.execute(
                text("INSERT INTO public.products VALUES (:tenant, :product, :establishment)"),
                {"tenant": tenant_id, "product": product_id, "establishment": establishment_id},
            )
            connection.execute(
                text("SELECT set_config('app.tenant_id', :tenant, true)"),
                {"tenant": str(tenant_id)},
            )
            set_five = connection.scalar(
                text(
                    "SELECT public.unifood_set_batch_product_quantity "
                    "(:row, :batch, :product, 5)"
                ),
                {"row": uuid4(), "batch": batch_id, "product": product_id},
            )
            set_seven = connection.scalar(
                text(
                    "SELECT public.unifood_set_batch_product_quantity "
                    "(:row, :batch, :product, 7)"
                ),
                {"row": uuid4(), "batch": batch_id, "product": product_id},
            )
            stock = connection.scalar(
                text("SELECT available_quantity FROM public.batch_products")
            )
            deltas = connection.scalars(
                text(
                    "SELECT quantity_delta FROM public.inventory_movements "
                    "ORDER BY quantity_delta"
                )
            ).all()
        assert set_five is True
        assert set_seven is True
        assert stock == 7
        assert deltas == [2, 5]
    finally:
        engine.dispose()
        with admin_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{database_name}"')
        admin_engine.dispose()
