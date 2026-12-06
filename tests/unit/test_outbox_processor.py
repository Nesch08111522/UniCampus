from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from unifood.persistence.models import Base, OutboxEvent, Tenant
from unifood.processor.outbox_processor import OutboxDispatcher, process_outbox_batch


def test_outbox_dispatches_and_persists_success() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    tenant_id, event_id = uuid4(), uuid4()
    with sessions.begin() as session:
        session.add(Tenant(id=tenant_id, name="Prueba"))
        session.add(OutboxEvent(id=event_id, tenant_id=tenant_id, event_type="test.event", payload={"value": 1}))
    calls = []
    dispatcher = OutboxDispatcher()
    dispatcher.register("test.event", lambda *args: calls.append(args))
    assert process_outbox_batch(sessions, dispatcher) == (1, 0)
    with sessions() as session:
        event = session.get(OutboxEvent, event_id)
        assert event is not None and event.processed_at is not None and event.attempts == 1
    assert calls == [(event_id, "test.event", {"value": 1})]
    assert process_outbox_batch(sessions, dispatcher) == (0, 0)
