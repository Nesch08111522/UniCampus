from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import and_, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from unifood.logic_rules.access_rules import Role
from unifood.logic_rules.catalog_rules import can_manage_establishment, is_sellable, validate_quantity
from unifood.persistence.database import set_rls_context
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
    Order,
    Product,
    ProductCategory,
    Role as RoleRecord,
    Tenant,
    User,
)
from unifood.processor.authentication_service import AuthenticatedPrincipal


class AdminNotFound(Exception):
    pass


class AdminForbidden(Exception):
    pass


class AdminConflict(Exception):
    pass


class AdminInvalid(Exception):
    pass


_MANAGEMENT_ROLES = frozenset({Role.TENANT_ADMIN.value, Role.ESTABLISHMENT_ADMIN.value})
_STAFF_ROLES = frozenset(
    {
        Role.CASHIER.value,
        Role.KITCHEN.value,
        Role.DELIVERY.value,
        Role.ESTABLISHMENT_ADMIN.value,
    }
)


def _actor_role(principal: AuthenticatedPrincipal) -> str:
    if principal.role not in _MANAGEMENT_ROLES or not principal.has_permission("catalog:manage"):
        raise AdminForbidden("Esta operación requiere administración del concesionario.")
    return principal.role


def _get_target_establishment(
    session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID
) -> Establishment:
    role = _actor_role(principal)
    membership = next(
        (
            item
            for item in principal.active_memberships
            if item.id == principal.session.active_membership_id
        ),
        None,
    )
    if membership is None:
        raise AdminForbidden("Selecciona una pertenencia autorizada antes de administrar el catálogo.")
    set_rls_context(
        session,
        user_id=principal.user.id,
        tenant_id=membership.tenant_id,
        establishment_id=principal.session.active_establishment_id,
        session_token_hash=principal.session.token_hash,
    )
    establishment = session.scalar(
        select(Establishment).where(
            Establishment.id == establishment_id,
            Establishment.tenant_id == membership.tenant_id,
        )
    )
    if establishment is None:
        raise AdminNotFound("No se encontró el establecimiento en tu concesionario.")
    authorized_ids = principal.establishments_by_membership.get(membership.id, ())
    if not can_manage_establishment(
        role=role,
        principal_tenant_id=str(membership.tenant_id),
        target_tenant_id=str(establishment.tenant_id),
        target_establishment_id=str(establishment.id),
        authorized_establishment_ids=tuple(map(str, authorized_ids)),
    ):
        raise AdminForbidden("El establecimiento está fuera de tu ámbito autorizado.")
    if role == Role.ESTABLISHMENT_ADMIN.value and establishment.id != principal.session.active_establishment_id:
        raise AdminForbidden("Solo puedes administrar el establecimiento activo de tu pertenencia.")
    set_rls_context(
        session,
        user_id=principal.user.id,
        tenant_id=establishment.tenant_id,
        establishment_id=establishment.id,
        session_token_hash=principal.session.token_hash,
    )
    return establishment


def _audit(
    session: Session,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    action: str,
    entity_type: str,
    entity_id: UUID,
    details: dict[str, object] | None = None,
) -> None:
    session.add(
        AuditEvent(
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details or {},
        )
    )


def _row(entity: object) -> dict[str, object]:
    if isinstance(entity, CampusSite):
        return {"id": str(entity.id), "code": entity.code, "name": entity.name, "is_active": entity.is_active}
    if isinstance(entity, Tenant):
        return {"id": str(entity.id), "name": entity.name, "status": entity.status}
    if isinstance(entity, Establishment):
        return {
            "id": str(entity.id), "tenant_id": str(entity.tenant_id), "site_id": str(entity.site_id),
            "slug": entity.slug, "name": entity.name, "description": entity.description,
            "contact_email": entity.contact_email, "phone": entity.phone, "address": entity.address,
            "opening_hours": entity.opening_hours, "is_active": entity.is_active,
        }
    if isinstance(entity, ProductCategory):
        return {"id": str(entity.id), "name": entity.name, "is_active": entity.is_active}
    if isinstance(entity, Product):
        return {
            "id": str(entity.id), "name": entity.name, "description": entity.description,
            "price_cents": entity.price_cents, "category_id": str(entity.category_id) if entity.category_id else None,
            "photo_url": entity.photo_url, "is_active": entity.is_active, "is_available": entity.is_available,
        }
    if isinstance(entity, Batch):
        return {
            "id": str(entity.id), "name": entity.name, "starts_at": entity.starts_at,
            "ends_at": entity.ends_at, "max_orders": entity.max_orders, "is_active": entity.is_active,
        }
    raise TypeError("Tipo de entidad administrativa no serializable.")


