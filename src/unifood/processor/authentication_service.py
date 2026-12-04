from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role, dashboard_path, permissions_for_role
from unifood.persistence.database import digest_session_token, set_rls_context
from unifood.persistence.models import (
    AuthAuditEvent,
    Establishment,
    EstablishmentMembership,
    LoginThrottle,
    Membership,
    MembershipRole,
    Permission,
    Role as RoleRecord,
    RolePermission,
    SaasAdminGrant,
    SessionRecord,
    User,
)
from unifood.processor.authentication import (
    generate_session_token,
    hash_password,
    normalize_email,
    verify_password,
)
from unifood.settings import settings


class AuthenticationError(Exception):
    pass


class LoginRateLimitError(Exception):
    pass


class PortalAccessError(Exception):
    pass


class DuplicateAccountError(Exception):
    pass


class ContextSelectionError(Exception):
    pass


LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = timedelta(minutes=15)
STUDENT_REMEMBER_SESSION_DAYS = 30
_DUMMY_PASSWORD_HASH = hash_password("UnifoodDummyAccountPassword#2026")


def _login_subject_hash(email: str) -> str:
    secret = settings.secret_key.get_secret_value().encode("utf-8")
    return hmac.new(secret, email.encode("utf-8"), hashlib.sha256).hexdigest()


def _record_auth_event(
    session: Session,
    *,
    action: str,
    subject_hash: str | None,
    actor_user_id: UUID | None = None,
    details: dict[str, object] | None = None,
) -> None:
    session.add(
        AuthAuditEvent(
            actor_user_id=actor_user_id,
            action=action,
            subject_hash=subject_hash,
            details=details or {},
        )
    )


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _membership_authorizations(
    session: Session, memberships: tuple[Membership, ...]
) -> tuple[dict[UUID, frozenset[str]], dict[UUID, frozenset[str]]]:
    role_codes: dict[UUID, set[str]] = {}
    permission_codes: dict[UUID, set[str]] = {}
    assigned_membership_ids: set[UUID] = set()
    membership_ids = [membership.id for membership in memberships]
    if membership_ids:
        rows = session.execute(
            select(MembershipRole.membership_id, RoleRecord.code, Permission.code)
            .join(RoleRecord, RoleRecord.id == MembershipRole.role_id)
            .outerjoin(RolePermission, RolePermission.role_id == RoleRecord.id)
            .outerjoin(Permission, Permission.id == RolePermission.permission_id)
            .where(
                MembershipRole.membership_id.in_(membership_ids),
                MembershipRole.user_id == memberships[0].user_id,
            )
        ).all()
        for membership_id, role_code, permission_code in rows:
            assigned_membership_ids.add(membership_id)
            role_codes.setdefault(membership_id, set()).add(role_code)
            if permission_code is not None:
                permission_codes.setdefault(membership_id, set()).add(permission_code)

    for membership in memberships:
        if membership.id in assigned_membership_ids:
            permission_codes.setdefault(membership.id, set())
            continue
        try:
            role = Role(membership.role)
        except ValueError:
            continue
        role_codes[membership.id] = {role.value}
        permission_codes[membership.id] = set(permissions_for_role(role))

    return (
        {key: frozenset(value) for key, value in role_codes.items()},
        {key: frozenset(value) for key, value in permission_codes.items()},
    )


def _membership_establishment_scopes(
    session: Session, memberships: tuple[Membership, ...]
) -> dict[UUID, tuple[UUID, ...]]:
    scope_ids: dict[UUID, set[UUID]] = {}
    known_membership_ids: set[UUID] = set()
    membership_ids = [membership.id for membership in memberships]
    if membership_ids:
        rows = session.execute(
            select(
                EstablishmentMembership.membership_id,
                EstablishmentMembership.establishment_id,
                EstablishmentMembership.is_active,
            ).where(
                EstablishmentMembership.membership_id.in_(membership_ids),
                EstablishmentMembership.user_id == memberships[0].user_id,
            )
        ).all()
        for membership_id, establishment_id, is_active in rows:
            known_membership_ids.add(membership_id)
            if is_active:
                scope_ids.setdefault(membership_id, set()).add(establishment_id)

    for membership in memberships:
        if membership.id not in known_membership_ids and membership.establishment_id is not None:
            scope_ids.setdefault(membership.id, set()).add(membership.establishment_id)
    return {key: tuple(sorted(value, key=str)) for key, value in scope_ids.items()}


