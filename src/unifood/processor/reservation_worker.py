from __future__ import annotations

import argparse
import logging
import os
import time
from datetime import UTC, datetime
from typing import Sequence

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from unifood.persistence.models import Order, Reservation
from unifood.processor.order_service import expire_due_reservations

logger = logging.getLogger("unifood.reservation_worker")


def run_expiration_cycle(
    session_factory: sessionmaker[Session],
    *,
    batch_size: int = 100,
    now: datetime | None = None,
) -> int:
    """Run one committed expiration batch, safely callable by multiple workers."""
    if not 1 <= batch_size <= 1000:
        raise ValueError("El tamaño del lote debe estar entre 1 y 1000.")

    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)
    else:
        current_time = current_time.astimezone(UTC)

    with session_factory() as session, session.begin():
        dialect = session.bind.dialect.name if session.bind is not None else None
        if dialect == "postgresql":
            count = session.scalar(
                text("SELECT public.unifood_expire_all_due_reservations(:batch_size)"),
                {"batch_size": batch_size},
            )
            return int(count or 0)

        if dialect == "sqlite":
            due_tenants = session.scalars(
                select(Reservation.tenant_id)
                .join(
                    Order,
                    (Order.tenant_id == Reservation.tenant_id)
                    & (Order.id == Reservation.order_id),
                )
                .where(
                    Reservation.status == "active",
                    Reservation.expires_at <= current_time,
                    Order.status == "pending_payment",
                    Order.payment_status == "pending",
                )
                .distinct()
                .order_by(Reservation.tenant_id)
            ).all()
            expired = 0
            for tenant_id in due_tenants:
                expired += expire_due_reservations(
                    session,
                    tenant_id=tenant_id,
                    now=current_time,
                    batch_size=batch_size,
                )
            return expired

        raise RuntimeError("El worker de reservas requiere PostgreSQL; SQLite solo se admite en pruebas.")


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("debe ser un entero") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("debe ser mayor que cero")
    return parsed


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Expira reservas vencidas de UniFood Campus.")
    parser.add_argument(
        "--interval-seconds",
        type=float,
        default=float(os.getenv("UNIFOOD_RESERVATION_WORKER_INTERVAL_SECONDS", "5")),
    )
    parser.add_argument(
        "--batch-size",
        type=_positive_int,
        default=_positive_int(os.getenv("UNIFOOD_RESERVATION_WORKER_BATCH_SIZE", "100")),
    )
    args = parser.parse_args(argv)
    if args.interval_seconds <= 0:
        parser.error("--interval-seconds debe ser mayor que cero")

    from unifood.persistence.database import SessionLocal

    logging.basicConfig(
        level=os.getenv("UNIFOOD_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger.info("Worker de expiración iniciado; intervalo=%ss lote=%s", args.interval_seconds, args.batch_size)
    while True:
        try:
            expired = run_expiration_cycle(SessionLocal, batch_size=args.batch_size)
            if expired:
                logger.info("Reservas expiradas en el lote: %s", expired)
        except Exception:
            logger.exception("Falló un ciclo de expiración; se reintentará en el próximo intervalo.")
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    main()
