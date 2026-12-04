from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from unifood.persistence.models import Base, BatchProduct, CampusSite, Establishment, Product, Tenant
from unifood.processor.demo_seed import seed_demo_catalog


def test_demo_catalog_is_idempotent_and_preserves_existing_stock() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=ZoneInfo("America/Lima"))

    with Session(engine, expire_on_commit=False) as session:
        first = seed_demo_catalog(session, now=now)
        initial_stock = session.scalar(
            select(BatchProduct).where(
                BatchProduct.tenant_id == first.tenant_id,
                BatchProduct.batch_id == first.batch_id,
                BatchProduct.product_id == first.product_ids[0],
            )
        )
        assert initial_stock is not None
        initial_stock.available_quantity = 4
        session.commit()

        second = seed_demo_catalog(session, now=now)

        assert second == first
        assert session.scalar(select(func.count()).select_from(Tenant)) == 1
        assert session.scalar(select(func.count()).select_from(CampusSite)) == 1
        assert session.scalar(select(func.count()).select_from(Establishment)) == 1
        assert session.scalar(select(func.count()).select_from(Product)) == 3
        unchanged_stock = session.scalar(
            select(BatchProduct.available_quantity).where(
                BatchProduct.tenant_id == first.tenant_id,
                BatchProduct.batch_id == first.batch_id,
                BatchProduct.product_id == first.product_ids[0],
            )
        )
        assert unchanged_stock == 4

    engine.dispose()
