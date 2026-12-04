from __future__ import annotations

import argparse
import os
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role as AccessRole
from unifood.logic_rules.access_rules import permissions_for_role
from unifood.persistence.models import (
    AuditEvent,
    AuthAuditEvent,
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    EstablishmentMembership,
    Membership,
    MembershipRole,
    Permission,
    Product,
    ProductCategory,
    RolePermission,
    SaasAdminGrant,
    Tenant,
    User,
)
from unifood.persistence.models import Role as RoleRecord
from unifood.processor.authentication import hash_password

TARGET_DATABASE = "uniFoodBD"
REQUIRED_ALEMBIC_REVISION = "0013_pickup_credential_lifecycle"
SUPPORTED_ALEMBIC_REVISIONS = frozenset(
    {REQUIRED_ALEMBIC_REVISION, "0014_phase12_reporting"}
)
BOOTSTRAP_ID = "unifood-demo-roster-20261204-1054-utp-vitu"
TENANT_NAME = "VITUTE"
CAMPUS_CODE = "UTP-TRUJILLO"
CAMPUS_NAME = "Universidad Tecnológica del Perú – Sede Trujillo"
ESTABLISHMENT_SLUG = "cafeteria-universidad-trujillo"
ESTABLISHMENT_NAME = "Cafetería VITUTE"
CATEGORY_NAME = "DEMO Categoría de prueba"
PRODUCT_NAME = "DEMO Producto de prueba"
BATCH_NAME = "DEMO Tanda de prueba 7 días"
SAAS_PERMISSIONS = frozenset(
    {"tenants:manage", "campuses:manage", "support:manage", "metrics:read"}
)

DEMO_EMAILS = {
    "student": "demo.estudiante@unifood.com",
    "cashier": "demo.caja@unifood.com",
    "kitchen": "demo.cocina@unifood.com",
    "delivery": "demo.entrega@unifood.com",
    "tenant_admin": "demo.negocio@unifood.com",
    "saas_admin": "demo.saas@unifood.com",
}
DEMO_DISPLAY_NAMES = {
    "student": "Estudiante Demo",
    "cashier": "Operador de Caja Demo",
    "kitchen": "Operador de Cocina Demo",
    "delivery": "Personal de Entrega Demo",
    "tenant_admin": "Administrador de Negocio Demo",
    "saas_admin": "Administrador de Plataforma Demo",
}

_BATCH_START = datetime(2026, 12, 4, 2, 0, tzinfo=UTC)
_BATCH_END = datetime(2026, 12, 11, 4, 59, tzinfo=UTC)
_LOCAL_TIMEZONE = timezone(timedelta(hours=-5))


class DemoBootstrapError(RuntimeError):
    """Base class for controlled, non-secret bootstrap failures."""


class DemoBootstrapSafetyError(DemoBootstrapError):
    """The requested target, privileges, schema, or DEMO scope is unsafe."""


class DemoBootstrapConflict(DemoBootstrapError):
    """A reserved DEMO identifier already exists; the bootstrap is one-shot."""


@dataclass(frozen=True)
class DemoBootstrapResult:
    credentials: dict[str, str]
    tenant_id: UUID
    campus_id: UUID
    establishment_id: UUID


def _validate_inputs(
    *, database_name: str, confirmed_target: str, has_bypassrls: bool, now: datetime
) -> None:
    if not database_name or database_name != confirmed_target:
        raise DemoBootstrapSafetyError(
            "La confirmación del destino no coincide con la base conectada."
        )
    if not has_bypassrls:
        raise DemoBootstrapSafetyError("El rol conectado no puede omitir RLS para este bootstrap.")
    if now.tzinfo is None:
        raise DemoBootstrapSafetyError("La hora del bootstrap debe incluir zona horaria.")
    current_utc = now.astimezone(UTC)
    if not (_BATCH_START <= current_utc <= _BATCH_END):
        raise DemoBootstrapSafetyError(
            "La ventana DEMO aprobada ya no está vigente; no se insertó nada."
        )