def _has_saas_admin_grant(session: Session, user_id: UUID) -> bool:
    return (
        session.scalar(
            select(SaasAdminGrant.user_id).where(
                SaasAdminGrant.user_id == user_id,
                SaasAdminGrant.revoked_at.is_(None),
            )
        )
        is not None
    )


def _saas_admin_permission_codes(session: Session) -> frozenset[str]:
    return frozenset(
        session.scalars(
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(RoleRecord, RoleRecord.id == RolePermission.role_id)
            .where(RoleRecord.code == Role.SAAS_ADMIN.value)
        ).all()
    )


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    user: User
    session: SessionRecord
    memberships: tuple[Membership, ...]
    membership_roles: dict[UUID, frozenset[str]] = field(default_factory=dict)
    permissions_by_membership: dict[UUID, frozenset[str]] = field(default_factory=dict)
    establishments_by_membership: dict[UUID, tuple[UUID, ...]] = field(default_factory=dict)
    saas_admin_granted: bool = False
    saas_admin_permissions: frozenset[str] = frozenset()

    @property
    def active_memberships(self) -> tuple[Membership, ...]:
        return tuple(membership for membership in self.memberships if membership.is_active)

    @property
    def context_required(self) -> bool:
        if self.saas_admin_granted or not self.active_memberships:
            return False
        selected_id = self.session.active_membership_id
        if selected_id is None:
            return True
        selected = next(
            (membership for membership in self.active_memberships if membership.id == selected_id),
            None,
        )
        if selected is None:
            return True
        assigned_roles = self.membership_roles.get(selected_id, frozenset({selected.role}))
        if Role.TENANT_ADMIN.value in assigned_roles:
            return False
        scopes = self.establishments_by_membership.get(selected_id, ())
        return len(scopes) > 1 and self.session.active_establishment_id not in scopes

    @property
    def roles(self) -> list[str]:
        if self.saas_admin_granted:
            return [Role.SAAS_ADMIN.value]
        if not self.active_memberships:
            return [Role.STUDENT.value]
        roles: set[str] = set()
        for membership in self.active_memberships:
            assigned = self.membership_roles.get(membership.id, frozenset({membership.role}))
            roles.update(role for role in assigned if role in {item.value for item in Role})
        return sorted(roles)

    @property
    def role(self) -> str | None:
        if self.saas_admin_granted:
            return Role.SAAS_ADMIN.value
        active = self.active_memberships
        if not active:
            return Role.STUDENT.value
        if self.context_required:
            return None
        selected = next(
            (
                membership
                for membership in active
                if membership.id == self.session.active_membership_id
            ),
            None,
        )
        if selected is None and len(active) == 1:
            selected = active[0]
        if selected is None:
            return None
        assigned = self.membership_roles.get(selected.id, frozenset({selected.role}))
        recognized = sorted(role for role in assigned if role in {item.value for item in Role})
        return recognized[0] if len(recognized) == 1 else None

    def has_permission(self, permission: str) -> bool:
        if self.saas_admin_granted:
            return permission in self.saas_admin_permissions
        selected_id = self.session.active_membership_id
        if selected_id is None:
            return not self.active_memberships and permission in permissions_for_role(Role.STUDENT)
        if selected_id in self.permissions_by_membership:
            return permission in self.permissions_by_membership[selected_id]
        selected = next(
            (membership for membership in self.active_memberships if membership.id == selected_id),
            None,
        )
        return selected is not None and permission in permissions_for_role(selected.role)

    @property
    def redirect_path(self) -> str:
        if self.context_required:
            return "/context/select"
        if self.role is None:
            return "/forbidden"
        return dashboard_path(self.role)


def register_student(
    session: Session, *, email: str, display_name: str, password: str
) -> User:
    normalized_email = normalize_email(email)
    new_user_id = uuid4()
    user = User(
        id=new_user_id,
        email=normalized_email,
        display_name=display_name.strip(),
        password_hash=hash_password(password),
        is_active=True,
        is_saas_admin=False,
    )
    try:
        with session.begin():
            set_rls_context(session, user_id=new_user_id)
            if session.scalar(select(User.id).where(User.email == normalized_email)) is not None:
                raise DuplicateAccountError
            session.add(user)
            session.flush()
            _record_auth_event(
                session,
                action="identity.registered",
                subject_hash=_login_subject_hash(normalized_email),
                actor_user_id=user.id,
            )
    except IntegrityError as exc:
        raise DuplicateAccountError from exc
    return user


