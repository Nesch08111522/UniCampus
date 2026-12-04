from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from unifood.persistence.database import set_rls_context
from unifood.persistence.models import (
    Batch,
    BatchProduct,
    CampusSite,
    Establishment,
    Product,
    Tenant,
)

DEMO_NAMESPACE = UUID("a5510211-a579-4eb3-ae4d-c75b3260b17d")
LIMA = ZoneInfo("America/Lima")


@dataclass(frozen=True)
class DemoSeedResult:
    tenant_id: UUID
    site_id: UUID
    establishment_id: UUID
    batch_id: UUID
    product_ids: tuple[UUID, ...]


_DEMO_PRODUCTS = (
    ("Empanada de pollo", "Opción de demostración; confirma ingredientes y alérgenos con el local.", 900),
    ("Sándwich de palta", "Opción de demostración; confirma ingredientes y alérgenos con el local.", 1250),
    ("Jugo de naranja", "Opción de demostración; confirma ingredientes y alérgenos con el local.", 700),
)


def _demo_id(name: str) -> UUID:
    return uuid5(DEMO_NAMESPACE, name)


def seed_demo_catalog(
    session: Session, *, now: datetime | None = None
) -> DemoSeedResult:
    """Create a local-only sample tenant/catalog once, without resetting edited stock."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("La fecha de inicialización debe incluir zona horaria.")
    local_now = current.astimezone(LIMA)
    date_key = local_now.date().isoformat()

    tenant_id = _demo_id("tenant")
    site_id = _demo_id("campus-site")
    establishment_id = _demo_id("establishment")
    batch_id = _demo_id(f"batch:{date_key}")
    product_ids = tuple(_demo_id(f"product:{index}") for index in range(len(_DEMO_PRODUCTS)))

    with session.begin():
        set_rls_context(session)

        if session.get(Tenant, tenant_id) is None:
            session.add(Tenant(id=tenant_id, name="Concesionario de demostración", status="active"))
        if session.get(CampusSite, site_id) is None:
            session.add(CampusSite(id=site_id, code="DEMO-LOCAL", name="Campus de demostración", is_active=True))
        session.flush()

        if session.get(Establishment, establishment_id) is None:
            session.add(
                Establishment(
                    id=establishment_id,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    slug="comedor-demo",
                    name="Comedor de demostración",
                    is_active=True,
                )
            )
        session.flush()

        if session.get(Batch, batch_id) is None:
            starts_at = datetime.combine(local_now.date(), time.min, tzinfo=LIMA)
            ends_at = datetime.combine(local_now.date(), time(23, 59, 59), tzinfo=LIMA)
            if ends_at <= local_now:
                ends_at = local_now + timedelta(minutes=1)
            session.add(
                Batch(
                    id=batch_id,
                    tenant_id=tenant_id,
                    establishment_id=establishment_id,
                    name=f"Tanda demo {date_key}",
                    starts_at=starts_at,
                    ends_at=ends_at,
                    is_active=True,
                )
            )
        session.flush()

        for product_id, (name, description, price_cents) in zip(product_ids, _DEMO_PRODUCTS, strict=True):
            if session.get(Product, product_id) is None:
                session.add(
                    Product(
                        id=product_id,
                        tenant_id=tenant_id,
                        establishment_id=establishment_id,
                        name=name,
                        description=description,
                        price_cents=price_cents,
                        is_active=True,
                    )
                )
        session.flush()

        for product_id in product_ids:
            batch_product = session.scalar(
                select(BatchProduct).where(
                    BatchProduct.tenant_id == tenant_id,
                    BatchProduct.batch_id == batch_id,
                    BatchProduct.product_id == product_id,
                )
            )
            if batch_product is None:
                session.add(
                    BatchProduct(
                        tenant_id=tenant_id,
                        batch_id=batch_id,
                        product_id=product_id,
                        available_quantity=30,
                    )
                )

    return DemoSeedResult(
        tenant_id=tenant_id,
        site_id=site_id,
        establishment_id=establishment_id,
        batch_id=batch_id,
        product_ids=product_ids,
    )


def main() -> None:
    from unifood.persistence.database import SessionLocal

    with SessionLocal() as session:
        result = seed_demo_catalog(session)
    print(
        "Catálogo de demostración listo "
        f"(sede={result.site_id}, local={result.establishment_id}, "
        f"productos={len(result.product_ids)})."
    )


if __name__ == "__main__":
    main()