def _mark_changed(
    session: Session, *, principal: AuthenticatedPrincipal, establishment: Establishment,
    action: str, entity_type: str, entity_id: UUID, details: dict[str, object] | None = None,
) -> None:
    _audit(
        session, tenant_id=establishment.tenant_id, actor_id=principal.user.id,
        action=action, entity_type=entity_type, entity_id=entity_id, details=details,
    )


def _patch_fields(
    entity: object,
    data: dict[str, object],
    *,
    nullable_fields: frozenset[str] = frozenset(),
) -> None:
    for key, value in data.items():
        if value is not None or key in nullable_fields:
            setattr(entity, key, value)


def _run_admin(session: Session, principal: AuthenticatedPrincipal, operation):
    try:
        with session.begin():
            result = operation()
            session.flush()
            return result
    except IntegrityError as exc:
        session.rollback()
        raise AdminConflict("El cambio entra en conflicto con datos existentes o referencias activas.") from exc


def list_tenants(session: Session, principal: AuthenticatedPrincipal) -> list[dict[str, object]]:
    if not principal.saas_admin_granted or not principal.has_permission("tenants:manage"):
        raise AdminForbidden("Se requiere un grant SaaS activo y permiso de gestión de concesionarios.")
    def operation():
        set_rls_context(session, user_id=principal.user.id, is_saas_admin=True, session_token_hash=principal.session.token_hash)
        rows = session.scalars(select(Tenant).order_by(Tenant.name)).all()
        return [_row(row) for row in rows]
    return _run_admin(session, principal, operation)


def create_tenant(session: Session, principal: AuthenticatedPrincipal, data: dict[str, object]) -> dict[str, object]:
    if not principal.saas_admin_granted or not principal.has_permission("tenants:manage"):
        raise AdminForbidden("Se requiere un grant SaaS activo y permiso de gestión de concesionarios.")
    def operation():
        set_rls_context(session, user_id=principal.user.id, is_saas_admin=True, session_token_hash=principal.session.token_hash)
        row = Tenant(id=uuid4(), name=str(data["name"]), status=str(data["status"]))
        session.add(row)
        session.flush()
        set_rls_context(session, user_id=principal.user.id, tenant_id=row.id, session_token_hash=principal.session.token_hash)
        _audit(session, tenant_id=row.id, actor_id=principal.user.id, action="tenant.created", entity_type="tenant", entity_id=row.id)
        return _row(row)
    return _run_admin(session, principal, operation)


def patch_tenant(session: Session, principal: AuthenticatedPrincipal, tenant_id: UUID, data: dict[str, object]) -> dict[str, object]:
    if not principal.saas_admin_granted or not principal.has_permission("tenants:manage"):
        raise AdminForbidden("Se requiere un grant SaaS activo y permiso de gestión de concesionarios.")
    def operation():
        set_rls_context(session, user_id=principal.user.id, is_saas_admin=True, session_token_hash=principal.session.token_hash)
        tenant = session.get(Tenant, tenant_id)
        if tenant is None:
            raise AdminNotFound("Concesionario no encontrado.")
        for key, value in data.items():
            if value is not None:
                setattr(tenant, key, value)
        set_rls_context(session, user_id=principal.user.id, tenant_id=tenant.id, session_token_hash=principal.session.token_hash)
        _audit(session, tenant_id=tenant.id, actor_id=principal.user.id, action="tenant.updated", entity_type="tenant", entity_id=tenant.id, details={"changed_fields": sorted(data)})
        return _row(tenant)
    return _run_admin(session, principal, operation)


