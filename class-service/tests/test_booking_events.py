"""LAB5 - Class Service jako konsument zdarzenia BookingCreated (broker w pamięci)."""

import sqlite3

from fastapi.testclient import TestClient

from app.main import QUEUE_NAME, ROUTING_KEY, create_app
from app.messaging import InMemoryEventBroker
from tests.conftest import CACHE_PREFIX, FakeEurekaClient, MemoryRedis


def booking_created(event_id="evt-000000000001", class_id="C-001", **extra):
    return {"event_id": event_id, "event_type": "BookingCreated", "booking_id": "B-010",
            "class_id": class_id, "membership_id": "M-001", "status": "confirmed",
            "occurred_at": "2026-11-15T09:00:00+00:00", **extra}


def key(class_id):
    return f"{CACHE_PREFIX}:class:{class_id}"


def test_queue_is_bound_at_startup(client, broker):
    broker.publish(ROUTING_KEY, booking_created())
    assert len(broker._queues[QUEUE_NAME]) == 1


def test_consume_applies_event_and_invalidates_cache(client, broker, fake_redis):
    assert client.get("/classes/C-001").headers["X-Cache"] == "MISS"
    assert client.get("/classes/C-001").json()["bookings_count"] == 0   # HIT, wartość w cache

    broker.publish(ROUTING_KEY, booking_created())
    r = client.post("/classes/consume-events")
    assert r.status_code == 200
    assert r.json() == {"queue": QUEUE_NAME, "consumed_messages": 1, "unique_events_processed": 1}
    assert key("C-001") not in fake_redis.values

    after = client.get("/classes/C-001")
    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["bookings_count"] == 1
    assert client.get("/classes/C-001").headers["X-Cache"] == "HIT"


def test_duplicate_event_id_is_applied_once(client, broker):
    broker.publish(ROUTING_KEY, booking_created())
    broker.publish(ROUTING_KEY, booking_created())        # ponowne dostarczenie (at-least-once)

    r = client.post("/classes/consume-events")
    assert r.json()["consumed_messages"] == 2
    assert r.json()["unique_events_processed"] == 1
    assert client.get("/classes/C-001").json()["bookings_count"] == 1
    assert len(broker._queues[QUEUE_NAME]) == 0


def test_unknown_fields_are_ignored(client, broker):
    broker.publish(ROUTING_KEY, booking_created(channel="mobile", schema_version=2))
    assert client.post("/classes/consume-events").json()["unique_events_processed"] == 1
    assert client.get("/classes/C-001").json()["bookings_count"] == 1


def test_invalid_events_are_acknowledged_without_change(client, broker):
    broker.publish(ROUTING_KEY, {"event_type": "BookingCreated", "class_id": "C-001"})
    broker.publish(ROUTING_KEY, booking_created(event_id="evt-unknown", class_id="C-999"))

    r = client.post("/classes/consume-events")
    assert r.json()["consumed_messages"] == 2
    assert r.json()["unique_events_processed"] == 0
    assert client.get("/classes/C-001").json()["bookings_count"] == 0
    assert len(broker._queues[QUEUE_NAME]) == 0


def test_broker_down_returns_503_and_keeps_state(client, broker):
    broker.publish(ROUTING_KEY, booking_created())
    broker.down = True

    r = client.post("/classes/consume-events")
    assert r.status_code == 503
    assert r.json() == {"detail": "RabbitMQ broker is unavailable"}
    assert client.get("/classes/C-001").json()["bookings_count"] == 0

    broker.down = False
    assert client.post("/classes/consume-events").json()["consumed_messages"] == 1
    assert client.get("/classes/C-001").json()["bookings_count"] == 1


def test_processing_error_returns_500_and_message_stays_in_queue(client, broker, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(client.app.state.repository, "apply_booking_created", broken)
    broker.publish(ROUTING_KEY, booking_created())

    r = client.post("/classes/consume-events")
    assert r.status_code == 500
    assert len(broker._queues[QUEUE_NAME]) == 1


def test_processed_event_ids_survive_restart(db_url):
    broker = InMemoryEventBroker()

    def app():
        return create_app(database_url=db_url, redis_client=MemoryRedis(), eureka_client=FakeEurekaClient(),
                          event_broker=broker)

    with TestClient(app()) as first:
        broker.publish(ROUTING_KEY, booking_created())
        first.post("/classes/consume-events")

    with TestClient(app()) as second:
        broker.publish(ROUTING_KEY, booking_created())
        r = second.post("/classes/consume-events")
        assert r.json() == {"queue": QUEUE_NAME, "consumed_messages": 1, "unique_events_processed": 1}
        assert second.get("/classes/C-001").json()["bookings_count"] == 1


def test_database_from_lab4_gets_new_column(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE group_classes (id VARCHAR(16) PRIMARY KEY, name VARCHAR(100), "
                   "trainer_id VARCHAR(16), starts_at DATETIME, ends_at DATETIME, capacity INTEGER, "
                   "status VARCHAR(20))")
        db.execute("INSERT INTO group_classes VALUES ('C-001', 'Trening obwodowy', 'T-001', "
                   "'2026-11-20 18:00:00.000000', '2026-11-20 19:00:00.000000', 12, 'scheduled')")

    app = create_app(database_url=f"sqlite:///{path.as_posix()}", redis_client=MemoryRedis(),
                     eureka_client=FakeEurekaClient(), event_broker=InMemoryEventBroker())
    with TestClient(app) as client:
        assert client.get("/classes/C-001").json()["bookings_count"] == 0