def _verify_live_postgres_context(
    executor: Session | Connection, *, database_name: str, confirmed_target: str
) -> bool:
    target = executor.execute(
        text(
            "SELECT current_database(), role.rolsuper, role.rolbypassrls "
            "FROM pg_roles AS role WHERE role.rolname = current_user"
        )
    ).one_or_none()
    if target is None or target[0] != database_name or database_name != confirmed_target:
        raise DemoBootstrapSafetyError("La base PostgreSQL real no coincide con la confirmación.")
    has_live_privilege = bool(target[1] or target[2])
    if not has_live_privilege:
        raise DemoBootstrapSafetyError("El rol real conectado carece de privilegio BYPASSRLS.")
    revision = executor.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar_one_or_none()
    if revision not in SUPPORTED_ALEMBIC_REVISIONS:
        raise DemoBootstrapSafetyError(
            "La revisión Alembic real no está admitida para provisionar."
        )
    return has_live_privilege


def _ensure_required_roles_and_permissions(session: Session) -> dict[str, RoleRecord]:
    needed_codes = {
        AccessRole.CASHIER.value,
        AccessRole.KITCHEN.value,
        AccessRole.DELIVERY.value,
        AccessRole.TENANT_ADMIN.value,
        AccessRole.SAAS_ADMIN.value,
    }
    role_rows = session.scalars(select(RoleRecord).where(RoleRecord.code.in_(needed_codes))).all()
    roles = {role.code: role for role in role_rows}
    if set(roles) != needed_codes:
        raise DemoBootstrapSafetyError("Faltan roles del sistema requeridos; no se insertó nada.")

    permissions_by_role: dict[str, frozenset[str]] = {
        AccessRole.CASHIER.value: permissions_for_role(AccessRole.CASHIER),
        AccessRole.KITCHEN.value: permissions_for_role(AccessRole.KITCHEN),
        AccessRole.DELIVERY.value: permissions_for_role(AccessRole.DELIVERY),
        AccessRole.TENANT_ADMIN.value: permissions_for_role(AccessRole.TENANT_ADMIN),
        AccessRole.SAAS_ADMIN.value: SAAS_PERMISSIONS,
    }
    for code, expected_permissions in permissions_by_role.items():
        actual_permissions = frozenset(
            session.scalars(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == roles[code].id)
            ).all()
        )
        if actual_permissions != expected_permissions:
            raise DemoBootstrapSafetyError(
                f"Los permisos del rol {code} no coinciden exactamente con el alcance esperado."
            )
    return roles


def _check_reserved_identifier_collisions(session: Session) -> None:
    existing_emails = set(
        session.scalars(select(User.email).where(User.email.in_(tuple(DEMO_EMAILS.values())))).all()
    )
    if existing_emails:
        raise DemoBootstrapConflict("Ya existe al menos un correo reservado para el padrón DEMO.")

    if session.scalar(select(CampusSite.id).where(CampusSite.code == CAMPUS_CODE).limit(1)):
        raise DemoBootstrapConflict("El código de campus DEMO ya existe.")
    if session.scalar(select(Tenant.id).where(Tenant.name == TENANT_NAME).limit(1)):
        raise DemoBootstrapConflict("El nombre del tenant DEMO ya existe.")
    if session.scalar(
        select(Establishment.id).where(Establishment.slug == ESTABLISHMENT_SLUG).limit(1)
    ):
        raise DemoBootstrapConflict("El slug del establecimiento DEMO ya existe.")