def list_campuses(session: Session, principal: AuthenticatedPrincipal) -> list[dict[str, object]]:
    if not principal.saas_admin_granted or not principal.has_permission("campuses:manage"):
        raise AdminForbidden("Se requiere un grant SaaS activo con permiso para administrar campus.")
    def operation():
        set_rls_context(session, user_id=principal.user.id, is_saas_admin=True, session_token_hash=principal.session.token_hash)
        rows = session.scalars(select(CampusSite).order_by(CampusSite.name)).all()
        return [_row(row) for row in rows]
    return _run_admin(session, principal, operation)


def save_campus(session: Session, principal: AuthenticatedPrincipal, data: dict[str, object], campus_id: UUID | None = None) -> dict[str, object]:
    if not principal.saas_admin_granted or not principal.has_permission("campuses:manage"):
        raise AdminForbidden("Se requiere un grant SaaS activo con permiso para administrar campus.")
    def operation():
        set_rls_context(session, user_id=principal.user.id, is_saas_admin=True, session_token_hash=principal.session.token_hash)
        row = session.get(CampusSite, campus_id) if campus_id else CampusSite(id=uuid4())
        if campus_id and row is None:
            raise AdminNotFound("Campus no encontrado.")
        for key, value in data.items():
            if value is not None:
                setattr(row, key, value)
        if not campus_id:
            session.add(row)
        session.flush()
        action = "campus.updated" if campus_id else "campus.created"
        session.add(
            AuthAuditEvent(
                actor_user_id=principal.user.id,
                action=action,
                details={"entity_type": "campus", "entity_id": str(row.id)},
            )
        )
        return _row(row)
    return _run_admin(session, principal, operation)


def list_establishments(session: Session, principal: AuthenticatedPrincipal) -> list[dict[str, object]]:
    _actor_role(principal)
    membership = next((m for m in principal.active_memberships if m.id == principal.session.active_membership_id), None)
    if membership is None:
        raise AdminForbidden("Selecciona una pertenencia autorizada.")
    def operation():
        set_rls_context(session, user_id=principal.user.id, tenant_id=membership.tenant_id, establishment_id=principal.session.active_establishment_id, session_token_hash=principal.session.token_hash)
        statement = select(Establishment).where(Establishment.tenant_id == membership.tenant_id)
        if principal.role == Role.ESTABLISHMENT_ADMIN.value:
            statement = statement.where(Establishment.id == principal.session.active_establishment_id)
        rows = session.scalars(statement.order_by(Establishment.name)).all()
        return [_row(row) for row in rows]
    return _run_admin(session, principal, operation)


def create_establishment(session: Session, principal: AuthenticatedPrincipal, data: dict[str, object]) -> dict[str, object]:
    if principal.role != Role.TENANT_ADMIN.value or not principal.has_permission("establishments:manage"):
        raise AdminForbidden("Solo un administrador del concesionario puede crear establecimientos.")
    membership = next((m for m in principal.active_memberships if m.id == principal.session.active_membership_id), None)
    if membership is None:
        raise AdminForbidden("Selecciona una pertenencia autorizada.")
    def operation():
        set_rls_context(session, user_id=principal.user.id, tenant_id=membership.tenant_id, session_token_hash=principal.session.token_hash)
        site = session.scalar(select(CampusSite).where(CampusSite.id == data["site_id"], CampusSite.is_active.is_(True)))
        if site is None:
            raise AdminInvalid("Debes elegir un campus activo.")
        row = Establishment(id=uuid4(), tenant_id=membership.tenant_id, **data)
        session.add(row)
        session.flush()
        _audit(session, tenant_id=membership.tenant_id, actor_id=principal.user.id, action="establishment.created", entity_type="establishment", entity_id=row.id)
        return _row(row)
    return _run_admin(session, principal, operation)


