from __future__ import annotations

from dataclasses import dataclass, field

from unifood.persistence.rls import apply_rls


@dataclass
class RecordingConnection:
    statements: list[str] = field(default_factory=list)

    def exec_driver_sql(self, statement: str) -> None:
        self.statements.append(statement)


def _policy(connection: RecordingConnection, *, table: str, name: str) -> str:
    marker = f'CREATE POLICY "{name}" ON "{table}"'
    matches = [statement for statement in connection.statements if marker in statement]
    assert matches, f"No se encontró la política {name} para {table}."
    return matches[0]


def test_owner_policies_for_orders_and_memberships_are_select_only() -> None:
    connection = RecordingConnection()
    apply_rls(connection)  # type: ignore[arg-type]

    for table in ("orders", "user_memberships"):
        owner_policy = _policy(connection, table=table, name="owner_read")
        assert "FOR SELECT" in owner_policy
        assert "user_id = NULLIF(public.unifood_context_claims() ->> 'user_id', '')::uuid" in owner_policy
        assert "WITH CHECK" not in owner_policy


def test_staff_order_reads_require_scoped_order_permission() -> None:
    connection = RecordingConnection()
    apply_rls(connection)  # type: ignore[arg-type]

    staff_policy = _policy(connection, table="orders", name="orders_staff_read")
    assert "FOR SELECT" in staff_policy
    assert "tenant_id = NULLIF(public.unifood_context_claims() ->> 'tenant_id', '')::uuid" in staff_policy
    assert "unifood_has_permission('orders:read', tenant_id, establishment_id)" in staff_policy
    assert not any('CREATE POLICY "tenant_access"' in sql for sql in connection.statements)


def test_global_reporting_requires_explicit_saas_metrics_permission() -> None:
    connection = RecordingConnection()
    apply_rls(connection)  # type: ignore[arg-type]

    orders_policy = _policy(connection, table="orders", name="orders_staff_read")
    lines_policy = _policy(connection, table="order_lines", name="order_line_read_via_order")
    assert "unifood_has_saas_permission('metrics:read')" in orders_policy
    assert "unifood_has_saas_permission('metrics:read')" in lines_policy