def provision_demo_roster(
    session: Session,
    *,
    database_name: str,
    confirmed_target: str,
    has_bypassrls: bool,
    now: datetime,
) -> DemoBootstrapResult:
    """Atomically provision the exact authorized local DEMO roster once.

    The production CLI additionally enforces the literal `uniFoodBD` target,
    PostgreSQL privilege and Alembic revision before it calls this function.
    Tests may call this function only against an isolated database clone.
    """
    _validate_inputs(
        database_name=database_name,
        confirmed_target=confirmed_target,
        has_bypassrls=has_bypassrls,
        now=now,
    )

    with session.begin():
        if session.get_bind().dialect.name == "postgresql":
            _verify_live_postgres_context(
                session,
                database_name=database_name,
                confirmed_target=confirmed_target,
            )
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_name, 0))"),
                {"lock_name": BOOTSTRAP_ID},
            )
        _check_reserved_identifier_collisions(session)
        roles = _ensure_required_roles_and_permissions(session)

        credentials = {email: secrets.token_urlsafe(32) for email in DEMO_EMAILS.values()}
        user_ids = {profile: uuid4() for profile in DEMO_EMAILS}
        campus_id = uuid4()
        tenant_id = uuid4()
        establishment_id = uuid4()

        campus = CampusSite(
            id=campus_id,
            code=CAMPUS_CODE,
            name=CAMPUS_NAME,
            is_active=True,
        )
        tenant = Tenant(id=tenant_id, name=TENANT_NAME, status="active")
        establishment = Establishment(
            id=establishment_id,
            tenant_id=tenant_id,
            site_id=campus_id,
            slug=ESTABLISHMENT_SLUG,
            name=ESTABLISHMENT_NAME,
            description=(
                "DEMO para pruebas locales; identificador externo TRUX-CAF-VITUTE; "
                "ubicación interna y horario pendientes de validación. "
                "No utilizar como dato operativo real."
            ),
            address="Universidad Tecnológica del Perú – Sede Trujillo (DEMO; ubicación interna pendiente)",
            opening_hours={},
            is_active=True,
        )
        session.add_all([campus, tenant])
        session.flush()
        session.add(establishment)
        session.flush()

        user_rows: dict[str, User] = {}
        for profile, email in DEMO_EMAILS.items():
            user = User(
                id=user_ids[profile],
                email=email,
                password_hash=hash_password(credentials[email]),
                display_name=DEMO_DISPLAY_NAMES[profile],
                is_active=True,
                is_saas_admin=False,
            )
            user_rows[profile] = user
        session.add_all(user_rows.values())
        session.flush()

        membership_profiles = {
            "cashier": (AccessRole.CASHIER.value, establishment_id),
            "kitchen": (AccessRole.KITCHEN.value, establishment_id),
            "delivery": (AccessRole.DELIVERY.value, establishment_id),
            "tenant_admin": (AccessRole.TENANT_ADMIN.value, None),
        }
        memberships: dict[str, Membership] = {}
        for profile, (role_code, scope_establishment_id) in membership_profiles.items():
            membership = Membership(
                id=uuid4(),
                tenant_id=tenant_id,
                user_id=user_ids[profile],
                establishment_id=scope_establishment_id,
                role=role_code,
                is_active=True,
            )
            memberships[profile] = membership
            session.add(membership)
        session.flush()

        for profile, (role_code, _) in membership_profiles.items():
            membership = memberships[profile]
            session.add(
                MembershipRole(
                    id=uuid4(),
                    membership_id=membership.id,
                    tenant_id=tenant_id,
                    user_id=user_ids[profile],
                    role_id=roles[role_code].id,
                )
            )
            if profile in {"cashier", "kitchen", "delivery"}:
                session.add(
                    EstablishmentMembership(
                        id=uuid4(),
                        tenant_id=tenant_id,
                        user_id=user_ids[profile],
                        membership_id=membership.id,
                        establishment_id=establishment_id,
                        is_active=True,
                    )
                )

        saas_grant = SaasAdminGrant(
            user_id=user_ids["saas_admin"],
            granted_by_user_id=None,
            reason=(
                "DEMO grant global expresamente autorizado para pruebas locales en uniFoodBD; "
                "no usar para datos operativos reales."
            ),
            revoked_at=None,
        )
        session.add(saas_grant)

        category = ProductCategory(
            id=uuid4(),
            tenant_id=tenant_id,
            establishment_id=establishment_id,
            name=CATEGORY_NAME,
            is_active=True,
        )
        session.add(category)
        session.flush()
        product = Product(
            id=uuid4(),
            tenant_id=tenant_id,
            establishment_id=establishment_id,
            name=PRODUCT_NAME,
            description="Producto sintético de prueba; no genera pedidos ni pagos.",
            price_cents=1000,
            category_id=category.id,
            photo_url=None,
            is_active=True,
            is_available=True,
        )
        batch = Batch(
            id=uuid4(),
            tenant_id=tenant_id,
            establishment_id=establishment_id,
            name=BATCH_NAME,
            starts_at=_BATCH_START,
            ends_at=_BATCH_END,
            max_orders=30,
            is_active=True,
        )
        session.add_all([product, batch])
        session.flush()
        session.add(
            BatchProduct(
                id=uuid4(),
                tenant_id=tenant_id,
                batch_id=batch.id,
                product_id=product.id,
                available_quantity=30,
            )
        )

        for profile, user in user_rows.items():
            session.add(
                AuthAuditEvent(
                    actor_user_id=None,
                    action="identity.demo_user_provisioned",
                    subject_hash=None,
                    details={
                        "bootstrap_id": BOOTSTRAP_ID,
                        "user_id": str(user.id),
                        "profile": profile,
                    },
                )
            )
        session.add(
            AuthAuditEvent(
                actor_user_id=None,
                action="authorization.saas_admin.demo_grant_created",
                subject_hash=None,
                details={
                    "bootstrap_id": BOOTSTRAP_ID,
                    "user_id": str(user_ids["saas_admin"]),
                    "scope": "global",
                    "permissions": sorted(SAAS_PERMISSIONS),
                },
            )
        )
        session.add(
            AuditEvent(
                tenant_id=tenant_id,
                actor_user_id=None,
                action="demo.bootstrap.completed",
                entity_type="demo_bootstrap",
                entity_id=BOOTSTRAP_ID,
                details={
                    "campus_id": str(campus_id),
                    "campus_code": CAMPUS_CODE,
                    "tenant_id": str(tenant_id),
                    "tenant_code": "TENANT-UTP-TRUJILLO",
                    "establishment_id": str(establishment_id),
                    "establishment_code": "TRUX-CAF-VITUTE",
                    "demo_only": True,
                    "profile_count": len(DEMO_EMAILS),
                    "membership_count": len(memberships),
                    "scoped_staff_count": 3,
                    "global_saas_grant_count": 1,
                    "orders_created": 0,
                    "payments_created": 0,
                },
            )
        )
        session.flush()

    return DemoBootstrapResult(
        credentials=credentials,
        tenant_id=tenant_id,
        campus_id=campus_id,
        establishment_id=establishment_id,
    )