def patch_establishment(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, data: dict[str, object]) -> dict[str, object]:
    def operation():
        row = _get_target_establishment(session, principal, establishment_id)
        _patch_fields(row, data, nullable_fields=frozenset({"contact_email", "phone"}))
        _mark_changed(session, principal=principal, establishment=row, action="establishment.updated", entity_type="establishment", entity_id=row.id)
        return _row(row)
    return _run_admin(session, principal, operation)


def deactivate_establishment(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID) -> dict[str, object]:
    return patch_establishment(session, principal, establishment_id, {"is_active": False})


def list_categories(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID) -> list[dict[str, object]]:
    def operation():
        row = _get_target_establishment(session, principal, establishment_id)
        categories = session.scalars(select(ProductCategory).where(ProductCategory.tenant_id == row.tenant_id, ProductCategory.establishment_id == row.id).order_by(ProductCategory.name)).all()
        return [_row(category) for category in categories]
    return _run_admin(session, principal, operation)


def save_category(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, data: dict[str, object], category_id: UUID | None = None) -> dict[str, object]:
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        row = session.scalar(select(ProductCategory).where(ProductCategory.id == category_id, ProductCategory.tenant_id == establishment.tenant_id, ProductCategory.establishment_id == establishment.id)) if category_id else ProductCategory(id=uuid4(), tenant_id=establishment.tenant_id, establishment_id=establishment.id, name=str(data["name"]))
        if category_id and row is None:
            raise AdminNotFound("Categoría no encontrada.")
        if category_id:
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
        else:
            session.add(row)
        _mark_changed(session, principal=principal, establishment=establishment, action="category.updated" if category_id else "category.created", entity_type="product_category", entity_id=row.id)
        return _row(row)
    return _run_admin(session, principal, operation)


def list_products(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID) -> list[dict[str, object]]:
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        rows = session.scalars(select(Product).where(Product.tenant_id == establishment.tenant_id, Product.establishment_id == establishment.id).order_by(Product.name)).all()
        return [_row(row) for row in rows]
    return _run_admin(session, principal, operation)


def save_product(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, data: dict[str, object], product_id: UUID | None = None) -> dict[str, object]:
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        category_id = data.get("category_id")
        if category_id is not None:
            category = session.scalar(select(ProductCategory).where(ProductCategory.id == category_id, ProductCategory.tenant_id == establishment.tenant_id, ProductCategory.establishment_id == establishment.id, ProductCategory.is_active.is_(True)))
            if category is None:
                raise AdminInvalid("La categoría debe estar activa y pertenecer a este establecimiento.")
        row = session.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == establishment.tenant_id, Product.establishment_id == establishment.id)) if product_id else Product(id=uuid4(), tenant_id=establishment.tenant_id, establishment_id=establishment.id, name=str(data["name"]), description=str(data.get("description", "")), price_cents=int(data["price_cents"]), category_id=category_id, photo_url=data.get("photo_url"), is_active=True, is_available=bool(data.get("is_available", True)))
        if product_id and row is None:
            raise AdminNotFound("Producto no encontrado.")
        if product_id:
            _patch_fields(row, data, nullable_fields=frozenset({"category_id", "photo_url"}))
        else:
            session.add(row)
        _mark_changed(session, principal=principal, establishment=establishment, action="product.updated" if product_id else "product.created", entity_type="product", entity_id=row.id, details={"price_cents": row.price_cents, "is_active": row.is_active, "is_available": row.is_available})
        return _row(row)
    return _run_admin(session, principal, operation)


def deactivate_product(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, product_id: UUID) -> dict[str, object]:
    return save_product(session, principal, establishment_id, {"is_active": False}, product_id)


def list_batches(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID) -> list[dict[str, object]]:
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        batches = session.scalars(select(Batch).where(Batch.tenant_id == establishment.tenant_id, Batch.establishment_id == establishment.id).order_by(Batch.starts_at)).all()
        results = []
        for batch in batches:
            data = _row(batch)
            inventory = session.execute(select(BatchProduct.product_id, BatchProduct.available_quantity).where(BatchProduct.tenant_id == establishment.tenant_id, BatchProduct.batch_id == batch.id)).all()
            data["inventory"] = [{"product_id": str(product_id), "available_quantity": quantity} for product_id, quantity in inventory]
            results.append(data)
        return results
    return _run_admin(session, principal, operation)


