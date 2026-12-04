from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier, local
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from unifood.persistence.database import digest_session_token, set_rls_context
from unifood.persistence.models import (
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    EstablishmentMembership,
    InventoryMovement,
    Membership,
    MembershipRole,
    Order,
    OrderLine,
    Product,
    Reservation,
    ReservationLine,
    Role,
    SessionRecord,
    Tenant,
    User,
)
from unifood.processor.authentication_service import (
    AuthenticatedPrincipal,
    ContextSelectionError,
    select_active_context,
)
from unifood.processor.order_service import (
    OrderConflict,
    RequestedLine,
    StockUnavailable,
    cancel_student_order,
    create_assisted_order,
    create_student_order,
)
from unifood.processor.reservation_worker import run_expiration_cycle

ADMIN_URL = os.getenv("UNIFOOD_TEST_ADMIN_DATABASE_URL")
RUNTIME_URL = os.getenv("UNIFOOD_TEST_RUNTIME_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not RUNTIME_URL,
    reason="Define UNIFOOD_TEST_ADMIN_DATABASE_URL y UNIFOOD_TEST_RUNTIME_DATABASE_URL para PostgreSQL real.",
)


@pytest.fixture()
def multitenant_records():
    admin_engine = create_engine(ADMIN_URL, pool_pre_ping=True)
    runtime_engine = create_engine(RUNTIME_URL, pool_pre_ping=True)
    suffix = uuid4().hex[:10]
    tenant_a, tenant_b = uuid4(), uuid4()
    campus_id = uuid4()
    establishment_a1, establishment_a2, establishment_b1 = uuid4(), uuid4(), uuid4()
    worker_id, switcher_id, student_id = uuid4(), uuid4(), uuid4()
    product_a2 = uuid4()
    worker_membership_id = uuid4()
    switcher_membership_a1, switcher_membership_a2 = uuid4(), uuid4()
    other_membership_id = uuid4()
    session_id = uuid4()
    token, csrf = "integration-session-token", "integration-csrf-token"
    order_a1, order_a2, order_b1 = uuid4(), uuid4(), uuid4()

    with Session(admin_engine) as db, db.begin():
        db.add_all(
            [
                Tenant(id=tenant_a, name=f"Tenant A {suffix}", status="active"),
                Tenant(id=tenant_b, name=f"Tenant B {suffix}", status="active"),
                CampusSite(id=campus_id, code=f"C-{suffix}", name=f"Campus {suffix}", is_active=True),
                User(id=worker_id, email=f"worker-{suffix}@example.test", password_hash="x", display_name="Worker", is_active=True, is_saas_admin=False),
                User(id=switcher_id, email=f"switcher-{suffix}@example.test", password_hash="x", display_name="Switcher", is_active=True, is_saas_admin=False),
                User(id=student_id, email=f"student-{suffix}@example.test", password_hash="x", display_name="Student", is_active=True, is_saas_admin=False),
            ]
        )
        db.flush()
        db.add_all(
            [
                Establishment(id=establishment_a1, tenant_id=tenant_a, site_id=campus_id, slug=f"a1-{suffix}", name="A1", is_active=True),
                Establishment(id=establishment_a2, tenant_id=tenant_a, site_id=campus_id, slug=f"a2-{suffix}", name="A2", is_active=True),
                Establishment(id=establishment_b1, tenant_id=tenant_b, site_id=campus_id, slug=f"b1-{suffix}", name="B1", is_active=True),
                Membership(id=worker_membership_id, tenant_id=tenant_a, user_id=worker_id, establishment_id=establishment_a1, role="cashier", is_active=True),
                Membership(id=switcher_membership_a1, tenant_id=tenant_a, user_id=switcher_id, establishment_id=establishment_a1, role="cashier", is_active=True),
                Membership(id=switcher_membership_a2, tenant_id=tenant_a, user_id=switcher_id, establishment_id=establishment_a2, role="cashier", is_active=True),
                Membership(id=other_membership_id, tenant_id=tenant_b, user_id=student_id, establishment_id=establishment_b1, role="student", is_active=True),
                Product(id=product_a2, tenant_id=tenant_a, establishment_id=establishment_a2, name="A2 product", description="", price_cents=100, is_active=True),
                Order(id=order_a1, tenant_id=tenant_a, establishment_id=establishment_a1, user_id=worker_id, channel="digital", status="pending_payment", payment_status="pending", public_code=f"A1{suffix}", pickup_token_hash="1" * 64, idempotency_key=f"a1-{suffix}", total_cents=100, reservation_expires_at=datetime.now(UTC) + timedelta(minutes=5)),
                Order(id=order_a2, tenant_id=tenant_a, establishment_id=establishment_a2, user_id=student_id, channel="digital", status="pending_payment", payment_status="pending", public_code=f"A2{suffix}", pickup_token_hash="2" * 64, idempotency_key=f"a2-{suffix}", total_cents=100, reservation_expires_at=datetime.now(UTC) + timedelta(minutes=5)),
                Order(id=order_b1, tenant_id=tenant_b, establishment_id=establishment_b1, user_id=student_id, channel="digital", status="pending_payment", payment_status="pending", public_code=f"B1{suffix}", pickup_token_hash="3" * 64, idempotency_key=f"b1-{suffix}", total_cents=100, reservation_expires_at=datetime.now(UTC) + timedelta(minutes=5)),
            ]
        )
        db.flush()
        db.add_all(
            [
                EstablishmentMembership(id=uuid4(), tenant_id=tenant_a, user_id=worker_id, membership_id=worker_membership_id, establishment_id=establishment_a1, is_active=True),
                EstablishmentMembership(id=uuid4(), tenant_id=tenant_a, user_id=switcher_id, membership_id=switcher_membership_a1, establishment_id=establishment_a1, is_active=True),
                EstablishmentMembership(id=uuid4(), tenant_id=tenant_a, user_id=switcher_id, membership_id=switcher_membership_a2, establishment_id=establishment_a2, is_active=True),
                EstablishmentMembership(id=uuid4(), tenant_id=tenant_b, user_id=student_id, membership_id=other_membership_id, establishment_id=establishment_b1, is_active=True),
                SessionRecord(id=session_id, user_id=switcher_id, active_membership_id=None, active_establishment_id=None, token_hash=digest_session_token(token), csrf_token_hash=digest_session_token(csrf), expires_at=datetime.now(UTC) + timedelta(hours=1)),
            ]
        )
        db.flush()
        cashier_role_id = db.scalar(select(Role.id).where(Role.code == "cashier"))
        student_role_id = db.scalar(select(Role.id).where(Role.code == "student"))
        assert cashier_role_id is not None, "La migración debe sembrar los roles RBAC del sistema."
        assert student_role_id is not None, "La migración debe sembrar el rol de estudiante."
        db.add_all(
            [
                MembershipRole(id=uuid4(), tenant_id=tenant_a, membership_id=worker_membership_id, user_id=worker_id, role_id=cashier_role_id),
                MembershipRole(id=uuid4(), tenant_id=tenant_a, membership_id=switcher_membership_a1, user_id=switcher_id, role_id=cashier_role_id),
                MembershipRole(id=uuid4(), tenant_id=tenant_a, membership_id=switcher_membership_a2, user_id=switcher_id, role_id=cashier_role_id),
                MembershipRole(id=uuid4(), tenant_id=tenant_b, membership_id=other_membership_id, user_id=student_id, role_id=student_role_id),
            ]
        )

    records = {
        "admin_engine": admin_engine,
        "runtime_engine": runtime_engine,
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "establishment_a1": establishment_a1,
        "establishment_a2": establishment_a2,
        "establishment_b1": establishment_b1,
        "worker_id": worker_id,
        "worker_membership_id": worker_membership_id,
        "switcher_id": switcher_id,
        "student_id": student_id,
        "switcher_membership_a1": switcher_membership_a1,
        "switcher_membership_a2": switcher_membership_a2,
        "other_membership_id": other_membership_id,
        "session_id": session_id,
        "token": token,
        "csrf": csrf,
        "order_a1": order_a1,
        "order_a2": order_a2,
        "order_b1": order_b1,
        "product_a2": product_a2,
        "extra_order_ids": [],
    }
    try:
        yield records
    finally:
        with Session(admin_engine) as db, db.begin():
            db.execute(text("DELETE FROM sessions WHERE id = :id"), {"id": session_id})
            db.execute(text("DELETE FROM orders WHERE id IN (:a1, :a2, :b1)"), {"a1": order_a1, "a2": order_a2, "b1": order_b1})
            for extra_order_id in records["extra_order_ids"]:
                db.execute(text("DELETE FROM orders WHERE id = :id"), {"id": extra_order_id})
            db.execute(text("DELETE FROM auth_audit_events WHERE actor_user_id IN (:worker, :switcher, :student)"), {"worker": worker_id, "switcher": switcher_id, "student": student_id})
            db.execute(text("DELETE FROM audit_events WHERE actor_user_id IN (:worker, :switcher, :student)"), {"worker": worker_id, "switcher": switcher_id, "student": student_id})
            db.execute(text("DELETE FROM audit_events WHERE tenant_id IN (:a, :b)"), {"a": tenant_a, "b": tenant_b})
            db.execute(text("DELETE FROM outbox_events WHERE tenant_id IN (:a, :b)"), {"a": tenant_a, "b": tenant_b})
            db.execute(text("DELETE FROM establishment_memberships WHERE membership_id IN (:m1, :m2, :m3, :m4)"), {"m1": worker_membership_id, "m2": switcher_membership_a1, "m3": switcher_membership_a2, "m4": other_membership_id})
            db.execute(text("DELETE FROM membership_roles WHERE membership_id IN (:m1, :m2, :m3, :m4)"), {"m1": worker_membership_id, "m2": switcher_membership_a1, "m3": switcher_membership_a2, "m4": other_membership_id})
            db.execute(text("DELETE FROM user_memberships WHERE id IN (:m1, :m2, :m3, :m4)"), {"m1": worker_membership_id, "m2": switcher_membership_a1, "m3": switcher_membership_a2, "m4": other_membership_id})
            db.execute(text("DELETE FROM establishments WHERE id IN (:a1, :a2, :b1)"), {"a1": establishment_a1, "a2": establishment_a2, "b1": establishment_b1})
            db.execute(text("DELETE FROM users WHERE id IN (:worker, :switcher, :student)"), {"worker": worker_id, "switcher": switcher_id, "student": student_id})
            db.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": tenant_a, "b": tenant_b})
            db.execute(text("DELETE FROM campuses WHERE id = :id"), {"id": campus_id})
        runtime_engine.dispose()
        admin_engine.dispose()