def _connection_url_from_environment() -> URL:
    raw_url = os.environ.get("UNIFOOD_DATABASE_URL", "")
    if not raw_url:
        raise DemoBootstrapSafetyError("UNIFOOD_DATABASE_URL no está configurada.")
    try:
        url = make_url(raw_url)
    except Exception as exc:
        raise DemoBootstrapSafetyError("La URL de conexión no se pudo interpretar.") from exc
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    if Path("/.dockerenv").exists() and url.host in {"localhost", "127.0.0.1"}:
        url = url.set(host="host.docker.internal")
    return url


def _verify_production_target(connection: Connection, confirmed_target: str) -> bool:
    if confirmed_target != TARGET_DATABASE:
        raise DemoBootstrapSafetyError("La CLI solo acepta la confirmación literal uniFoodBD.")
    return _verify_live_postgres_context(
        connection,
        database_name=TARGET_DATABASE,
        confirmed_target=confirmed_target,
    )


def _emit_credentials(result: DemoBootstrapResult) -> None:
    print("Bootstrap DEMO completado; las contraseñas no se guardaron en archivos ni auditoría.")
    print(f"Base: {TARGET_DATABASE}; cuentas: {len(result.credentials)}")
    for profile, email in DEMO_EMAILS.items():
        print(f"{DEMO_DISPLAY_NAMES[profile]} | {email} | {result.credentials[email]}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Provisiona una sola vez el roster DEMO autorizado en uniFoodBD local."
    )
    parser.add_argument("--confirm-target", required=True)
    args = parser.parse_args(argv)

    if os.environ.get("UNIFOOD_ENV", "").lower() not in {"development", "test"}:
        print("ABORTADO: este bootstrap solo se permite en development/test.", file=sys.stderr)
        return 2

    engine = None
    try:
        database_url = _connection_url_from_environment()
        engine = create_engine(
            database_url,
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args={"connect_timeout": 5},
        )
        with engine.connect() as connection:
            has_bypassrls = _verify_production_target(connection, args.confirm_target)
            database_name = connection.execute(text("SELECT current_database()")).scalar_one()
        with Session(engine, expire_on_commit=False) as session:
            result = provision_demo_roster(
                session,
                database_name=database_name,
                confirmed_target=args.confirm_target,
                has_bypassrls=has_bypassrls,
                now=datetime.now(_LOCAL_TIMEZONE),
            )
        _emit_credentials(result)
        return 0
    except DemoBootstrapError as exc:
        print(f"ABORTADO: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print(
            "ABORTADO: error técnico no detallado. "
            "Verifique el estado de la base antes de reintentar; "
            "no imprima URL, credenciales ni secretos.",
            file=sys.stderr,
        )
        return 3
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