def save_batch(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, data: dict[str, object], batch_id: UUID | None = None) -> dict[str, object]:
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        if batch_id:
            row = session.scalar(select(Batch).where(Batch.id == batch_id, Batch.tenant_id == establishment.tenant_id, Batch.establishment_id == establishment.id))
            if row is None:
                raise AdminNotFound("Tanda no encontrada.")
            _patch_fields(row, data, nullable_fields=frozenset({"max_orders"}))
        else:
            row = Batch(id=uuid4(), tenant_id=establishment.tenant_id, establishment_id=establishment.id, **data)
            session.add(row)
        if row.ends_at <= row.starts_at:
            raise AdminInvalid("El cierre de la tanda debe ser posterior a su inicio.")
        _mark_changed(session, principal=principal, establishment=establishment, action="batch.updated" if batch_id else "batch.created", entity_type="batch", entity_id=row.id, details={"starts_at": row.starts_at.isoformat(), "ends_at": row.ends_at.isoformat(), "max_orders": row.max_orders})
        return _row(row)
    return _run_admin(session, principal, operation)


def set_batch_inventory(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, batch_id: UUID, product_id: UUID, available_quantity: int) -> dict[str, object]:
    quantity = validate_quantity(available_quantity)
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        batch = session.scalar(select(Batch).where(Batch.id == batch_id, Batch.tenant_id == establishment.tenant_id, Batch.establishment_id == establishment.id, Batch.is_active.is_(True)))
        product = session.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == establishment.tenant_id, Product.establishment_id == establishment.id, Product.is_active.is_(True)))
        if batch is None or product is None:
            raise AdminNotFound("La tanda o el producto activo no existe en este establecimiento.")
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            ok = session.scalar(text("SELECT public.unifood_set_batch_product_quantity(:row_id, :batch_id, :product_id, :quantity)"), {"row_id": uuid4(), "batch_id": batch.id, "product_id": product.id, "quantity": quantity})
            if not ok:
                raise AdminForbidden("El usuario runtime rechazó la actualización del inventario por falta de permisos.")
        else:
            current = session.scalar(select(BatchProduct).where(BatchProduct.tenant_id == establishment.tenant_id, BatchProduct.batch_id == batch.id, BatchProduct.product_id == product.id))
            if current is None:
                current = BatchProduct(id=uuid4(), tenant_id=establishment.tenant_id, batch_id=batch.id, product_id=product.id, available_quantity=quantity)
                session.add(current)
            else:
                current.available_quantity = quantity
        _mark_changed(session, principal=principal, establishment=establishment, action="batch.inventory_set", entity_type="batch_product", entity_id=batch.id, details={"product_id": str(product.id), "available_quantity": quantity})
        return {"batch_id": str(batch.id), "product_id": str(product.id), "available_quantity": quantity}
    return _run_admin(session, principal, operation)


def list_staff(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID) -> list[dict[str, object]]:
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        rows = session.execute(select(User, Membership, EstablishmentMembership, RoleRecord.code).join(Membership, and_(Membership.user_id == User.id, Membership.tenant_id == establishment.tenant_id)).join(EstablishmentMembership, and_(EstablishmentMembership.membership_id == Membership.id, EstablishmentMembership.establishment_id == establishment.id, EstablishmentMembership.tenant_id == establishment.tenant_id)).join(MembershipRole, and_(MembershipRole.membership_id == Membership.id, MembershipRole.tenant_id == establishment.tenant_id)).join(RoleRecord, RoleRecord.id == MembershipRole.role_id).where(EstablishmentMembership.is_active.is_(True), Membership.is_active.is_(True), RoleRecord.code.in_(_STAFF_ROLES)).order_by(User.display_name)).all()
        return [{"user_id": str(user.id), "email": user.email, "display_name": user.display_name, "role": role_code, "is_active": membership.is_active and link.is_active and user.is_active} for user, membership, link, role_code in rows]
    return _run_admin(session, principal, operation)


