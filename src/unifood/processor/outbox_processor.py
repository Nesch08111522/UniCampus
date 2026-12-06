from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from unifood.persistence.models import OutboxEvent

logger = logging.getLogger("unifood.outbox")

EventHandler = Callable[[UUID, str, dict[str, Any]], None]


class OutboxDispatchError(RuntimeError):
    """Raised when an event cannot be delivered to its registered handler."""


class OutboxDispatcher:
    """Registry of idempotent event handlers.

    Handlers receive the event ID and must treat it as an idempotency key. The
    worker uses at-least-once delivery: a process crash after dispatch and
    before ``processed_at`` can cause one replay, never silent loss.
    """

    def __init__(self) -> None:
        self._handlers: dict[str, EventHandler] = {}

    def register(self, event_type: str, handler: EventHandler) -> None:
        if not event_type.strip():
            raise ValueError("El tipo de evento no puede estar vacío.")
        self._handlers[event_type] = handler

    def dispatch(self, event_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
        handler = self._handlers.get(event_type)
        if handler is None:
            raise OutboxDispatchError(f"No existe handler para {event_type}.")
        handler(event_id, event_type, payload)


def _claim_events(
    session_factory: sessionmaker[Session],
    *,
    batch_size: int,
    max_attempts: int,
) -> list[dict[str, Any]]:
    """Claim a batch and increment attempts in one short transaction."""
    with session_factory() as session, session.begin():
        statement = (
            select(OutboxEvent)
            .where(
                OutboxEvent.processed_at.is_(None),
                OutboxEvent.attempts < max_attempts,
            )
            .order_by(OutboxEvent.created_at, OutboxEvent.id)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        events = session.scalars(statement).all()
        claimed: list[dict[str, Any]] = []
        for event in events:
            event.attempts += 1
            claimed.append(
                {
                    "id": event.id,
                    "event_type": event.event_type,
                    "payload": dict(event.payload),
                    "attempts": event.attempts,
                }
            )
        return claimed


def _finish_event(
    session_factory: sessionmaker[Session],
    event_id: UUID,
    *,
    processed: bool,
    error: str | None = None,
) -> None:
    with session_factory() as session, session.begin():
        event = session.get(OutboxEvent, event_id, with_for_update=True)
        if event is None or event.processed_at is not None:
            return
        if processed:
            event.processed_at = datetime.now(UTC)
            event.last_error = None
        else:
            event.last_error = (error or "Error desconocido")[:500]


def process_outbox_batch(
    session_factory: sessionmaker[Session],
    dispatcher: OutboxDispatcher,
    *,
    batch_size: int = 100,
    max_attempts: int = 8,
) -> tuple[int, int]:
    """Dispatch one batch and return ``(processed, failed)``.

    Events that fail remain pending with ``last_error`` and their incremented
    attempt count. They are retried until ``max_attempts`` and then remain
    visible as failed events for operational reconciliation.
    """
    if not 1 <= batch_size <= 1000:
        raise ValueError("El tamaño del lote debe estar entre 1 y 1000.")
    if not 1 <= max_attempts <= 100:
        raise ValueError("El máximo de intentos debe estar entre 1 y 100.")

    claimed = _claim_events(session_factory, batch_size=batch_size, max_attempts=max_attempts)
    processed = 0
    failed = 0
    for item in claimed:
        event_id = item["id"]
        try:
            dispatcher.dispatch(event_id, item["event_type"], item["payload"])
        except Exception as exc:  # noqa: BLE001 - persist the failure and continue the batch
            failed += 1
            logger.exception("Falló Outbox event_id=%s intento=%s", event_id, item["attempts"])
            _finish_event(session_factory, event_id, processed=False, error=str(exc))
        else:
            processed += 1
            _finish_event(session_factory, event_id, processed=True)
    return processed, failed
