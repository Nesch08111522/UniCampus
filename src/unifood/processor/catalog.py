from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from unifood.persistence.models import (
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    ProductCategory,
    Product,
)


def list_active_sites(session: Session) -> list[dict[str, str]]:
    rows = session.scalars(
        select(CampusSite).where(CampusSite.is_active.is_(True)).order_by(CampusSite.name)
    ).all()
    return [{"id": str(row.id), "code": row.code, "name": row.name} for row in rows]


def list_active_establishments(
    session: Session, *, site_id: UUID | None = None
) -> list[dict[str, str]]:
    statement = select(Establishment).where(Establishment.is_active.is_(True))
    if site_id is not None:
        statement = statement.where(Establishment.site_id == site_id)
    rows = session.scalars(statement.order_by(Establishment.name)).all()
    return [
        {
            "id": str(row.id),
            "site_id": str(row.site_id),
            "name": row.name,
            "slug": row.slug,
        }
        for row in rows
    ]


def get_public_menu(session: Session, *, establishment_id: UUID) -> dict[str, object] | None:
    establishment = session.scalar(
        select(Establishment).where(
            Establishment.id == establishment_id,
            Establishment.is_active.is_(True),
        )
    )
    if establishment is None:
        return None

    now = datetime.now(UTC)
    statement = (
        select(Product, Batch, BatchProduct, ProductCategory)
        .join(
            BatchProduct,
            and_(
                BatchProduct.tenant_id == Product.tenant_id,
                BatchProduct.product_id == Product.id,
            ),
        )
        .join(
            Batch,
            and_(
                Batch.tenant_id == BatchProduct.tenant_id,
                Batch.id == BatchProduct.batch_id,
            ),
        )
        .outerjoin(
            ProductCategory,
            and_(
                ProductCategory.tenant_id == Product.tenant_id,
                ProductCategory.establishment_id == Product.establishment_id,
                ProductCategory.id == Product.category_id,
                ProductCategory.is_active.is_(True),
            ),
        )
        .where(
            Product.tenant_id == establishment.tenant_id,
            Product.establishment_id == establishment.id,
            Product.is_active.is_(True),
            Product.is_available.is_(True),
            Batch.establishment_id == establishment.id,
            Batch.is_active.is_(True),
            Batch.starts_at <= now,
            Batch.ends_at > now,
        )
        .order_by(Batch.starts_at, Product.name)
    )
    rows = session.execute(statement).all()
    return {
        "establishment": {
            "id": str(establishment.id),
            "name": establishment.name,
            "site_id": str(establishment.site_id),
            "description": establishment.description,
            "contact_email": establishment.contact_email,
            "phone": establishment.phone,
            "address": establishment.address,
            "opening_hours": establishment.opening_hours,
        },
        "items": [
            {
                "product_id": str(product.id),
                "name": product.name,
                "description": product.description,
                "price_cents": product.price_cents,
                "category_id": str(product.category_id) if product.category_id else None,
                "category_name": category.name if category else None,
                "photo_url": product.photo_url,
                "batch_id": str(batch.id),
                "batch_name": batch.name,
                "starts_at": batch.starts_at,
                "ends_at": batch.ends_at,
                "available_quantity": batch_product.available_quantity,
            }
            for product, batch, batch_product, category in rows
        ],
    }