def create_staff(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, email: str, role: str) -> dict[str, object]:
    if role not in _STAFF_ROLES:
        raise AdminInvalid("El perfil solicitado no es operativo ni está permitido.")
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        set_rls_context(
            session, user_id=principal.user.id, tenant_id=establishment.tenant_id,
            establishment_id=establishment.id, session_token_hash=principal.session.token_hash,
            lookup_email=email.lower(),
        )
        user = session.scalar(select(User).where(User.email == email.lower()))
        set_rls_context(
            session, user_id=principal.user.id, tenant_id=establishment.tenant_id,
            establishment_id=establishment.id, session_token_hash=principal.session.token_hash,
        )
        if user is None:
            raise AdminNotFound("La cuenta debe registrarse primero como estudiante; no se admite crear credenciales sin un flujo de invitación.")
        membership = session.scalar(
            select(Membership).where(
                Membership.tenant_id == establishment.tenant_id,
                Membership.user_id == user.id,
                Membership.establishment_id == establishment.id,
                Membership.role == role,
            )
        )
        if membership is None:
            membership = Membership(id=uuid4(), tenant_id=establishment.tenant_id, user_id=user.id, establishment_id=establishment.id, role=role, is_active=True)
            session.add(membership)
            session.flush()
        role_record = session.scalar(select(RoleRecord).where(RoleRecord.code == role))
        if role_record is None:
            raise AdminInvalid("El rol operativo no está configurado.")
        existing = session.scalar(select(MembershipRole).where(MembershipRole.membership_id == membership.id, MembershipRole.role_id == role_record.id))
        if existing is None:
            session.add(MembershipRole(id=uuid4(), membership_id=membership.id, tenant_id=establishment.tenant_id, user_id=user.id, role_id=role_record.id))
        link = session.scalar(select(EstablishmentMembership).where(EstablishmentMembership.membership_id == membership.id, EstablishmentMembership.establishment_id == establishment.id))
        if link is None:
            link = EstablishmentMembership(id=uuid4(), tenant_id=establishment.tenant_id, user_id=user.id, membership_id=membership.id, establishment_id=establishment.id, is_active=True)
            session.add(link)
        else:
            link.is_active = True
        membership.is_active = True
        _mark_changed(session, principal=principal, establishment=establishment, action="staff.assigned", entity_type="user_membership", entity_id=membership.id, details={"staff_user_id": str(user.id), "role": role})
        return {"user_id": str(user.id), "email": user.email, "display_name": user.display_name, "role": role, "is_active": True}
    return _run_admin(session, principal, operation)


def deactivate_staff(session: Session, principal: AuthenticatedPrincipal, establishment_id: UUID, user_id: UUID) -> dict[str, object]:
    def operation():
        establishment = _get_target_establishment(session, principal, establishment_id)
        memberships = session.scalars(
            select(Membership).where(
                Membership.user_id == user_id,
                Membership.tenant_id == establishment.tenant_id,
                Membership.establishment_id == establishment.id,
                Membership.role.in_(_STAFF_ROLES),
            )
        ).all()
        if not memberships:
            raise AdminNotFound("No existe una pertenencia operativa de este usuario en el concesionario.")
        membership_ids = [membership.id for membership in memberships]
        links = session.scalars(
            select(EstablishmentMembership).where(
                EstablishmentMembership.membership_id.in_(membership_ids),
                EstablishmentMembership.establishment_id == establishment.id,
                EstablishmentMembership.tenant_id == establishment.tenant_id,
            )
        ).all()
        if not links:
            raise AdminNotFound("El usuario no está vinculado a este establecimiento.")
        for link in links:
            link.is_active = False
        for membership in memberships:
            membership.is_active = False
            _mark_changed(session, principal=principal, establishment=establishment, action="staff.deactivated", entity_type="user_membership", entity_id=membership.id, details={"staff_user_id": str(user_id), "establishment_id": str(establishment.id)})
        return {"user_id": str(user_id), "is_active": False}
    return _run_admin(session, principal, operation)