def login(
    session: Session,
    *,
    email: str,
    password: str,
    portal: str | None = None,
    remember_me: bool = False,
) -> tuple[AuthenticatedPrincipal, str, str]:
    normalized_email = normalize_email(email)
    subject_hash = _login_subject_hash(normalized_email)
    now = datetime.now(UTC)
    principal: AuthenticatedPrincipal | None = None
    raw_session_token: str | None = None
    raw_csrf_token: str | None = None
    failed = False
    rate_limited = False
    with session.begin():
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:subject_hash))"),
                {"subject_hash": subject_hash},
            )
        set_rls_context(
            session,
            lookup_email=normalized_email,
            login_attempt_key=subject_hash,
        )
        throttle = session.get(LoginThrottle, subject_hash)
        if throttle is not None and throttle.blocked_until is not None:
            rate_limited = _as_utc(throttle.blocked_until) > now
        if rate_limited:
            _record_auth_event(
                session,
                action="identity.login_rate_limited",
                subject_hash=subject_hash,
            )
        else:
            if throttle is not None and (
                now - _as_utc(throttle.window_started_at) >= LOGIN_FAILURE_WINDOW
                or (
                    throttle.blocked_until is not None
                    and _as_utc(throttle.blocked_until) <= now
                )
            ):
                throttle.failure_count = 0
                throttle.window_started_at = now
                throttle.blocked_until = None

            user = session.scalar(select(User).where(User.email == normalized_email))
            encoded_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
            valid_password = verify_password(password, encoded_hash)
            if user is None or not user.is_active or not valid_password:
                if throttle is None:
                    throttle = LoginThrottle(
                        subject_hash=subject_hash,
                        failure_count=0,
                        window_started_at=now,
                    )
                    session.add(throttle)
                throttle.failure_count += 1
                if throttle.failure_count >= LOGIN_FAILURE_LIMIT:
                    throttle.blocked_until = now + LOGIN_FAILURE_WINDOW
                _record_auth_event(
                    session,
                    action="identity.login_failed",
                    subject_hash=subject_hash,
                    actor_user_id=user.id if user is not None else None,
                )
                failed = True
            else:
                if throttle is not None:
                    session.delete(throttle)
                set_rls_context(
                    session,
                    user_id=user.id,
                    login_attempt_key=subject_hash,
                )
                memberships = tuple(
                    session.scalars(
                        select(Membership).where(
                            Membership.user_id == user.id,
                            Membership.is_active.is_(True),
                        )
                    ).all()
                )
                membership_roles, permissions_by_membership = _membership_authorizations(
                    session, memberships
                )
                establishments_by_membership = _membership_establishment_scopes(
                    session, memberships
                )
                saas_admin_granted = _has_saas_admin_grant(session, user.id)
                is_student_account = not memberships and not saas_admin_granted
                if (
                    (portal == "student" and not is_student_account)
                    or (portal == "staff" and is_student_account)
                ):
                    raise PortalAccessError

                raw_session_token = generate_session_token()
                raw_csrf_token = generate_session_token()
                remembered_student = remember_me and portal == "student" and is_student_account
                active_membership_id: UUID | None = None
                active_establishment_id: UUID | None = None
                if len(memberships) == 1:
                    candidate = memberships[0]
                    assigned_roles = membership_roles.get(
                        candidate.id, frozenset({candidate.role})
                    )
                    establishment_ids = establishments_by_membership.get(candidate.id, ())
                    if len(establishment_ids) <= 1 or Role.TENANT_ADMIN.value in assigned_roles:
                        active_membership_id = candidate.id
                        if len(establishment_ids) == 1 and Role.TENANT_ADMIN.value not in assigned_roles:
                            active_establishment_id = establishment_ids[0]
                session_record = SessionRecord(
                    user_id=user.id,
                    active_membership_id=active_membership_id,
                    active_establishment_id=active_establishment_id,
                    token_hash=digest_session_token(raw_session_token),
                    csrf_token_hash=digest_session_token(raw_csrf_token),
                    created_at=now,
                    expires_at=(
                        now + timedelta(days=STUDENT_REMEMBER_SESSION_DAYS)
                        if remembered_student
                        else now + timedelta(hours=settings.session_hours)
                    ),
                )
                session.add(session_record)
                session.flush()
                _record_auth_event(
                    session,
                    action="identity.login_succeeded",
                    subject_hash=subject_hash,
                    actor_user_id=user.id,
                )
                if saas_admin_granted:
                    _record_auth_event(
                        session,
                        action="authorization.saas_admin_authenticated",
                        subject_hash=subject_hash,
                        actor_user_id=user.id,
                        details={"grant_active": True},
                    )
                principal = AuthenticatedPrincipal(
                    user=user,
                    session=session_record,
                    memberships=memberships,
                    membership_roles=membership_roles,
                    permissions_by_membership=permissions_by_membership,
                    establishments_by_membership=establishments_by_membership,
                    saas_admin_granted=saas_admin_granted,
                    saas_admin_permissions=_saas_admin_permission_codes(session)
                    if saas_admin_granted
                    else frozenset(),
                )

    if rate_limited:
        raise LoginRateLimitError
    if failed or principal is None or raw_session_token is None or raw_csrf_token is None:
        raise AuthenticationError
    return principal, raw_session_token, raw_csrf_token


