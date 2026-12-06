from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "db" / "migrations" / "versions"


def _load_revision(filename: str):
    spec = importlib.util.spec_from_file_location(f"test_{filename[:-3]}", VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_alembic_history_has_one_merged_head() -> None:
    config = Config()
    config.set_main_option("script_location", str(ROOT / "db" / "migrations"))
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1, f"Se esperaba una sola head Alembic y se encontraron: {heads}"


def test_manual_payments_revision_follows_order_incidents() -> None:
    config = Config()
    config.set_main_option("script_location", str(ROOT / "db" / "migrations"))
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_revision("0009_manual_payments").down_revision == "0008_order_incidents"


def test_kds_preparation_revision_is_the_single_head() -> None:
    config = Config()
    config.set_main_option("script_location", str(ROOT / "db" / "migrations"))
    scripts = ScriptDirectory.from_config(config)
    heads = scripts.get_heads()
    assert heads == ["0016_assisted_order_cancellation"]


def test_phase12_reporting_indexes_match_sqlalchemy_metadata() -> None:
    from unifood.persistence.models import Base

    revision = _load_revision("0014_phase12_reporting.py")
    for index_name, table_name, expected_columns in revision._REPORT_INDEXES:
        table = Base.metadata.tables[table_name]
        index = next((item for item in table.indexes if item.name == index_name), None)
        assert index is not None, f"Falta {index_name} en Base.metadata.{table_name}."
        assert tuple(column.name for column in index.columns) == expected_columns


@pytest.mark.parametrize(
    ("existing_columns", "expected_additions"),
    [
        ({"preparation_started_at", "ready_at"}, []),
        ({"preparation_started_at"}, [("orders", "ready_at", "public")]),
        (
            set(),
            [
                ("orders", "preparation_started_at", "public"),
                ("orders", "ready_at", "public"),
            ],
        ),
    ],
)
def test_kds_migration_adds_only_missing_timestamp_columns(
    monkeypatch: pytest.MonkeyPatch,
    existing_columns: set[str],
    expected_additions: list[tuple[str, str, str]],
) -> None:
    revision = _load_revision("0012_kds_preparation_timestamps.py")
    bind = object()
    additions: list[tuple[str, str, str | None]] = []

    class Inspector:
        def get_columns(self, table: str, schema: str | None = None) -> list[dict[str, str]]:
            assert table == "orders"
            assert schema == "public"
            return [{"name": name} for name in existing_columns]

    monkeypatch.setattr(
        revision.sa,
        "inspect",
        lambda inspected_bind: Inspector() if inspected_bind is bind else None,
    )
    monkeypatch.setattr(
        revision,
        "op",
        SimpleNamespace(
            get_bind=lambda: bind,
            add_column=lambda table, column, schema=None: additions.append(
                (table, column.name, schema)
            ),
        ),
    )

    revision.upgrade()

    assert additions == expected_additions


def test_full_migration_chain_from_legacy_initial_schema_on_postgres() -> None:
    admin_url_value = os.getenv("UNIFOOD_TEST_ADMIN_DATABASE_URL")
    if not admin_url_value:
        pytest.skip("Define UNIFOOD_TEST_ADMIN_DATABASE_URL para migrar una base temporal real.")

    admin_url = make_url(admin_url_value)
    maintenance_engine = create_engine(
        admin_url.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    database_name = f"unifood_upgrade_{uuid4().hex[:16]}"
    target_url = admin_url.set(database=database_name)
    target_url_text = target_url.render_as_string(hide_password=False)
    environment = os.environ.copy()
    environment.update(
        {
            "UNIFOOD_DATABASE_URL": target_url_text,
            "UNIFOOD_MIGRATION_DATABASE_URL": target_url_text,
            "UNIFOOD_ENV": "development",
            "UNIFOOD_DEMO_SEED": "false",
            "PYTHONPATH": os.pathsep.join(
                part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
            ),
        }
    )

    try:
        with maintenance_engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{database_name}"'))

        initial = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "0001_initial"],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert initial.returncode == 0, initial.stdout + initial.stderr

        target_engine = create_engine(target_url)
        try:
            with target_engine.begin() as connection:
                connection.execute(text("DROP TABLE IF EXISTS public.refund_requests CASCADE"))
                connection.execute(
                    text(
                        "ALTER TABLE public.payment_attempts "
                        "DROP CONSTRAINT IF EXISTS uq_payment_attempts_scope_id"
                    )
                )
                missing_legacy_constraint = connection.execute(
                    text(
                        "SELECT NOT EXISTS (SELECT 1 FROM pg_constraint "
                        "WHERE conname = 'uq_payment_attempts_scope_id' "
                        "AND conrelid = 'public.payment_attempts'::regclass)"
                    )
                ).scalar_one()
                assert missing_legacy_constraint
                missing_legacy_table = connection.execute(
                    text("SELECT to_regclass('public.refund_requests') IS NULL")
                ).scalar_one()
                assert missing_legacy_table

                legacy_policies = (
                    ("orders", "tenant_access", "ALL"),
                    ("payment_attempts", "tenant_access", "ALL"),
                    ("establishments", "public_catalog_read", "SELECT"),
                    ("campuses", "public_site_read", "SELECT"),
                    ("campuses", "saas_site_admin", "ALL"),
                    ("sessions", "session_self_or_lookup", "ALL"),
                    ("users", "user_self_or_login", "ALL"),
                )
                for table, policy, command in legacy_policies:
                    connection.execute(
                        text(f'DROP POLICY IF EXISTS "{policy}" ON public."{table}"')
                    )
                    clauses = " USING (true) WITH CHECK (true)" if command == "ALL" else " USING (true)"
                    connection.execute(
                        text(
                            f'CREATE POLICY "{policy}" ON public."{table}" '
                            f"FOR {command}{clauses}"
                        )
                    )
                legacy_policy_count = connection.execute(
                    text(
                        "SELECT count(*) FROM pg_policies WHERE policyname IN "
                        "('tenant_access', 'public_site_read', 'saas_site_admin', "
                        "'session_self_or_lookup', 'user_self_or_login')"
                    )
                ).scalar_one()
                assert legacy_policy_count == 6
                establishment_catalog_policy_count = connection.execute(
                    text(
                        "SELECT count(*) FROM pg_policies "
                        "WHERE tablename = 'establishments' "
                        "AND policyname = 'public_catalog_read'"
                    )
                ).scalar_one()
                assert establishment_catalog_policy_count == 1
        finally:
            target_engine.dispose()

        head = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert head.returncode == 0, head.stdout + head.stderr

        target_engine = create_engine(target_url)
        try:
            with target_engine.connect() as connection:
                current_revision = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                refund_table = connection.execute(
                    text("SELECT to_regclass('public.refund_requests')::text")
                ).scalar_one()
                payment_scope_constraint = connection.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_constraint "
                        "WHERE conname = 'uq_payment_attempts_scope_id' "
                        "AND conrelid = 'public.payment_attempts'::regclass)"
                    )
                ).scalar_one()
                legacy_policy_count = connection.execute(
                    text(
                        "SELECT count(*) FROM pg_policies WHERE policyname IN "
                        "('tenant_access', 'public_site_read', 'saas_site_admin', "
                        "'session_self_or_lookup', 'user_self_or_login')"
                    )
                ).scalar_one()
                establishment_catalog_policy_count = connection.execute(
                        text(
                            "SELECT count(*) FROM pg_policies "
                            "WHERE tablename = 'establishments' "
                            "AND policyname = 'public_catalog_read'"
                        )
                    ).scalar_one()
                order_columns = set(
                    connection.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'orders'"
                        )
                    ).scalars().all()
                )
                pickup_issue_function = connection.execute(
                    text(
                        "SELECT to_regprocedure("
                        "'public.unifood_issue_pickup_credential(uuid,text)') IS NOT NULL"
                    )
                ).scalar_one()
                report_index_count = connection.execute(
                    text(
                        "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
                        "AND indexname IN ('ix_orders_report_scope', "
                        "'ix_order_lines_report_order', 'ix_order_lines_report_product', "
                        "'ix_batches_report_close', 'ix_order_incidents_status_created', "
                        "'ix_audit_events_global_time')"
                    )
                ).scalar_one()
                saas_permission_helper = connection.execute(
                    text(
                        "SELECT to_regprocedure("
                        "'public.unifood_has_saas_permission(text)') IS NOT NULL"
                    )
                ).scalar_one()
                reporting_rls_table_count = connection.execute(
                    text(
                        "SELECT count(*) FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' AND c.relname IN "
                        "('orders', 'order_lines', 'batch_products', 'order_incidents', "
                        "'audit_events', 'auth_audit_events') "
                        "AND c.relrowsecurity AND c.relforcerowsecurity"
                    )
                ).scalar_one()
            with target_engine.begin() as connection:
                connection.execute(
                    text("GRANT USAGE, CREATE ON SCHEMA public TO unifood_migrator")
                )
                connection.execute(text("SET LOCAL ROLE unifood_migrator"))
                connection.execute(
                    text("CREATE TABLE public.runtime_grant_probe (id integer)")
                )
                runtime_table_grants = connection.execute(
                    text(
                        "SELECT has_table_privilege('unifood_app', "
                        "'public.runtime_grant_probe', 'SELECT') AND "
                        "has_table_privilege('unifood_app', "
                        "'public.runtime_grant_probe', 'INSERT') AND "
                        "has_table_privilege('unifood_app', "
                        "'public.runtime_grant_probe', 'UPDATE') AND "
                        "has_table_privilege('unifood_app', "
                        "'public.runtime_grant_probe', 'DELETE')"
                    )
                ).scalar_one()
        finally:
            target_engine.dispose()

        assert current_revision == "0016_assisted_order_cancellation"
        assert {
            "preparation_started_at",
            "ready_at",
            "pickup_credential_expires_at",
            "pickup_token_used_at",
        }.issubset(order_columns)
        assert pickup_issue_function
        assert report_index_count == 6
        assert saas_permission_helper
        assert reporting_rls_table_count == 6
        assert refund_table == "refund_requests"
        assert payment_scope_constraint
        assert legacy_policy_count == 0
        assert establishment_catalog_policy_count == 0
        assert runtime_table_grants
    finally:
        with maintenance_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database_name}" WITH (FORCE)'))
        maintenance_engine.dispose()