def _set_context(db: Session, *, user_id, tenant_id=None, establishment_id=None) -> None:
    set_rls_context(
        db,
        user_id=user_id,
        tenant_id=tenant_id,
        establishment_id=establishment_id,
    )


def _set_untrusted_context(db: Session, *, user_id, tenant_id=None, establishment_id=None) -> None:
    db.execute(
        text(
            "SELECT set_config('app.user_id', :user_id, true), "
            "set_config('app.tenant_id', :tenant_id, true), "
            "set_config('app.establishment_id', :establishment_id, true)"
        ),
        {
            "user_id": str(user_id),
            "tenant_id": str(tenant_id) if tenant_id else "",
            "establishment_id": str(establishment_id) if establishment_id else "",
        },
    )


def test_runtime_role_is_not_superuser_or_bypassrls(multitenant_records) -> None:
    with multitenant_records["runtime_engine"].connect() as conn:
        row = conn.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
    assert row.rolsuper is False
    assert row.rolbypassrls is False


def test_runtime_role_has_migrated_table_grants_and_required_fk_lock_privilege(
    multitenant_records,
) -> None:
    with multitenant_records["runtime_engine"].connect() as conn:
        missing = conn.execute(
            text(
                "WITH required(table_name, privilege_name) AS (VALUES "
                "('saas_admin_grants', 'SELECT'), ('saas_admin_grants', 'INSERT'), "
                "('saas_admin_grants', 'UPDATE'), ('saas_admin_grants', 'DELETE'), "
                "('membership_roles', 'SELECT'), ('membership_roles', 'INSERT'), "
                "('membership_roles', 'UPDATE'), ('membership_roles', 'DELETE'), "
                "('order_incidents', 'SELECT'), ('order_incidents', 'INSERT'), "
                "('order_incidents', 'UPDATE'), ('order_incidents', 'DELETE'), "
                "('inventory_movements', 'SELECT'), "
                "('refund_requests', 'SELECT'), ('refund_requests', 'INSERT'), "
                "('refund_requests', 'UPDATE'), ('refund_requests', 'DELETE'), "
                "('batch_products', 'SELECT'), ('batch_products', 'INSERT'), ('batch_products', 'UPDATE'), "
                "('batch_products', 'DELETE')) "
                "SELECT table_name, privilege_name FROM required "
                "WHERE NOT has_table_privilege("
                "current_user, 'public.' || quote_ident(table_name), privilege_name) "
                "ORDER BY table_name, privilege_name"
            )
        ).all()
        direct_stock_update = conn.scalar(
            text(
                "SELECT has_table_privilege(current_user, "
                "'public.batch_products', 'UPDATE')"
            )
        )
        direct_ledger_write = conn.scalar(
            text(
                "SELECT has_table_privilege(current_user, "
                "'public.inventory_movements', 'INSERT') OR "
                "has_table_privilege(current_user, "
                "'public.inventory_movements', 'UPDATE') OR "
                "has_table_privilege(current_user, "
                "'public.inventory_movements', 'DELETE')"
            )
        )
    with multitenant_records["admin_engine"].connect() as conn:
        definer_stock_update = conn.scalar(
            text(
                "SELECT has_table_privilege('unifood_migrator', "
                "'public.batch_products', 'UPDATE')"
            )
        )
    assert missing == []
    assert direct_stock_update is True
    assert definer_stock_update is True
    assert direct_ledger_write is False


def test_product_updated_at_has_a_database_default(multitenant_records) -> None:
    with multitenant_records["admin_engine"].connect() as conn:
        default = conn.scalar(
            text(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'products' "
                "AND column_name = 'updated_at'"
            )
        )
    assert default is not None


def test_inactive_tenant_establishment_is_hidden_from_public_catalog(multitenant_records) -> None:
    records = multitenant_records
    tenant_id = records["tenant_b"]
    establishment_id = records["establishment_b1"]
    with Session(records["admin_engine"]) as db, db.begin():
        tenant = db.get(Tenant, tenant_id)
        assert tenant is not None
        tenant.status = "inactive"
    try:
        with Session(records["runtime_engine"]) as db, db.begin():
            _set_context(db, user_id=uuid4())
            visible = db.scalars(select(Establishment.id).where(Establishment.id == establishment_id)).all()
        assert visible == []
    finally:
        with Session(records["admin_engine"]) as db, db.begin():
            tenant = db.get(Tenant, tenant_id)
            assert tenant is not None
            tenant.status = "active"


