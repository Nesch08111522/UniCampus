from datetime import UTC, datetime, timedelta
from uuid import uuid4

from unifood.persistence.models import Membership, SessionRecord, User
from unifood.processor.authentication_service import AuthenticatedPrincipal


def test_principal_uses_selected_normalized_role_and_permissions() -> None:
    user_id = uuid4()
    tenant_id = uuid4()
    membership_id = uuid4()
    user = User(
        id=user_id,
        email="worker@example.test",
        password_hash="not-used",
        display_name="Worker",
        is_active=True,
        is_saas_admin=False,
    )
    membership = Membership(
        id=membership_id,
        tenant_id=tenant_id,
        user_id=user_id,
        establishment_id=uuid4(),
        role="cashier",
        is_active=True,
    )
    session_record = SessionRecord(
        id=uuid4(),
        user_id=user_id,
        active_membership_id=membership_id,
        token_hash="a" * 64,
        csrf_token_hash="b" * 64,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

    principal = AuthenticatedPrincipal(
        user=user,
        session=session_record,
        memberships=(membership,),
        membership_roles={membership_id: frozenset({"kitchen"})},
        permissions_by_membership={
            membership_id: frozenset({"kds:read", "orders:advance_preparation"})
        },
    )

    assert principal.role == "kitchen"
    assert principal.has_permission("kds:read") is True
    assert principal.has_permission("payments:confirm") is False


def test_student_principal_has_no_administrative_permissions() -> None:
    user_id = uuid4()
    principal = AuthenticatedPrincipal(
        user=User(
            id=user_id,
            email="student@example.test",
            password_hash="not-used",
            display_name="Student",
            is_active=True,
            is_saas_admin=False,
        ),
        session=SessionRecord(
            id=uuid4(),
            user_id=user_id,
            active_membership_id=None,
            active_establishment_id=None,
            token_hash="c" * 64,
            csrf_token_hash="d" * 64,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        ),
        memberships=(),
    )

    assert principal.role == "student"
    assert principal.has_permission("orders:read_own") is True
    assert principal.has_permission("tenants:manage") is False
    assert principal.has_permission("staff:manage") is False


def test_saas_permissions_fail_closed_when_not_persisted() -> None:
    from unifood.processor.authentication_service import _saas_admin_permission_codes

    class EmptyResult:
        def all(self) -> list[object]:
            return []

    class EmptySession:
        def scalars(self, statement) -> EmptyResult:
            return EmptyResult()

    assert _saas_admin_permission_codes(EmptySession()) == frozenset()


def test_persisted_role_with_no_permissions_does_not_fall_back_to_legacy_role() -> None:
    from unifood.processor.authentication_service import _membership_authorizations

    user_id = uuid4()
    membership_id = uuid4()
    membership = Membership(
        id=membership_id,
        tenant_id=uuid4(),
        user_id=user_id,
        establishment_id=uuid4(),
        role="cashier",
        is_active=True,
    )

    class Rows:
        def all(self) -> list[tuple[object, str, object | None]]:
            return [(membership_id, "kitchen", None)]

    class PersistedRoleSession:
        def execute(self, statement) -> Rows:
            return Rows()

    roles, permissions = _membership_authorizations(
        PersistedRoleSession(), (membership,)
    )
    assert roles[membership_id] == frozenset({"kitchen"})
    assert permissions[membership_id] == frozenset()