def test_active_membership_revision_targets_the_normalized_table_when_fk_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = _load_revision("0002_active_membership_context.py")
    bind = object()
    created_foreign_keys: list[tuple[object, ...]] = []

    class Inspector:
        def get_columns(self, table: str) -> list[dict[str, str]]:
            assert table == "sessions"
            return [{"name": "active_membership_id"}]

        def get_foreign_keys(self, table: str) -> list[dict[str, object]]:
            assert table == "sessions"
            return []

        def get_table_names(self, schema: str) -> list[str]:
            assert schema == "public"
            return ["user_memberships"]

    inspector = Inspector()
    monkeypatch.setattr(revision, "sa", SimpleNamespace(inspect=lambda _: inspector))
    monkeypatch.setattr(
        revision,
        "op",
        SimpleNamespace(
            get_bind=lambda: bind,
            create_foreign_key=lambda *args, **kwargs: created_foreign_keys.append(args),
        ),
    )

    revision.upgrade()

    assert len(created_foreign_keys) == 1
    assert created_foreign_keys[0][1:5] == (
        "sessions",
        "user_memberships",
        ["active_membership_id"],
        ["id"],
    )


def test_active_membership_revision_keeps_an_existing_normalized_fk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = _load_revision("0002_active_membership_context.py")
    bind = object()
    created_foreign_keys: list[tuple[object, ...]] = []

    class Inspector:
        def get_columns(self, table: str) -> list[dict[str, str]]:
            assert table == "sessions"
            return [{"name": "active_membership_id"}]

        def get_foreign_keys(self, table: str) -> list[dict[str, object]]:
            assert table == "sessions"
            return [
                {
                    "constrained_columns": ["active_membership_id"],
                    "referred_table": "user_memberships",
                    "referred_columns": ["id"],
                }
            ]

        def get_table_names(self, schema: str) -> list[str]:
            assert schema == "public"
            return ["user_memberships"]

    inspector = Inspector()
    monkeypatch.setattr(revision, "sa", SimpleNamespace(inspect=lambda _: inspector))
    monkeypatch.setattr(
        revision,
        "op",
        SimpleNamespace(
            get_bind=lambda: bind,
            create_foreign_key=lambda *args, **kwargs: created_foreign_keys.append(args),
        ),
    )

    revision.upgrade()

    assert created_foreign_keys == []


def test_rbac_migration_refuses_ambiguous_parallel_legacy_and_normalized_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = _load_revision("0003_multitenant_rbac.py")
    rename_calls: list[tuple[object, ...]] = []
    bind = object()

    class Inspector:
        def get_table_names(self, schema: str) -> list[str]:
            assert schema == "public"
            return ["memberships", "user_memberships"]

    monkeypatch.setattr(revision, "inspect", lambda _: Inspector())
    monkeypatch.setattr(
        revision,
        "op",
        SimpleNamespace(rename_table=lambda *args, **kwargs: rename_calls.append(args)),
    )

    with pytest.raises(RuntimeError, match="both"):
        revision._rename_legacy_table(bind, "memberships", "user_memberships")
    assert rename_calls == []


def test_rbac_migration_downgrade_stops_before_dropping_normalized_access_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = _load_revision("0003_multitenant_rbac.py")
    monkeypatch.setattr(
        revision,
        "op",
        SimpleNamespace(get_bind=lambda: pytest.fail("El downgrade no debe tocar la base.")),
    )

    with pytest.raises(RuntimeError, match="No se revierte"):
        revision.downgrade()