def test_direct_sql_cannot_read_orders_from_another_tenant(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(db, user_id=records["worker_id"], tenant_id=records["tenant_b"], establishment_id=records["establishment_b1"])
        rows = db.execute(text("SELECT id FROM orders WHERE tenant_id = :tenant_id"), {"tenant_id": records["tenant_b"]}).all()
    assert rows == []


def test_runtime_cannot_impersonate_another_user_by_setting_gucs(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_untrusted_context(
            db,
            user_id=records["student_id"],
            tenant_id=records["tenant_b"],
            establishment_id=records["establishment_b1"],
        )
        rows = db.execute(
            text("SELECT id FROM orders WHERE id = :order_id"),
            {"order_id": records["order_b1"]},
        ).all()
    assert rows == []


def test_runtime_cannot_lookup_another_user_by_setting_lookup_email(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["admin_engine"]) as db:
        target_email = db.scalar(
            select(User.email).where(User.id == records["student_id"])
        )
    with Session(records["runtime_engine"]) as db, db.begin():
        db.execute(
            text("SELECT set_config('app.lookup_email', :email, true)"),
            {"email": target_email},
        )
        rows = db.execute(
            text("SELECT id FROM users WHERE id = :user_id"),
            {"user_id": records["student_id"]},
        ).all()
    assert rows == []


def test_runtime_order_incidents_are_limited_to_authorized_establishment(multitenant_records) -> None:
    records = multitenant_records
    incident_id = uuid4()
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(
            db,
            user_id=records["worker_id"],
            tenant_id=records["tenant_a"],
            establishment_id=records["establishment_a1"],
        )
        db.execute(
            text(
                "INSERT INTO order_incidents "
                "(id, tenant_id, order_id, reporter_user_id, category, priority, description, status) "
                "VALUES (:id, :tenant, :order_id, :reporter, 'other', 'low', 'Operational note', 'open')"
            ),
            {
                "id": incident_id,
                "tenant": records["tenant_a"],
                "order_id": records["order_a1"],
                "reporter": records["worker_id"],
            },
        )
        own_rows = db.execute(
            text("SELECT id FROM order_incidents WHERE id = :id"), {"id": incident_id}
        ).all()
        foreign_rows = db.execute(
            text("SELECT id FROM order_incidents WHERE order_id = :order_id"),
            {"order_id": records["order_a2"]},
        ).all()
    assert own_rows == [(incident_id,)]
    assert foreign_rows == []

    with Session(records["runtime_engine"]) as db:
        with pytest.raises(DBAPIError):
            with db.begin():
                _set_context(
                    db,
                    user_id=records["worker_id"],
                    tenant_id=records["tenant_a"],
                    establishment_id=records["establishment_a1"],
                )
                db.execute(
                    text(
                        "INSERT INTO order_incidents "
                        "(id, tenant_id, order_id, reporter_user_id, category, priority, description, status) "
                        "VALUES (:id, :tenant, :order_id, :reporter, 'other', 'low', 'Forbidden', 'open')"
                    ),
                    {
                        "id": uuid4(),
                        "tenant": records["tenant_a"],
                        "order_id": records["order_a2"],
                        "reporter": records["worker_id"],
                    },
                )


def test_worker_cannot_read_orders_at_unassigned_establishment(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(db, user_id=records["worker_id"], tenant_id=records["tenant_a"], establishment_id=records["establishment_a2"])
        rows = db.execute(text("SELECT id FROM orders WHERE establishment_id = :id"), {"id": records["establishment_a2"]}).all()
    assert rows == []


def test_runtime_writes_are_rejected_outside_authorized_scope(multitenant_records) -> None:
    records = multitenant_records
    with records["runtime_engine"].connect() as conn:
        can_insert = conn.scalar(text("SELECT has_table_privilege(current_user, 'public.payment_attempts', 'INSERT')"))
    assert can_insert is True
    with Session(records["runtime_engine"]) as db:
        with pytest.raises(DBAPIError):
            with db.begin():
                _set_context(db, user_id=records["worker_id"], tenant_id=records["tenant_b"], establishment_id=records["establishment_b1"])
                db.execute(
                    text("INSERT INTO payment_attempts (id, tenant_id, order_id, amount_cents, method, status) VALUES (:id, :tenant_id, :order_id, 100, 'cash', 'pending')"),
                    {"id": uuid4(), "tenant_id": records["tenant_b"], "order_id": records["order_b1"]},
                )


def test_worker_cannot_write_to_an_unassigned_establishment(multitenant_records) -> None:
    records = multitenant_records
    with records["runtime_engine"].connect() as conn:
        can_update = conn.scalar(text("SELECT has_table_privilege(current_user, 'public.products', 'UPDATE')"))
    assert can_update is True
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(db, user_id=records["worker_id"], tenant_id=records["tenant_a"], establishment_id=records["establishment_a2"])
        result = db.execute(text("UPDATE products SET price_cents = 999 WHERE id = :id"), {"id": records["product_a2"]})
        assert result.rowcount == 0


def test_student_cannot_create_payment_attempt_in_own_tenant(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"]) as db:
        with pytest.raises(DBAPIError):
            with db.begin():
                _set_context(db, user_id=records["student_id"], tenant_id=records["tenant_b"], establishment_id=records["establishment_b1"])
                db.execute(
                    text("INSERT INTO payment_attempts (id, tenant_id, order_id, amount_cents, method, status) VALUES (:id, :tenant_id, :order_id, 100, 'cash', 'pending')"),
                    {"id": uuid4(), "tenant_id": records["tenant_b"], "order_id": records["order_b1"]},
                )


def test_context_selection_rejects_membership_of_another_user(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"], expire_on_commit=False) as db:
        memberships = (
            Membership(id=records["switcher_membership_a1"], tenant_id=records["tenant_a"], user_id=records["switcher_id"], establishment_id=records["establishment_a1"], role="cashier", is_active=True),
            Membership(id=records["switcher_membership_a2"], tenant_id=records["tenant_a"], user_id=records["switcher_id"], establishment_id=records["establishment_a2"], role="cashier", is_active=True),
        )
        session_record = SessionRecord(
            id=records["session_id"], user_id=records["switcher_id"], active_membership_id=None,
            active_establishment_id=None, token_hash=digest_session_token(records["token"]),
            csrf_token_hash=digest_session_token(records["csrf"]),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        principal = AuthenticatedPrincipal(
            user=User(id=records["switcher_id"], email="context-switcher@example.test", password_hash="x", display_name="Switcher", is_active=True, is_saas_admin=False),
            session=session_record, memberships=memberships,
        )
        selected = select_active_context(
            db, principal=principal, membership_id=records["switcher_membership_a2"],
            establishment_id=records["establishment_a2"], csrf_token=records["csrf"],
        )
        assert selected.session.active_establishment_id == records["establishment_a2"]
        with pytest.raises(ContextSelectionError):
            select_active_context(
                db, principal=principal, membership_id=records["switcher_membership_a1"],
                establishment_id=records["establishment_a2"], csrf_token=records["csrf"],
            )
        with pytest.raises(ContextSelectionError):
            select_active_context(
                db, principal=principal, membership_id=records["other_membership_id"],
                establishment_id=records["establishment_b1"], csrf_token=records["csrf"],
            )
        with db.begin():
            _set_context(db, user_id=records["switcher_id"])
            own_audit_events = db.scalar(
                text("SELECT count(*) FROM auth_audit_events WHERE actor_user_id = :id"),
                {"id": records["switcher_id"]},
            )
            other_audit_events = db.scalar(
                text("SELECT count(*) FROM auth_audit_events WHERE actor_user_id = :id"),
                {"id": records["worker_id"]},
            )
        assert own_audit_events == 1
        assert other_audit_events == 0


def test_rbac_permission_is_limited_to_active_establishment(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(db, user_id=records["switcher_id"], tenant_id=records["tenant_a"], establishment_id=records["establishment_a1"])
        active_allowed = db.scalar(text("SELECT public.unifood_has_permission('payments:confirm', :tenant_id, :establishment_id)"), {"tenant_id": records["tenant_a"], "establishment_id": records["establishment_a1"]})
        other_allowed = db.scalar(text("SELECT public.unifood_has_permission('payments:confirm', :tenant_id, :establishment_id)"), {"tenant_id": records["tenant_a"], "establishment_id": records["establishment_a2"]})
    assert active_allowed is True
    assert other_allowed is False


def test_transaction_local_context_does_not_leak_on_pooled_connection(multitenant_records) -> None:
    engine = multitenant_records["runtime_engine"]
    with engine.connect() as conn:
        with conn.begin():
            conn.execute(text("SELECT set_config('app.user_id', '11111111-1111-1111-1111-111111111111', true), set_config('app.tenant_id', '22222222-2222-2222-2222-222222222222', true), set_config('app.establishment_id', '33333333-3333-3333-3333-333333333333', true)"))
        with conn.begin():
            values = conn.execute(text("SELECT current_setting('app.user_id', true), current_setting('app.tenant_id', true), current_setting('app.establishment_id', true)")).one()
    assert all(value in (None, "") for value in values)


def test_signed_context_is_transaction_bound_and_cannot_be_replayed(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"]) as db, db.begin():
        set_rls_context(
            db,
            user_id=records["student_id"],
            tenant_id=records["tenant_b"],
            establishment_id=records["establishment_b1"],
        )
        accepted_user = db.scalar(
            text("SELECT public.unifood_context_claims() ->> 'user_id'")
        )
        old_payload, old_signature = db.execute(
            text(
                "SELECT current_setting('app.context_payload', true), "
                "current_setting('app.context_signature', true)"
            )
        ).one()
    assert accepted_user == str(records["student_id"])

    with Session(records["runtime_engine"]) as db, db.begin():
        _set_untrusted_context(
            db,
            user_id=records["student_id"],
            tenant_id=records["tenant_b"],
            establishment_id=records["establishment_b1"],
        )
        db.execute(
            text(
                "SELECT set_config('app.context_payload', :payload, true), "
                "set_config('app.context_signature', :signature, true)"
            ),
            {"payload": old_payload, "signature": old_signature},
        )
        replayed_claims = db.scalar(text("SELECT public.unifood_context_claims()"))
    assert replayed_claims is None


def test_runtime_cannot_read_rls_context_signing_key(multitenant_records) -> None:
    with multitenant_records["runtime_engine"].connect() as conn:
        schema_usage = conn.scalar(
            text(
                "SELECT has_schema_privilege(current_user, 'unifood_private', 'USAGE')"
            )
        )
    assert schema_usage is False
    with multitenant_records["runtime_engine"].connect() as conn:
        with pytest.raises(DBAPIError):
            conn.execute(
                text("SELECT context_key FROM unifood_private.rls_context_keys")
            ).all()


def _seed_reservation_case(
    records,
    *,
    count: int,
    stock: int,
    due_at: datetime | None = None,
    seed_ledger: bool = False,
    user_id=None,
    max_orders: int | None = None,
):
    tenant_id = records["tenant_a"]
    establishment_id = records["establishment_a1"]
    user_id = user_id or records["worker_id"]
    now = datetime.now(UTC)
    batch_id, product_id = uuid4(), uuid4()
    order_ids = [uuid4() for _ in range(count)]
    reservation_ids = [uuid4() for _ in range(count)]
    expiry = due_at or now + timedelta(minutes=5)
    with Session(records["admin_engine"]) as db, db.begin():
        db.add_all([
            Product(id=product_id, tenant_id=tenant_id, establishment_id=establishment_id, name="Concurrent reservation test", description="", price_cents=100, is_active=True, is_available=True),
            Batch(id=batch_id, tenant_id=tenant_id, establishment_id=establishment_id, name="Concurrent reservation test", starts_at=now - timedelta(minutes=1), ends_at=now + timedelta(hours=1), is_active=True, max_orders=max_orders),
        ])
        db.flush()
        db.add(BatchProduct(tenant_id=tenant_id, batch_id=batch_id, product_id=product_id, available_quantity=stock))
        db.flush()
        for order_id in order_ids:
            db.add(Order(id=order_id, tenant_id=tenant_id, establishment_id=establishment_id, user_id=user_id, channel="digital", status="pending_payment", payment_status="pending", public_code=f"T{uuid4().hex[:8]}", pickup_token_hash="1" * 64, idempotency_key=f"reservation-case-{uuid4().hex}", total_cents=100, reservation_expires_at=expiry))
        db.flush()
        db.add_all([Reservation(id=reservation_id, tenant_id=tenant_id, order_id=order_id, status="active", expires_at=expiry) for order_id, reservation_id in zip(order_ids, reservation_ids, strict=True)])
        db.flush()
        db.add_all(
            [OrderLine(tenant_id=tenant_id, order_id=order_id, batch_id=batch_id, product_id=product_id, product_name_snapshot="Concurrent reservation test", quantity=1, unit_price_cents=100) for order_id in order_ids]
            + [ReservationLine(tenant_id=tenant_id, reservation_id=reservation_id, batch_id=batch_id, product_id=product_id, quantity=1) for reservation_id in reservation_ids]
            + ([InventoryMovement(tenant_id=tenant_id, batch_id=batch_id, product_id=product_id, order_id=order_id, reservation_id=reservation_id, movement_type="reservation", quantity_delta=-1, actor_user_id=user_id, reason="integration_setup") for order_id, reservation_id in zip(order_ids, reservation_ids, strict=True)] if seed_ledger else [])
        )
    return {"tenant_id": tenant_id, "establishment_id": establishment_id, "user_id": user_id, "batch_id": batch_id, "product_id": product_id, "order_ids": order_ids, "reservation_ids": reservation_ids}


def _cleanup_reservation_case(records, case) -> None:
    with Session(records["admin_engine"]) as db, db.begin():
        for order_id in case["order_ids"]:
            db.execute(text("DELETE FROM public.orders WHERE id = :id"), {"id": order_id})
        db.execute(text("DELETE FROM public.inventory_movements WHERE batch_id = :id"), {"id": case["batch_id"]})
        db.execute(text("DELETE FROM public.batch_products WHERE batch_id = :id"), {"id": case["batch_id"]})
        db.execute(text("DELETE FROM public.batches WHERE id = :id"), {"id": case["batch_id"]})
        db.execute(text("DELETE FROM public.products WHERE id = :id"), {"id": case["product_id"]})


def test_tenant_admin_cannot_update_batch_products_directly(multitenant_records) -> None:
    records = multitenant_records
    membership_id = uuid4()
    case = None
    try:
        with Session(records["admin_engine"]) as db, db.begin():
            tenant_admin_role_id = db.scalar(
                select(Role.id).where(Role.code == "tenant_admin")
            )
            assert tenant_admin_role_id is not None
            db.add(
                Membership(
                    id=membership_id,
                    tenant_id=records["tenant_a"],
                    user_id=records["worker_id"],
                    establishment_id=None,
                    role="tenant_admin",
                    is_active=True,
                )
            )
            db.flush()
            db.add(
                MembershipRole(
                    id=uuid4(),
                    tenant_id=records["tenant_a"],
                    membership_id=membership_id,
                    user_id=records["worker_id"],
                    role_id=tenant_admin_role_id,
                )
            )

        case = _seed_reservation_case(records, count=1, stock=2)
        with Session(records["runtime_engine"]) as db, db.begin():
            _set_context(
                db,
                user_id=records["worker_id"],
                tenant_id=records["tenant_a"],
                establishment_id=records["establishment_a1"],
            )
            sql_update_granted = db.scalar(
                text(
                    "SELECT has_table_privilege(current_user, "
                    "'public.batch_products', 'UPDATE')"
                )
            )
            can_manage_batches = db.scalar(
                text(
                    "SELECT public.unifood_has_permission(" 
                    "'batches:manage', :tenant_id, :establishment_id)"
                ),
                {
                    "tenant_id": records["tenant_a"],
                    "establishment_id": records["establishment_a1"],
                },
            )
            changed = db.execute(
                text(
                    "UPDATE public.batch_products "
                    "SET available_quantity = 999 "
                    "WHERE tenant_id = :tenant_id AND batch_id = :batch_id "
                    "AND product_id = :product_id"
                ),
                {
                    "tenant_id": case["tenant_id"],
                    "batch_id": case["batch_id"],
                    "product_id": case["product_id"],
                },
            )

        with Session(records["admin_engine"]) as db:
            stock = db.scalar(
                select(BatchProduct.available_quantity).where(
                    BatchProduct.batch_id == case["batch_id"],
                    BatchProduct.product_id == case["product_id"],
                )
            )
        assert sql_update_granted is True
        assert can_manage_batches is True
        assert changed.rowcount == 0
        assert stock == 2
    finally:
        if case is not None:
            _cleanup_reservation_case(records, case)
        with Session(records["admin_engine"]) as db, db.begin():
            db.execute(
                text("DELETE FROM public.membership_roles WHERE membership_id = :id"),
                {"id": membership_id},
            )
            db.execute(
                text("DELETE FROM public.user_memberships WHERE id = :id"),
                {"id": membership_id},
            )


def test_concurrent_runtime_reservations_of_last_unit_never_oversell(multitenant_records) -> None:
    records = multitenant_records
    case = _seed_reservation_case(records, count=8, stock=1)
    barrier = Barrier(8)
    def reserve(order_id):
        with Session(records["runtime_engine"]) as db, db.begin():
            _set_context(db, user_id=case["user_id"], tenant_id=case["tenant_id"], establishment_id=case["establishment_id"])
            barrier.wait(timeout=15)
            return db.scalar(text("SELECT public.unifood_reserve_batch_product_for_order(:order_id, :batch_id, :product_id, 1)"), {"order_id": order_id, "batch_id": case["batch_id"], "product_id": case["product_id"]})
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(reserve, case["order_ids"]))
        assert sum(bool(value) for value in outcomes) == 1
        with Session(records["admin_engine"]) as db:
            stock = db.scalar(select(BatchProduct.available_quantity).where(BatchProduct.batch_id == case["batch_id"], BatchProduct.product_id == case["product_id"]))
            movements = db.scalar(select(func.count()).select_from(InventoryMovement).where(InventoryMovement.reservation_id.in_(case["reservation_ids"]), InventoryMovement.movement_type == "reservation"))
        assert stock == 0
        assert movements == 1
    finally:
        _cleanup_reservation_case(records, case)


def test_assisted_checkout_uses_runtime_reservation_and_shared_idempotency(multitenant_records) -> None:
    records = multitenant_records
    case = _seed_reservation_case(records, count=0, stock=4)
    line = RequestedLine(product_id=case["product_id"], batch_id=case["batch_id"], quantity=2)
    key = f"assisted-postgres-{uuid4().hex}"
    try:
        with Session(records["runtime_engine"]) as db:
            created = create_assisted_order(
                db,
                actor_user_id=case["user_id"],
                establishment_id=case["establishment_id"],
                lines=[line],
                idempotency_key=key,
            )
        case["order_ids"] = [UUID(created.id)]
        with Session(records["runtime_engine"]) as db:
            replay = create_assisted_order(
                db,
                actor_user_id=case["user_id"],
                establishment_id=case["establishment_id"],
                lines=[line],
                idempotency_key=key,
            )
        with Session(records["admin_engine"]) as db:
            order = db.get(Order, UUID(created.id))
            stock = db.scalar(
                select(BatchProduct.available_quantity).where(
                    BatchProduct.batch_id == case["batch_id"],
                    BatchProduct.product_id == case["product_id"],
                )
            )
            movements = db.execute(
                select(InventoryMovement.movement_type, InventoryMovement.quantity_delta).where(
                    InventoryMovement.order_id == UUID(created.id)
                )
            ).all()
        assert created.status == "pending_payment"
        assert created.replayed is False
        assert replay.id == created.id
        assert replay.replayed is True
        assert order is not None and order.channel == "assisted"
        assert stock == 2
        assert movements == [("reservation", -2)]
    finally:
        _cleanup_reservation_case(records, case)


def test_concurrent_expiration_worker_calls_release_each_reservation_once(multitenant_records) -> None:
    records = multitenant_records
    case = _seed_reservation_case(records, count=2, stock=0, due_at=datetime.now(UTC) - timedelta(seconds=1), seed_ledger=True)
    barrier = Barrier(2)
    factory = sessionmaker(bind=records["runtime_engine"], expire_on_commit=False)
    def expire_once(_index: int) -> int:
        barrier.wait(timeout=15)
        return run_expiration_cycle(factory, batch_size=10)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(expire_once, range(2)))
        assert sum(outcomes) == 2
        assert run_expiration_cycle(factory, batch_size=10) == 0
        with Session(records["admin_engine"]) as db:
            stock = db.scalar(select(BatchProduct.available_quantity).where(BatchProduct.batch_id == case["batch_id"], BatchProduct.product_id == case["product_id"]))
            statuses = db.execute(select(Order.status, Reservation.status).join(Reservation, Reservation.order_id == Order.id).where(Order.id.in_(case["order_ids"]))).all()
            releases = db.scalar(select(func.count()).select_from(InventoryMovement).where(InventoryMovement.reservation_id.in_(case["reservation_ids"]), InventoryMovement.movement_type == "release"))
        assert stock == 2
        assert sorted(statuses) == [("expired", "released"), ("expired", "released")]
        assert releases == 2
    finally:
        _cleanup_reservation_case(records, case)


def test_concurrent_checkouts_rollback_all_lines_when_the_last_product_loses_a_race(multitenant_records) -> None:
    records = multitenant_records
    tenant_id, establishment_id, user_id = records["tenant_a"], records["establishment_a1"], records["worker_id"]
    now = datetime.now(UTC)
    batch_id, product_a, product_b = uuid4(), uuid4(), uuid4()
    keys = [f"atomic-race-{uuid4().hex}" for _ in range(2)]
    with Session(records["admin_engine"]) as db, db.begin():
        db.add_all([Product(id=product_a, tenant_id=tenant_id, establishment_id=establishment_id, name="Atomic A", description="", price_cents=100, is_active=True, is_available=True), Product(id=product_b, tenant_id=tenant_id, establishment_id=establishment_id, name="Atomic B", description="", price_cents=100, is_active=True, is_available=True), Batch(id=batch_id, tenant_id=tenant_id, establishment_id=establishment_id, name="Atomic rollback", starts_at=now - timedelta(minutes=1), ends_at=now + timedelta(hours=1), is_active=True)])
        db.flush()
        db.add_all([BatchProduct(tenant_id=tenant_id, batch_id=batch_id, product_id=product_a, available_quantity=2), BatchProduct(tenant_id=tenant_id, batch_id=batch_id, product_id=product_b, available_quantity=1)])
    barrier = Barrier(2)
    checkout_state = local()
    engine = records["runtime_engine"]
    def meet_before_reserve(_connection, _cursor, statement, _parameters, _context, _many):
        if (
            "unifood_reserve_batch_product_for_order" in statement
            and not getattr(checkout_state, "synchronized", False)
        ):
            checkout_state.synchronized = True
            barrier.wait(timeout=15)
    event.listen(engine, "before_cursor_execute", meet_before_reserve)
    def checkout(key: str) -> str:
        with Session(engine) as db:
            try:
                create_student_order(db, user_id=user_id, establishment_id=establishment_id, lines=[RequestedLine(product_id=product_a, batch_id=batch_id, quantity=1), RequestedLine(product_id=product_b, batch_id=batch_id, quantity=1)], idempotency_key=key)
                return "created"
            except StockUnavailable:
                db.rollback()
                return "unavailable"
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(checkout, keys))
        assert sorted(outcomes) == ["created", "unavailable"]
        with Session(records["admin_engine"]) as db:
            stocks = dict(db.execute(select(BatchProduct.product_id, BatchProduct.available_quantity).where(BatchProduct.batch_id == batch_id)).all())
            orders = db.scalar(select(func.count()).select_from(Order).where(Order.idempotency_key.in_(keys)))
            movements = db.scalar(select(func.count()).select_from(InventoryMovement).where(InventoryMovement.batch_id == batch_id, InventoryMovement.movement_type == "reservation"))
            order_ids = db.scalars(select(Order.id).where(Order.idempotency_key.in_(keys))).all()
        assert stocks == {product_a: 1, product_b: 0}
        assert orders == 1
        assert movements == 2
    finally:
        event.remove(engine, "before_cursor_execute", meet_before_reserve)
        case = {"order_ids": order_ids if "order_ids" in locals() else [], "batch_id": batch_id, "product_id": product_a}
        _cleanup_reservation_case(records, case)
        with Session(records["admin_engine"]) as db, db.begin():
            db.execute(text("DELETE FROM public.inventory_movements WHERE batch_id = :id"), {"id": batch_id})
            db.execute(text("DELETE FROM public.batch_products WHERE batch_id = :id"), {"id": batch_id})
            db.execute(text("DELETE FROM public.products WHERE id = :id"), {"id": product_b})


def test_concurrent_quantity_sets_on_missing_row_keep_adjustment_ledger_exact(multitenant_records) -> None:
    records = multitenant_records
    tenant_id, establishment_id = records["tenant_a"], records["establishment_a1"]
    admin_id, membership_id = uuid4(), uuid4()
    batch_id, product_id = uuid4(), uuid4()
    now = datetime.now(UTC)
    with Session(records["admin_engine"]) as db, db.begin():
        role_id = db.scalar(select(Role.id).where(Role.code == "tenant_admin"))
        assert role_id is not None
        db.add(User(id=admin_id, email=f"quantity-admin-{uuid4().hex}@example.test", password_hash="x", display_name="Inventory Admin", is_active=True, is_saas_admin=False))
        db.flush()
        db.add_all([Product(id=product_id, tenant_id=tenant_id, establishment_id=establishment_id, name="Quantity race", description="", price_cents=100, is_active=True, is_available=True), Batch(id=batch_id, tenant_id=tenant_id, establishment_id=establishment_id, name="Missing stock row", starts_at=now - timedelta(minutes=1), ends_at=now + timedelta(hours=1), is_active=True), Membership(id=membership_id, tenant_id=tenant_id, user_id=admin_id, establishment_id=None, role="tenant_admin", is_active=True)])
        db.flush()
        db.add(MembershipRole(id=uuid4(), tenant_id=tenant_id, membership_id=membership_id, user_id=admin_id, role_id=role_id))
    barrier = Barrier(2)
    def set_quantity(quantity: int) -> bool:
        with Session(records["runtime_engine"]) as db, db.begin():
            _set_context(db, user_id=admin_id, tenant_id=tenant_id, establishment_id=establishment_id)
            barrier.wait(timeout=15)
            return bool(db.scalar(text("SELECT public.unifood_set_batch_product_quantity(:row_id, :batch_id, :product_id, :quantity)"), {"row_id": uuid4(), "batch_id": batch_id, "product_id": product_id, "quantity": quantity}))
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(set_quantity, (4, 7)))
        assert results == [True, True]
        with Session(records["admin_engine"]) as db:
            final_stock = db.scalar(select(BatchProduct.available_quantity).where(BatchProduct.batch_id == batch_id, BatchProduct.product_id == product_id))
            delta = db.scalar(select(func.sum(InventoryMovement.quantity_delta)).where(InventoryMovement.batch_id == batch_id, InventoryMovement.product_id == product_id, InventoryMovement.movement_type == "adjustment"))
        assert final_stock in (4, 7)
        assert delta == final_stock
    finally:
        with Session(records["admin_engine"]) as db, db.begin():
            db.execute(text("DELETE FROM public.inventory_movements WHERE batch_id = :id"), {"id": batch_id})
            db.execute(text("DELETE FROM public.batch_products WHERE batch_id = :id"), {"id": batch_id})
            db.execute(text("DELETE FROM public.batches WHERE id = :id"), {"id": batch_id})
            db.execute(text("DELETE FROM public.products WHERE id = :id"), {"id": product_id})
            db.execute(text("DELETE FROM public.membership_roles WHERE membership_id = :id"), {"id": membership_id})
            db.execute(text("DELETE FROM public.user_memberships WHERE id = :id"), {"id": membership_id})
            db.execute(text("DELETE FROM public.users WHERE id = :id"), {"id": admin_id})


def test_batch_max_orders_rejects_checkout_after_the_last_allowed_order(multitenant_records) -> None:
    records = multitenant_records
    case = _seed_reservation_case(records, count=0, stock=5, max_orders=1)
    first_order_id = None
    line = RequestedLine(product_id=case["product_id"], batch_id=case["batch_id"], quantity=1)
    try:
        with Session(records["runtime_engine"]) as db:
            first = create_student_order(
                db,
                user_id=case["user_id"],
                establishment_id=case["establishment_id"],
                lines=[line],
                idempotency_key=f"max-orders-first-{uuid4().hex}",
            )
        first_order_id = UUID(first.id)
        with Session(records["runtime_engine"]) as db, pytest.raises(StockUnavailable):
            create_student_order(
                db,
                user_id=case["user_id"],
                establishment_id=case["establishment_id"],
                lines=[line],
                idempotency_key=f"max-orders-second-{uuid4().hex}",
            )
        with Session(records["admin_engine"]) as db:
            stock = db.scalar(
                select(BatchProduct.available_quantity).where(
                    BatchProduct.batch_id == case["batch_id"],
                    BatchProduct.product_id == case["product_id"],
                )
            )
            order_count = db.scalar(
                select(func.count()).select_from(Order).where(Order.id == first_order_id)
            )
            movement_count = db.scalar(
                select(func.count())
                .select_from(InventoryMovement)
                .where(
                    InventoryMovement.batch_id == case["batch_id"],
                    InventoryMovement.movement_type == "reservation",
                )
            )
        assert stock == 4
        assert order_count == 1
        assert movement_count == 1
    finally:
        case["order_ids"] = [first_order_id] if first_order_id else []
        _cleanup_reservation_case(records, case)


def test_cancel_and_expiration_race_releases_inventory_once(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["admin_engine"]) as db, db.begin():
        student_role_id = db.scalar(select(Role.id).where(Role.code == "student"))
        assert student_role_id is not None
        db.add(
            MembershipRole(
                id=uuid4(),
                tenant_id=records["tenant_a"],
                membership_id=records["worker_membership_id"],
                user_id=records["worker_id"],
                role_id=student_role_id,
            )
        )
    case = _seed_reservation_case(
        records,
        count=1,
        stock=0,
        due_at=datetime.now(UTC) - timedelta(seconds=1),
        seed_ledger=True,
    )
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(
            db,
            user_id=case["user_id"],
            tenant_id=case["tenant_id"],
            establishment_id=case["establishment_id"],
        )
        can_cancel = db.scalar(
            text("SELECT public.unifood_has_permission('orders:cancel_own', :tenant, :establishment)"),
            {"tenant": case["tenant_id"], "establishment": case["establishment_id"]},
        )
    assert can_cancel is True
    barrier = Barrier(2)
    factory = sessionmaker(bind=records["runtime_engine"], expire_on_commit=False)

    def cancel_order() -> str:
        barrier.wait(timeout=15)
        with Session(records["runtime_engine"]) as db, db.begin():
            _set_context(
                db,
                user_id=case["user_id"],
                tenant_id=case["tenant_id"],
                establishment_id=case["establishment_id"],
            )
            accepted = db.scalar(
                text("SELECT public.unifood_cancel_order_reservation(:order_id)"),
                {"order_id": case["order_ids"][0]},
            )
            return "cancelled" if accepted else "conflict"

    def expire_orders() -> int:
        barrier.wait(timeout=15)
        return run_expiration_cycle(factory, batch_size=10)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            cancellation = pool.submit(cancel_order)
            expiration = pool.submit(expire_orders)
            cancel_status = cancellation.result()
            expired_count = expiration.result()

        assert (cancel_status == "cancelled" and expired_count == 0) or (
            cancel_status == "conflict" and expired_count == 1
        )
        with Session(records["runtime_engine"]) as db, db.begin():
            _set_context(
                db,
                user_id=case["user_id"],
                tenant_id=case["tenant_id"],
                establishment_id=case["establishment_id"],
            )
            retry_accepted = db.scalar(
                text("SELECT public.unifood_cancel_order_reservation(:order_id)"),
                {"order_id": case["order_ids"][0]},
            )
        assert retry_accepted is (cancel_status == "cancelled")
        with Session(records["admin_engine"]) as db:
            stock = db.scalar(
                select(BatchProduct.available_quantity).where(
                    BatchProduct.batch_id == case["batch_id"],
                    BatchProduct.product_id == case["product_id"],
                )
            )
            statuses = db.execute(
                select(Order.status, Reservation.status)
                .join(Reservation, Reservation.order_id == Order.id)
                .where(Order.id == case["order_ids"][0])
            ).one()
            releases = db.scalar(
                select(func.count())
                .select_from(InventoryMovement)
                .where(
                    InventoryMovement.reservation_id == case["reservation_ids"][0],
                    InventoryMovement.movement_type == "release",
                )
            )
            outbox_events = db.scalar(
                text(
                    "SELECT count(*) FROM outbox_events "
                    "WHERE payload ->> 'order_id' = :id "
                    "AND event_type IN ('order.reservation_cancelled', 'order.reservation_expired')"
                ),
                {"id": str(case["order_ids"][0])},
            )
        assert stock == 1
        assert statuses in (("cancelled", "released"), ("expired", "released"))
        assert releases == 1
        assert outbox_events == 1
        assert run_expiration_cycle(factory, batch_size=10) == 0
    finally:
        _cleanup_reservation_case(records, case)


def test_cancel_service_sees_expired_order_and_returns_conflict(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["admin_engine"]) as db, db.begin():
        student_role_id = db.scalar(select(Role.id).where(Role.code == "student"))
        assert student_role_id is not None
        db.add(
            MembershipRole(
                id=uuid4(),
                tenant_id=records["tenant_a"],
                membership_id=records["worker_membership_id"],
                user_id=records["worker_id"],
                role_id=student_role_id,
            )
        )
    case = _seed_reservation_case(
        records,
        count=1,
        stock=0,
        due_at=datetime.now(UTC) - timedelta(seconds=1),
        seed_ledger=True,
    )
    factory = sessionmaker(bind=records["runtime_engine"], expire_on_commit=False)
    try:
        assert run_expiration_cycle(factory, batch_size=10) == 1
        with Session(records["runtime_engine"]) as db, db.begin():
            _set_context(db, user_id=case["user_id"])
            visible_status = db.scalar(
                select(Order.status).where(Order.id == case["order_ids"][0])
            )
        assert visible_status == "expired"
        with Session(records["runtime_engine"]) as db:
            with pytest.raises(OrderConflict):
                cancel_student_order(
                    db, user_id=case["user_id"], order_id=case["order_ids"][0]
                )
    finally:
        _cleanup_reservation_case(records, case)


def test_cancel_service_releases_inventory_once_and_retries_idempotently(multitenant_records) -> None:
    records = multitenant_records
    with Session(records["admin_engine"]) as db, db.begin():
        student_role_id = db.scalar(select(Role.id).where(Role.code == "student"))
        assert student_role_id is not None
        db.add(
            MembershipRole(
                id=uuid4(),
                tenant_id=records["tenant_a"],
                membership_id=records["worker_membership_id"],
                user_id=records["worker_id"],
                role_id=student_role_id,
            )
        )
    case = _seed_reservation_case(
        records,
        count=1,
        stock=0,
        seed_ledger=True,
    )
    order_id = case["order_ids"][0]
    try:
        with Session(records["runtime_engine"]) as db:
            first = cancel_student_order(db, user_id=case["user_id"], order_id=order_id)
        with Session(records["runtime_engine"]) as db:
            retry = cancel_student_order(db, user_id=case["user_id"], order_id=order_id)
        assert first.status == "cancelled"
        assert first.replayed is False
        assert retry.status == "cancelled"
        assert retry.replayed is True
        with Session(records["admin_engine"]) as db:
            stock = db.scalar(
                select(BatchProduct.available_quantity).where(
                    BatchProduct.batch_id == case["batch_id"],
                    BatchProduct.product_id == case["product_id"],
                )
            )
            releases = db.scalar(
                select(func.count()).select_from(InventoryMovement).where(
                    InventoryMovement.reservation_id == case["reservation_ids"][0],
                    InventoryMovement.movement_type == "release",
                )
            )
            cancelled_order = db.get(Order, order_id)
        assert stock == 1
        assert releases == 1
        assert cancelled_order is not None and cancelled_order.status == "cancelled"
        assert cancelled_order.payment_status == "pending"
    finally:
        _cleanup_reservation_case(records, case)


def test_rls_policy_with_role_clause_is_accepted_by_postgresql(multitenant_records) -> None:
    from unifood.persistence.rls import _install_policy

    with multitenant_records["admin_engine"].connect() as connection, connection.begin():
        connection.exec_driver_sql("CREATE TEMP TABLE unifood_policy_order_probe (id integer)")
        _install_policy(connection, "unifood_policy_order_probe", "policy_role_order_probe", "SELECT", using="true", role="PUBLIC")
        policy_command = connection.scalar(text("SELECT cmd FROM pg_policies WHERE tablename = 'unifood_policy_order_probe'"))
    assert policy_command == "SELECT"



def test_runtime_payment_history_is_scoped_to_authorized_establishment(multitenant_records) -> None:
    from unifood.persistence.models import PaymentAttempt

    records = multitenant_records
    own_attempt_id, other_establishment_attempt_id, other_tenant_attempt_id = (uuid4(), uuid4(), uuid4())
    attempt_ids = (own_attempt_id, other_establishment_attempt_id, other_tenant_attempt_id)
    orders = (
        (own_attempt_id, records["tenant_a"], records["order_a1"]),
        (other_establishment_attempt_id, records["tenant_a"], records["order_a2"]),
        (other_tenant_attempt_id, records["tenant_b"], records["order_b1"]),
    )
    with Session(records["admin_engine"]) as db, db.begin():
        db.execute(
            text("UPDATE orders SET user_id = :owner WHERE id = :order_id"),
            {"owner": records["student_id"], "order_id": records["order_a1"]},
        )
        for attempt_id, tenant_id, order_id in orders:
            db.execute(
                text(
                    "INSERT INTO payment_attempts "
                    "(id, tenant_id, order_id, amount_cents, method, status) "
                    "VALUES (:id, :tenant_id, :order_id, 100, 'cash', 'confirmed')"
                ),
                {"id": attempt_id, "tenant_id": tenant_id, "order_id": order_id},
            )

    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(
            db,
            user_id=records["worker_id"],
            tenant_id=records["tenant_a"],
            establishment_id=records["establishment_a1"],
        )
        visible_attempts = db.scalars(
            select(PaymentAttempt.id).where(PaymentAttempt.id.in_(attempt_ids))
        ).all()

    assert visible_attempts == [own_attempt_id]


def test_runtime_cashier_can_request_refund_but_cannot_cross_tenant(multitenant_records) -> None:
    from unifood.persistence.models import RefundRequest

    records = multitenant_records
    own_attempt_id, other_tenant_attempt_id = uuid4(), uuid4()
    own_refund_id, foreign_refund_id = uuid4(), uuid4()
    with Session(records["admin_engine"]) as db, db.begin():
        db.execute(
            text("UPDATE orders SET user_id = :owner WHERE id = :order_id"),
            {"owner": records["student_id"], "order_id": records["order_a1"]},
        )
        for attempt_id, tenant_id, order_id in (
            (own_attempt_id, records["tenant_a"], records["order_a1"]),
            (other_tenant_attempt_id, records["tenant_b"], records["order_b1"]),
        ):
            db.execute(
                text(
                    "INSERT INTO payment_attempts "
                    "(id, tenant_id, order_id, amount_cents, method, status) "
                    "VALUES (:id, :tenant_id, :order_id, 100, 'cash', 'confirmed')"
                ),
                {"id": attempt_id, "tenant_id": tenant_id, "order_id": order_id},
            )

    with Session(records["runtime_engine"]) as db, db.begin():
        _set_context(
            db,
            user_id=records["worker_id"],
            tenant_id=records["tenant_a"],
            establishment_id=records["establishment_a1"],
        )
        db.add(
            RefundRequest(
                id=own_refund_id,
                tenant_id=records["tenant_a"],
                order_id=records["order_a1"],
                payment_attempt_id=own_attempt_id,
                requested_by=records["worker_id"],
                amount_cents=100,
                reason="Solicitud de prueba del ámbito autorizado.",
                status="requested",
            )
        )
        db.flush()
        visible_refund = db.scalar(
            select(RefundRequest.id).where(RefundRequest.id == own_refund_id)
        )
    assert visible_refund == own_refund_id

    with Session(records["runtime_engine"]) as db:
        with pytest.raises(DBAPIError):
            with db.begin():
                _set_context(
                    db,
                    user_id=records["worker_id"],
                    tenant_id=records["tenant_a"],
                    establishment_id=records["establishment_a1"],
                )
                db.add(
                    RefundRequest(
                        id=foreign_refund_id,
                        tenant_id=records["tenant_b"],
                        order_id=records["order_b1"],
                        payment_attempt_id=other_tenant_attempt_id,
                        requested_by=records["worker_id"],
                        amount_cents=100,
                        reason="No debe cruzar de tenant.",
                        status="requested",
                    )
                )
                db.flush()



def _postgres_cashier_principal(records):
    from unifood.logic_rules.access_rules import Role as AccessRole, permissions_for_role
    from unifood.persistence.models import Membership, SessionRecord, User
    from unifood.processor.authentication_service import AuthenticatedPrincipal

    with Session(records["admin_engine"]) as db:
        user = db.get(User, records["worker_id"])
    assert user is not None
    membership_id = records["worker_membership_id"]
    membership = Membership(
        id=membership_id,
        tenant_id=records["tenant_a"],
        user_id=records["worker_id"],
        establishment_id=records["establishment_a1"],
        role="cashier",
        is_active=True,
    )
    principal_session = SessionRecord(
        id=uuid4(),
        user_id=records["worker_id"],
        active_membership_id=membership_id,
        active_establishment_id=records["establishment_a1"],
        token_hash=digest_session_token("postgres-cashier-session"),
        csrf_token_hash=digest_session_token("postgres-cashier-csrf"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    role = AccessRole.CASHIER
    return AuthenticatedPrincipal(
        user=user,
        session=principal_session,
        memberships=(membership,),
        membership_roles={membership_id: frozenset({role.value})},
        permissions_by_membership={membership_id: permissions_for_role(role)},
        establishments_by_membership={membership_id: (records["establishment_a1"],)},
    )


def test_postgres_cashier_payment_amount_duplicate_and_late_reconciliation(multitenant_records) -> None:
    from unifood.persistence.models import AuditEvent, Order, PaymentAttempt, Reservation
    from unifood.processor.dashboard_service import DashboardConflict
    from unifood.processor.payment_service import confirm_manual_payment

    records = multitenant_records
    principal = _postgres_cashier_principal(records)
    order_id = records["order_a1"]
    now = datetime.now(UTC)
    with Session(records["admin_engine"]) as db, db.begin():
        order = db.get(Order, order_id)
        assert order is not None
        order.user_id = records["student_id"]
        db.add(
            Reservation(
                id=uuid4(),
                tenant_id=records["tenant_a"],
                order_id=order_id,
                status="active",
                expires_at=now + timedelta(minutes=5),
            )
        )

    with Session(records["runtime_engine"]) as db:
        with pytest.raises(DashboardConflict, match="importe"):
            confirm_manual_payment(
                db, principal, order_id, method="cash", amount_cents=99
            )
    with Session(records["runtime_engine"]) as db:
        confirmed = confirm_manual_payment(
            db, principal, order_id, method="cash", amount_cents=100
        )
    with Session(records["runtime_engine"]) as db:
        replay = confirm_manual_payment(
            db, principal, order_id, method="cash", amount_cents=100
        )

    late_order_id, late_reservation_id = uuid4(), uuid4()
    records["extra_order_ids"].append(late_order_id)
    expired_at = datetime.now(UTC) - timedelta(seconds=1)
    with Session(records["admin_engine"]) as db, db.begin():
        db.add(
            Order(
                id=late_order_id,
                tenant_id=records["tenant_a"],
                establishment_id=records["establishment_a1"],
                user_id=records["student_id"],
                channel="assisted",
                status="expired",
                payment_status="pending",
                public_code=uuid4().hex[:8].upper(),
                pickup_token_hash="f" * 64,
                idempotency_key=f"late-{uuid4().hex}",
                total_cents=100,
                reservation_expires_at=expired_at,
                created_at=expired_at,
                updated_at=expired_at,
            )
        )
        db.flush()
        db.add(
            Reservation(
                id=late_reservation_id,
                tenant_id=records["tenant_a"],
                order_id=late_order_id,
                status="released",
                expires_at=expired_at,
                released_at=expired_at,
            )
        )
    with Session(records["runtime_engine"]) as db:
        late_result = confirm_manual_payment(
            db, principal, late_order_id, method="cash", amount_cents=100
        )

    with Session(records["admin_engine"]) as db:
        paid_order = db.get(Order, order_id)
        paid_attempts = db.scalars(
            select(PaymentAttempt).where(PaymentAttempt.order_id == order_id)
        ).all()
        late_order = db.get(Order, late_order_id)
        late_attempt = db.scalar(
            select(PaymentAttempt).where(PaymentAttempt.order_id == late_order_id)
        )
        rejection_audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "payment.manual_rejected",
                AuditEvent.entity_id == str(order_id),
            )
        )

    assert confirmed["payment_status"] == "confirmed"
    assert replay["replayed"] is True
    assert paid_order is not None and paid_order.status == "enabled"
    assert len(paid_attempts) == 2
    assert sum(attempt.status == "confirmed" for attempt in paid_attempts) == 1
    assert paid_attempts[0].recorded_by == records["worker_id"]
    assert rejection_audit is not None
    assert late_result["payment_status"] == "reconciliation"
    assert late_order is not None and late_order.status == "expired"
    assert late_order.payment_status == "reconciliation"
    assert late_attempt is not None and late_attempt.status == "reconciliation"


def _postgres_kitchen_principal(records):
    from unifood.logic_rules.access_rules import Role as AccessRole, permissions_for_role
    from unifood.persistence.models import Membership, SessionRecord, User
    from unifood.processor.authentication_service import AuthenticatedPrincipal

    with Session(records["admin_engine"]) as db:
        user = db.get(User, records["worker_id"])
    assert user is not None
    membership_id = records["worker_membership_id"]
    membership = Membership(
        id=membership_id,
        tenant_id=records["tenant_a"],
        user_id=records["worker_id"],
        establishment_id=records["establishment_a1"],
        role="kitchen",
        is_active=True,
    )
    principal_session = SessionRecord(
        id=uuid4(),
        user_id=records["worker_id"],
        active_membership_id=membership_id,
        active_establishment_id=records["establishment_a1"],
        token_hash=digest_session_token("postgres-kitchen-session"),
        csrf_token_hash=digest_session_token("postgres-kitchen-csrf"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    role = AccessRole.KITCHEN
    return AuthenticatedPrincipal(
        user=user,
        session=principal_session,
        memberships=(membership,),
        membership_roles={membership_id: frozenset({role.value})},
        permissions_by_membership={membership_id: permissions_for_role(role)},
        establishments_by_membership={membership_id: (records["establishment_a1"],)},
    )


def test_postgres_kitchen_queue_is_paid_and_establishment_scoped(multitenant_records) -> None:
    from unifood.persistence.models import Order
    from unifood.processor.dashboard_service import get_dashboard_summary

    records = multitenant_records
    order_id = records["order_a1"]
    unpaid_order_id = uuid4()
    records["extra_order_ids"].append(unpaid_order_id)
    now = datetime.now(UTC)
    with Session(records["admin_engine"]) as db, db.begin():
        for candidate_id in (order_id, records["order_a2"]):
            candidate = db.get(Order, candidate_id)
            assert candidate is not None
            candidate.status = "enabled"
            candidate.payment_status = "confirmed"
        db.add(
            Order(
                id=unpaid_order_id,
                tenant_id=records["tenant_a"],
                establishment_id=records["establishment_a1"],
                user_id=records["student_id"],
                channel="digital",
                status="enabled",
                payment_status="pending",
                public_code=uuid4().hex[:8].upper(),
                pickup_token_hash="a" * 64,
                idempotency_key=f"unpaid-{uuid4().hex}",
                total_cents=100,
                reservation_expires_at=now + timedelta(minutes=5),
                created_at=now,
                updated_at=now,
            )
        )

    with Session(records["runtime_engine"]) as db:
        result = get_dashboard_summary(db, _postgres_kitchen_principal(records))

    assert [row["id"] for row in result["orders"]] == [str(order_id)]
    assert result["metrics"]["new_orders"] == 1
    assert "total_cents" not in result["orders"][0]


def test_postgres_concurrent_kitchen_transition_is_applied_once(multitenant_records) -> None:
    from unifood.persistence.models import AuditEvent, Order, Reservation
    from unifood.processor.dashboard_service import advance_kitchen_order

    records = multitenant_records
    order_id = records["order_a1"]
    principal = _postgres_kitchen_principal(records)
    now = datetime.now(UTC)
    with Session(records["admin_engine"]) as db, db.begin():
        order = db.get(Order, order_id)
        assert order is not None
        order.status = "enabled"
        order.payment_status = "confirmed"
        db.add(
            Reservation(
                id=uuid4(),
                tenant_id=records["tenant_a"],
                order_id=order_id,
                status="active",
                expires_at=now + timedelta(minutes=5),
            )
        )

    barrier = Barrier(2)

    def start_preparation() -> dict[str, object]:
        with Session(records["runtime_engine"]) as db:
            barrier.wait(timeout=15)
            return advance_kitchen_order(
                db, principal, order_id, next_status="in_preparation"
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: start_preparation(), range(2)))

    assert sum(result["replayed"] is False for result in results) == 1
    assert sum(result["replayed"] is True for result in results) == 1
    with Session(records["admin_engine"]) as db:
        order = db.get(Order, order_id)
        audit_count = db.scalar(
            select(func.count(AuditEvent.id)).where(
                AuditEvent.action == "order.preparation_advanced",
                AuditEvent.entity_id == str(order_id),
            )
        )
    assert order is not None and order.status == "in_preparation"
    assert audit_count == 1


def _postgres_delivery_principal(records):
    from unifood.logic_rules.access_rules import Role as AccessRole, permissions_for_role
    from unifood.persistence.models import Membership, SessionRecord, User
    from unifood.processor.authentication_service import AuthenticatedPrincipal

    with Session(records["admin_engine"]) as db:
        user = db.get(User, records["worker_id"])
    assert user is not None
    membership_id = records["worker_membership_id"]
    membership = Membership(
        id=membership_id,
        tenant_id=records["tenant_a"],
        user_id=records["worker_id"],
        establishment_id=records["establishment_a1"],
        role="delivery",
        is_active=True,
    )
    principal_session = SessionRecord(
        id=uuid4(),
        user_id=records["worker_id"],
        active_membership_id=membership_id,
        active_establishment_id=records["establishment_a1"],
        token_hash=digest_session_token("postgres-delivery-session"),
        csrf_token_hash=digest_session_token("postgres-delivery-csrf"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    role = AccessRole.DELIVERY
    return AuthenticatedPrincipal(
        user=user,
        session=principal_session,
        memberships=(membership,),
        membership_roles={membership_id: frozenset({role.value})},
        permissions_by_membership={membership_id: permissions_for_role(role)},
        establishments_by_membership={membership_id: (records["establishment_a1"],)},
    )


def test_postgres_concurrent_pickup_validation_consumes_one_credential_once(
    multitenant_records,
) -> None:
    import hashlib

    from unifood.persistence.models import AuditEvent, Order
    from unifood.processor.dashboard_service import DashboardConflict, validate_pickup

    records = multitenant_records
    principal = _postgres_delivery_principal(records)
    order_id = records["order_a1"]
    credential = f"private-pickup-{uuid4().hex}"
    now = datetime.now(UTC)
    with Session(records["admin_engine"]) as db, db.begin():
        order = db.get(Order, order_id)
        assert order is not None
        order.status = "ready"
        order.payment_status = "confirmed"
        order.ready_at = now
        order.pickup_credential_expires_at = now + timedelta(minutes=5)
        order.pickup_token_used_at = None
        order.pickup_token_hash = hashlib.sha256(credential.encode()).hexdigest()
        order.delivered_at = None

    barrier = Barrier(2)

    def attempt_delivery() -> str:
        with Session(records["runtime_engine"]) as db:
            barrier.wait(timeout=15)
            try:
                validate_pickup(db, principal, order_id, credential=credential)
            except DashboardConflict:
                return "conflict"
            return "delivered"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: attempt_delivery(), range(2)))

    assert sorted(outcomes) == ["conflict", "delivered"]
    with Session(records["admin_engine"]) as db:
        order = db.get(Order, order_id)
        audits = db.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "pickup.credential_validated",
                AuditEvent.entity_id == str(order_id),
            )
        ).all()
    assert order is not None
    assert order.status == "delivered"
    assert order.delivered_at is not None
    assert order.pickup_token_used_at is not None
    assert len(audits) == 1
    assert audits[0].actor_user_id == records["worker_id"]
    assert credential not in str(audits[0].details)


@pytest.mark.parametrize(
    "invalid_claim", ["transaction_id", "issued_at", "expires_at", "expiry_before_issued_at"]
)
def test_signed_context_rejects_malformed_binding_or_expiry_claims(
    multitenant_records, invalid_claim: str
) -> None:
    import hashlib
    import hmac
    import json
    import time

    from unifood.persistence.rls_context import derive_rls_context_key
    from unifood.settings import settings

    records = multitenant_records
    with Session(records["runtime_engine"]) as db, db.begin():
        transaction_id = db.scalar(text("SELECT txid_current()"))
        issued_at = int(time.time())
        claims = {
            "version": 1,
            "transaction_id": transaction_id,
            "issued_at": issued_at,
            "expires_at": issued_at + 60,
        }
        if invalid_claim == "expiry_before_issued_at":
            claims["issued_at"] = issued_at + 20
            claims["expires_at"] = issued_at + 10
        else:
            del claims[invalid_claim]
        payload = json.dumps(claims, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        key = derive_rls_context_key(settings.secret_key.get_secret_value())
        signature = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        db.execute(
            text(
                "SELECT set_config('app.context_payload', :payload, true), "
                "set_config('app.context_signature', :signature, true)"
            ),
            {"payload": payload, "signature": signature},
        )
        verified_claims = db.scalar(text("SELECT public.unifood_context_claims()"))

    assert verified_claims is None


def test_runtime_cannot_write_order_by_spoofing_authorized_staff_gucs(
    multitenant_records,
) -> None:
    records = multitenant_records
    with Session(records["runtime_engine"]) as db, db.begin():
        _set_untrusted_context(
            db,
            user_id=records["worker_id"],
            tenant_id=records["tenant_a"],
            establishment_id=records["establishment_a1"],
        )
        result = db.execute(
            text("UPDATE public.orders SET status = 'cancelled' WHERE id = :order_id"),
            {"order_id": records["order_a1"]},
        )
    with Session(records["admin_engine"]) as db:
        status = db.scalar(
            select(Order.status).where(Order.id == records["order_a1"])
        )
    assert result.rowcount == 0
    assert status == "pending_payment"


def test_context_fails_closed_when_application_secret_rotates_without_database_rekey(
    multitenant_records, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic import SecretStr

    from unifood.settings import settings

    records = multitenant_records
    monkeypatch.setattr(
        settings,
        "secret_key",
        SecretStr("rotation-probe-secret-key-long-enough-for-hmac-testing"),
    )
    with Session(records["runtime_engine"]) as db, db.begin():
        set_rls_context(
            db,
            user_id=records["worker_id"],
            tenant_id=records["tenant_a"],
            establishment_id=records["establishment_a1"],
        )
        claims = db.scalar(text("SELECT public.unifood_context_claims()"))
    assert claims is None


def test_security_definer_helpers_pin_owner_search_path_and_acl(multitenant_records) -> None:
    with multitenant_records["admin_engine"].connect() as conn:
        functions = conn.execute(
            text(
                "SELECT p.proname, pg_get_userbyid(p.proowner) AS owner, p.proconfig, "
                "has_function_privilege('unifood_app', p.oid, 'EXECUTE') AS app_execute, "
                "NOT EXISTS (SELECT 1 FROM aclexplode(" 
                "COALESCE(p.proacl, acldefault('f', p.proowner))) a "
                "WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE') AS public_execute_revoked "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname LIKE 'unifood_%' "
                "AND p.prosecdef ORDER BY p.proname"
            )
        ).mappings().all()

    assert functions
    for function in functions:
        assert (
            "search_path=pg_catalog, public" in (function["proconfig"] or [])
        ), function["proname"]
        assert function["owner"] == "unifood_migrator", function["proname"]
        assert function["app_execute"] is True, function["proname"]
        assert function["public_execute_revoked"] is True, function["proname"]
