from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from unifood.controller.dependencies import get_current_principal
from unifood.logic_rules.access_rules import Role, dashboard_path, permissions_for_role
from unifood.main import app
from unifood.persistence.models import Membership, SessionRecord, User
from unifood.processor.authentication_service import AuthenticatedPrincipal


DASHBOARD_ROUTES = [
    (Role.STUDENT, "/student/dashboard"),
    (Role.CASHIER, "/cashier/dashboard"),
    (Role.KITCHEN, "/kitchen/dashboard"),
    (Role.DELIVERY, "/delivery/dashboard"),
    (Role.TENANT_ADMIN, "/business/dashboard"),
    (Role.ESTABLISHMENT_ADMIN, "/business/dashboard"),
    (Role.SAAS_ADMIN, "/platform/dashboard"),
]


def principal_for(role: Role, *, memberships_count: int = 1, select_context: bool = True):
    user_id = uuid4()
    user = User(
        id=user_id,
        email="perfil@example.test",
        display_name="Usuario de prueba",
        password_hash="no-se-usa",
        is_active=True,
    )
    memberships = []
    membership_roles = {}
    permissions = {}
    scopes = {}
    for _ in range(0 if role is Role.STUDENT or role is Role.SAAS_ADMIN else memberships_count):
        establishment_id = None if role is Role.TENANT_ADMIN else uuid4()
        membership = Membership(
            id=uuid4(), tenant_id=uuid4(), user_id=user_id,
            establishment_id=establishment_id, role=role.value, is_active=True,
        )
        memberships.append(membership)
        membership_roles[membership.id] = frozenset({role.value})
        permissions[membership.id] = permissions_for_role(role)
        scopes[membership.id] = (establishment_id,) if establishment_id else ()
    selected_id = memberships[0].id if memberships and select_context else None
    selected_establishment = (
        scopes[selected_id][0] if selected_id is not None and scopes[selected_id] else None
    )
    session = SessionRecord(
        user_id=user_id,
        active_membership_id=selected_id,
        active_establishment_id=selected_establishment,
    )
    return AuthenticatedPrincipal(
        user=user,
        session=session,
        memberships=tuple(memberships),
        membership_roles=membership_roles,
        permissions_by_membership=permissions,
        establishments_by_membership=scopes,
        saas_admin_granted=role is Role.SAAS_ADMIN,
        saas_admin_permissions=permissions_for_role(role) if role is Role.SAAS_ADMIN else frozenset(),
    )


@pytest.mark.parametrize(("role", "path"), DASHBOARD_ROUTES)
def test_each_profile_is_derived_to_its_server_defined_dashboard(role: Role, path: str):
    principal = principal_for(role)
    assert dashboard_path(principal.role) == path

    app.dependency_overrides[get_current_principal] = lambda principal=principal: principal
    try:
        response = TestClient(app).get(path)
    finally:
        app.dependency_overrides.pop(get_current_principal, None)

    assert response.status_code == 200
    assert "UniFood Campus" in response.text
    assert "dashboard.js" in response.text


def test_student_cannot_open_business_dashboard_by_changing_url():
    student = principal_for(Role.STUDENT)
    app.dependency_overrides[get_current_principal] = lambda: student
    try:
        response = TestClient(app).get("/business/dashboard")
    finally:
        app.dependency_overrides.pop(get_current_principal, None)

    assert response.status_code == 403
    assert "403" in response.text


def test_expired_or_missing_session_gets_a_human_401_page_without_redirect_loop():
    response = TestClient(app).get("/cashier/dashboard", follow_redirects=False)

    assert response.status_code == 401
    assert 'href="/empleados"' in response.text
    assert response.headers.get("location") is None


def test_missing_student_session_returns_to_student_pwa_entry():
    response = TestClient(app).get("/student/dashboard", follow_redirects=False)

    assert response.status_code == 401
    assert 'href="/estudiantes/"' in response.text
    assert response.headers.get("location") is None


def test_login_page_is_separate_and_keeps_password_out_of_browser_storage():
    response = TestClient(app).get("/login")

    assert response.status_code == 200
    assert 'autocomplete="current-password"' in response.text
    assert "localStorage" not in response.text
    assert "/static/login.js" in response.text


def test_student_cannot_call_cashier_payment_endpoint_directly():
    student = principal_for(Role.STUDENT)
    app.dependency_overrides[get_current_principal] = lambda: student
    try:
        response = TestClient(app).post(
            f"/api/v1/dashboard/orders/{uuid4()}/payment",
            json={"method": "cash"},
        )
    finally:
        app.dependency_overrides.pop(get_current_principal, None)

    assert response.status_code == 403
    assert response.json()["detail"]


def test_cashier_mutation_requires_csrf_header():
    cashier = principal_for(Role.CASHIER)
    app.dependency_overrides[get_current_principal] = lambda: cashier
    try:
        response = TestClient(app).post(
            f"/api/v1/dashboard/orders/{uuid4()}/payment",
            json={"method": "cash", "amount_cents": 500},
        )
    finally:
        app.dependency_overrides.pop(get_current_principal, None)

    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]


def test_selected_user_can_open_selector_again_and_only_sees_own_memberships():
    principal = principal_for(Role.CASHIER, memberships_count=2, select_context=True)
    app.dependency_overrides[get_current_principal] = lambda: principal
    try:
        response = TestClient(app).get("/context/select")
    finally:
        app.dependency_overrides.pop(get_current_principal, None)

    assert response.status_code == 200
    for membership in principal.active_memberships:
        assert f'value="{membership.id}"' in response.text
    assert "context-form" in response.text
    assert "context-switch" in response.text


def test_single_membership_with_multiple_establishments_redirects_to_selector():
    principal = principal_for(Role.CASHIER, select_context=False)
    membership = principal.active_memberships[0]
    second_establishment = uuid4()
    principal.establishments_by_membership[membership.id] = (
        principal.establishments_by_membership[membership.id][0],
        second_establishment,
    )

    assert principal.context_required is True
    assert principal.redirect_path == "/context/select"
