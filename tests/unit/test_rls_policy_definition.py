from __future__ import annotations

from unifood.persistence.rls import apply_rls


class RecordingConnection:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def exec_driver_sql(self, statement: str):
        self.statements.append(statement)
        return None


def test_reservation_sql_checks_batch_window_in_lock_and_stock_update() -> None:
    from unifood.persistence.rls import _create_order_reservation_function

    connection = RecordingConnection()
    _create_order_reservation_function(connection)
    definition = connection.statements[0]
    assert definition.count("b.starts_at <= clock_timestamp()") == 2
    assert definition.count("b.ends_at > clock_timestamp()") == 2
    lock_sql, update_sql = definition.split("UPDATE public.batch_products bp")
    for sql in (lock_sql, update_sql):
        assert "b.starts_at <= clock_timestamp()" in sql
        assert "b.ends_at > clock_timestamp()" in sql


def test_batch_window_migration_replaces_only_reservation_function(monkeypatch) -> None:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "db/migrations/versions/0015_reservation_batch_window.py"
    spec = importlib.util.spec_from_file_location("reservation_window_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    connection = RecordingConnection()
    monkeypatch.setattr(module.op, "get_bind", lambda: connection)
    module.upgrade()
    assert module.down_revision == "0014_phase12_reporting"
    assert len(connection.statements) == 4
    assert "CREATE OR REPLACE FUNCTION public.unifood_reserve_batch_product_for_order" in connection.statements[0]


def test_rls_is_forced_on_multitenant_and_rbac_tables() -> None:
    connection = RecordingConnection()
    apply_rls(connection)
    sql = "\n".join(connection.statements)

    for table in (
        "tenants",
        "campuses",
        "establishments",
        "user_memberships",
        "membership_roles",
        "establishment_memberships",
        "orders",
        "saas_admin_grants",
    ):
        assert f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY' in sql
        assert f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY' in sql


def test_saas_cross_tenant_access_uses_active_persisted_grant_not_guc() -> None:
    connection = RecordingConnection()
    apply_rls(connection)
    sql = "\n".join(connection.statements)

    assert "saas_admin_grants" in sql
    assert "app.is_saas_admin', true) = 'true'" not in sql
    assert '"owner_read" ON "orders" FOR ALL' not in sql


def test_owner_visibility_policies_are_read_only() -> None:
    connection = RecordingConnection()
    apply_rls(connection)
    policies = "\n".join(connection.statements)

    assert '"owner_read" ON "orders" FOR SELECT' in policies
    assert '"owner_read" ON "orders" FOR ALL' not in policies
    assert '"owner_read" ON "user_memberships" FOR SELECT' in policies


def test_authorization_helper_functions_are_not_executable_by_public() -> None:
    connection = RecordingConnection()
    apply_rls(connection)
    sql = "\n".join(connection.statements)

    assert "REVOKE ALL ON FUNCTION public.unifood_has_saas_admin_grant() FROM PUBLIC" in sql
    assert (
        "GRANT EXECUTE ON FUNCTION public.unifood_has_saas_admin_grant() TO unifood_app, unifood_migrator"
        in sql
    )
    assert "REVOKE ALL ON FUNCTION public.unifood_has_permission(text, uuid, uuid) FROM PUBLIC" in sql


def test_establishment_admin_can_manage_only_authorized_establishment() -> None:
    connection = RecordingConnection()
    apply_rls(connection)
    sql = "\n".join(connection.statements)

    assert "public.unifood_has_permission('establishment:manage', tenant_id, id)" in sql