def get_principal(session: Session, *, raw_session_token: str) -> AuthenticatedPrincipal:
    session_hash = digest_session_token(raw_session_token)
    with session.begin():
        set_rls_context(session, session_token_hash=session_hash)
        session_record = session.scalar(
            select(SessionRecord).where(
                SessionRecord.token_hash == session_hash,
                SessionRecord.revoked_at.is_(None),
                SessionRecord.expires_at > datetime.now(UTC),
            )
        )
        if session_record is None:
            raise AuthenticationError

        set_rls_context(
            session,
            user_id=session_record.user_id,
            session_token_hash=session_hash,
        )
        user = session.get(User, session_record.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError
        memberships = tuple(
            session.scalars(
                select(Membership).where(
                    Membership.user_id == user.id,
                    Membership.is_active.is_(True),
                )
            ).all()
        )
        membership_roles, permissions_by_membership = _membership_authorizations(
            session, memberships
        )
        establishments_by_membership = _membership_establishment_scopes(session, memberships)
        saas_admin_granted = _has_saas_admin_grant(session, user.id)
        valid_membership_ids = {membership.id for membership in memberships}
        if session_record.active_membership_id not in valid_membership_ids:
            session_record.active_membership_id = None
            session_record.active_establishment_id = None
            if len(memberships) == 1:
                candidate = memberships[0]
                assigned_roles = membership_roles.get(
                    candidate.id, frozenset({candidate.role})
                )
                scopes = establishments_by_membership.get(candidate.id, ())
                if len(scopes) <= 1 or Role.TENANT_ADMIN.value in assigned_roles:
                    session_record.active_membership_id = candidate.id
                    if len(scopes) == 1 and Role.TENANT_ADMIN.value not in assigned_roles:
                        session_record.active_establishment_id = scopes[0]

        selected_membership = next(
            (
                membership
                for membership in memberships
                if membership.id == session_record.active_membership_id
            ),
            None,
        )
        active_establishment_id = session_record.active_establishment_id
        if selected_membership is not None:
            assigned_roles = membership_roles.get(
                selected_membership.id, frozenset({selected_membership.role})
            )
            scopes = establishments_by_membership.get(selected_membership.id, ())
            if Role.TENANT_ADMIN.value in assigned_roles:
                active_establishment_id = None
            elif active_establishment_id not in scopes:
                active_establishment_id = scopes[0] if len(scopes) == 1 else None
            session_record.active_establishment_id = active_establishment_id
        else:
            session_record.active_establishment_id = None
        set_rls_context(
            session,
            user_id=user.id,
            tenant_id=selected_membership.tenant_id if selected_membership else None,
            is_saas_admin=saas_admin_granted,
            establishment_id=active_establishment_id,
            session_token_hash=session_hash,
        )
        if saas_admin_granted:
            _record_auth_event(
                session,
                action="authorization.saas_admin_session_access",
                subject_hash=_login_subject_hash(user.email),
                actor_user_id=user.id,
                details={"grant_active": True},
            )
            session.flush()
        return AuthenticatedPrincipal(
            user=user,
            session=session_record,
            memberships=memberships,
            membership_roles=membership_roles,
            permissions_by_membership=permissions_by_membership,
            establishments_by_membership=establishments_by_membership,
            saas_admin_granted=saas_admin_granted,
            saas_admin_permissions=_saas_admin_permission_codes(session)
            if saas_admin_granted
            else frozenset(),
        )


def select_active_context(
    session: Session,
    *,
    principal: AuthenticatedPrincipal,
    membership_id: UUID,
    establishment_id: UUID | None = None,
    csrf_token: str,
) -> AuthenticatedPrincipal:
    if principal.saas_admin_granted:
        raise ContextSelectionError
    provided_hash = digest_session_token(csrf_token)
    if not hmac.compare_digest(provided_hash, principal.session.csrf_token_hash):
        raise AuthenticationError

    now = datetime.now(UTC)
    with session.begin():
        set_rls_context(
            session,
            user_id=principal.user.id,
            session_token_hash=principal.session.token_hash,
        )
        session_record = session.scalar(
            select(SessionRecord).where(
                SessionRecord.id == principal.session.id,
                SessionRecord.user_id == principal.user.id,
                SessionRecord.token_hash == principal.session.token_hash,
                SessionRecord.revoked_at.is_(None),
                SessionRecord.expires_at > now,
            )
        )
        if session_record is None:
            raise AuthenticationError

        membership = session.scalar(
            select(Membership).where(
                Membership.id == membership_id,
                Membership.user_id == principal.user.id,
                Membership.is_active.is_(True),
            )
        )
        if membership is None:
            raise ContextSelectionError
        membership_roles, _ = _membership_authorizations(session, (membership,))
        assigned_roles = membership_roles.get(membership.id, frozenset())
        selected_role = next(iter(assigned_roles)) if len(assigned_roles) == 1 else None
        if selected_role is None or selected_role not in {item.value for item in Role}:
            raise ContextSelectionError

        establishment_scopes = _membership_establishment_scopes(session, (membership,)).get(
            membership.id, ()
        )
        selected_establishment_id: UUID | None = None
        if selected_role == Role.TENANT_ADMIN.value:
            if establishment_id is not None:
                authorized_establishment = session.scalar(
                    select(Establishment.id).where(
                        Establishment.id == establishment_id,
                        Establishment.tenant_id == membership.tenant_id,
                        Establishment.is_active.is_(True),
                    )
                )
                if authorized_establishment is None:
                    raise ContextSelectionError
                selected_establishment_id = authorized_establishment
        elif establishment_id is not None:
            if establishment_id not in establishment_scopes:
                raise ContextSelectionError
            selected_establishment_id = establishment_id
        elif len(establishment_scopes) == 1:
            selected_establishment_id = establishment_scopes[0]
        elif len(establishment_scopes) > 1:
            raise ContextSelectionError
        elif membership.establishment_id is not None:
            raise ContextSelectionError

        session_record.active_membership_id = membership.id
        session_record.active_establishment_id = selected_establishment_id
        set_rls_context(
            session,
            user_id=principal.user.id,
            tenant_id=membership.tenant_id,
            establishment_id=selected_establishment_id,
            session_token_hash=principal.session.token_hash,
        )
        _record_auth_event(
            session,
            action="identity.context_selected",
            subject_hash=_login_subject_hash(principal.user.email),
            actor_user_id=principal.user.id,
            details={
                "membership_id": str(membership.id),
                "role": selected_role,
                "establishment_id": str(selected_establishment_id)
                if selected_establishment_id
                else None,
            },
        )
        memberships = tuple(
            session.scalars(
                select(Membership).where(
                    Membership.user_id == principal.user.id,
                    Membership.is_active.is_(True),
                )
            ).all()
        )
        membership_roles, permissions_by_membership = _membership_authorizations(
            session, memberships
        )
        establishments_by_membership = _membership_establishment_scopes(session, memberships)
        session.flush()
        return AuthenticatedPrincipal(
            user=principal.user,
            session=session_record,
            memberships=memberships,
            membership_roles=membership_roles,
            permissions_by_membership=permissions_by_membership,
            establishments_by_membership=establishments_by_membership,
        )


def logout(session: Session, principal: AuthenticatedPrincipal, csrf_token: str) -> None:
    provided_hash = digest_session_token(csrf_token)
    if not hmac.compare_digest(provided_hash, principal.session.csrf_token_hash):
        raise AuthenticationError
    with session.begin():
        set_rls_context(
            session,
            user_id=principal.user.id,
            session_token_hash=principal.session.token_hash,
            is_saas_admin=principal.saas_admin_granted,
        )
        record = session.get(SessionRecord, principal.session.id)
        if record is not None and record.revoked_at is None:
            record.revoked_at = datetime.now(UTC)
            _record_auth_event(
                session,
                action="identity.logout",
                subject_hash=None,
                actor_user_id=principal.user.id,
            )


def change_password(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    current_password: str,
    new_password: str,
    csrf_token: str,
) -> tuple[AuthenticatedPrincipal, str, str]:
    provided_hash = digest_session_token(csrf_token)
    if not hmac.compare_digest(provided_hash, principal.session.csrf_token_hash):
        raise AuthenticationError

    now = datetime.now(UTC)
    original_lifetime = _as_utc(principal.session.expires_at) - _as_utc(
        principal.session.created_at
    )
    remembered_student = (
        principal.roles == [Role.STUDENT.value]
        and original_lifetime > timedelta(hours=settings.session_hours, minutes=1)
    )
    raw_session_token = generate_session_token()
    raw_csrf_token = generate_session_token()
    with session.begin():
        set_rls_context(
            session,
            user_id=principal.user.id,
            session_token_hash=principal.session.token_hash,
        )
        user = session.get(User, principal.user.id)
        record = session.scalar(
            select(SessionRecord).where(
                SessionRecord.id == principal.session.id,
                SessionRecord.user_id == principal.user.id,
                SessionRecord.revoked_at.is_(None),
                SessionRecord.expires_at > now,
            )
        )
        if (
            user is None
            or not user.is_active
            or record is None
            or not verify_password(current_password, user.password_hash)
        ):
            raise AuthenticationError

        user.password_hash = hash_password(new_password)
        session.execute(
            update(SessionRecord)
            .where(
                SessionRecord.user_id == user.id,
                SessionRecord.id != record.id,
                SessionRecord.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        record.token_hash = digest_session_token(raw_session_token)
        record.csrf_token_hash = digest_session_token(raw_csrf_token)
        record.created_at = now
        record.expires_at = (
            now + timedelta(days=STUDENT_REMEMBER_SESSION_DAYS)
            if remembered_student
            else now + timedelta(hours=settings.session_hours)
        )
        _record_auth_event(
            session,
            action="identity.password_changed",
            subject_hash=_login_subject_hash(user.email),
            actor_user_id=user.id,
        )
        session.flush()
        updated_principal = AuthenticatedPrincipal(
            user=user,
            session=record,
            memberships=principal.memberships,
            membership_roles=principal.membership_roles,
            permissions_by_membership=principal.permissions_by_membership,
            establishments_by_membership=principal.establishments_by_membership,
            saas_admin_granted=principal.saas_admin_granted,
            saas_admin_permissions=principal.saas_admin_permissions,
        )
    return updated_principal, raw_session_token, raw_csrf_token


def deactivate_account(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    password: str,
    csrf_token: str,
) -> None:
    provided_hash = digest_session_token(csrf_token)
    if not hmac.compare_digest(provided_hash, principal.session.csrf_token_hash):
        raise AuthenticationError

    now = datetime.now(UTC)
    with session.begin():
        set_rls_context(
            session,
            user_id=principal.user.id,
            session_token_hash=principal.session.token_hash,
        )
        user = session.get(User, principal.user.id)
        record = session.scalar(
            select(SessionRecord).where(
                SessionRecord.id == principal.session.id,
                SessionRecord.user_id == principal.user.id,
                SessionRecord.revoked_at.is_(None),
                SessionRecord.expires_at > now,
            )
        )
        if (
            user is None
            or not user.is_active
            or record is None
            or not verify_password(password, user.password_hash)
        ):
            raise AuthenticationError

        user.is_active = False
        session.execute(
            update(SessionRecord)
            .where(
                SessionRecord.user_id == user.id,
                SessionRecord.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        _record_auth_event(
            session,
            action="identity.account_deactivated",
            subject_hash=_login_subject_hash(user.email),
            actor_user_id=user.id,
        )
