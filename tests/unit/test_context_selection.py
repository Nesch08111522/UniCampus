from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role, permissions_for_role
from unifood.persistence.models import (
    Base,
    CampusSite,
    Establishment,
    Membership,
    SessionRecord,
    Tenant,
    User,
)
from unifood.processor.authentication_service import (
    AuthenticatedPrincipal,
    ContextSelectionError,
    select_active_context,
)


@pytest.fixture
def context_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    user = User(
        id=uuid4(), email="multi@example.test", display_name="Usuario multicontexto",
        password_hash="hash", is_active=True,
    )
    tenant_a = Tenant(id=uuid4(), name="Concesionario Norte", status="active")
    tenant_b = Tenant(id=uuid4(), name="Concesionario Sur", status="active")
    campus = CampusSite(id=uuid4(), code="CAMPUS-M", name="Campus", is_active=True)
    site_a = Establishment(
        id=uuid4(), tenant_id=tenant_a.id, site_id=campus.id, slug="caja-norte",
        name="Caja Norte", is_active=True,
    )
    site_b = Establishment(
        id=uuid4(), tenant_id=tenant_b.id, site_id=campus.id, slug="cocina-sur",
        name="Cocina Sur", is_active=True,
    )
    membership_a = Membership(
        id=uuid4(), tenant_id=tenant_a.id, user_id=user.id,
        establishment_id=site_a.id, role=Role.CASHIER.value, is_active=True,
    )
    membership_b = Membership(
        id=uuid4(), tenant_id=tenant_b.id, user_id=user.id,
        establishment_id=site_b.id, role=Role.KITCHEN.value, is_active=True,
    )
    csrf = "test-csrf-token-123456"
    now = datetime.now(UTC)
    session_record = SessionRecord(
        id=uuid4(), user_id=user.id, active_membership_id=membership_a.id,
        active_establishment_id=site_a.id, token_hash="session-token-hash",
        csrf_token_hash=hashlib.sha256(csrf.encode("utf-8")).hexdigest(),
        expires_at=now + timedelta(hours=1), revoked_at=None,
    )
    session.add_all([user, tenant_a, tenant_b, campus, site_a, site_b, membership_a, membership_b, session_record])
    session.commit()
    principal = AuthenticatedPrincipal(
        user=user,
        session=session_record,
        memberships=(membership_a, membership_b),
        membership_roles={
            membership_a.id: frozenset({Role.CASHIER.value}),
            membership_b.id: frozenset({Role.KITCHEN.value}),
        },
        permissions_by_membership={
            membership_a.id: permissions_for_role(Role.CASHIER),
            membership_b.id: permissions_for_role(Role.KITCHEN),
        },
        establishments_by_membership={
            membership_a.id: (site_a.id,),
            membership_b.id: (site_b.id,),
        },
    )
    try:
        yield {"session": session, "principal": principal, "csrf": csrf, "membership_b": membership_b, "site_b": site_b}
    finally:
        session.close()
        engine.dispose()


def test_member_can_switch_to_another_active_membership_and_session_persists(context_db):
    state = context_db
    selected = select_active_context(
        state["session"],
        principal=state["principal"],
        membership_id=state["membership_b"].id,
        establishment_id=state["site_b"].id,
        csrf_token=state["csrf"],
    )

    assert selected.role == Role.KITCHEN.value
    assert selected.redirect_path == "/kitchen/dashboard"
    stored = state["session"].get(SessionRecord, state["principal"].session.id)
    assert stored.active_membership_id == state["membership_b"].id
    assert stored.active_establishment_id == state["site_b"].id


def test_member_cannot_select_a_membership_not_owned_by_the_user(context_db):
    state = context_db

    with pytest.raises(ContextSelectionError):
        select_active_context(
            state["session"],
            principal=state["principal"],
            membership_id=uuid4(),
            establishment_id=None,
            csrf_token=state["csrf"],
        )

    stored = state["session"].get(SessionRecord, state["principal"].session.id)
    assert stored.active_membership_id != state["membership_b"].id
