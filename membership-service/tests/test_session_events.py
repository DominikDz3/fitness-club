"""LAB5 - Membership Service jako konsument zdarzenia PersonalSessionBooked (broker w pamięci)."""

from fastapi.testclient import TestClient

from app.main import QUEUE_NAME, ROUTING_KEY, create_app
from app.messaging import InMemoryEventBroker
from tests.conftest import CACHE_PREFIX, TODAY, FakeEurekaClient, MemoryRedis
import sqlite3

def session_booked(event_id="evt-000000000001", membership_id="M-001", **extra):
    """Zdarzenie w formacie publikowanym przez Trainer Service."""
    return {"event_id": event_id, "event_type": "PersonalSessionBooked", "session_id": "S-010",
            "trainer_id": "T-001", "membership_id": membership_id,
            "starts_at": "2026-11-16T10:00:00", "ends_at": "2026-11-16T11:00:00",
            "occurred_at": "2026-11-15T09:00:00+00:00", **extra}


def key(membership_id):
    return f"{CACHE_PREFIX}:membership:{membership_id}"


def test_queue_is_bound_at_startup(client, broker):
    # publikacja przed uruchomieniem konsumpcji trafia do kolejki Membership
    broker.publish(ROUTING_KEY, session_booked())
    assert len(broker._queues[QUEUE_NAME]) == 1


def test_consume_applies_event_and_invalidates_cache(client, broker, fake_redis):
    assert client.get("/memberships/M-001").headers["X-Cache"] == "MISS"
    assert client.get("/memberships/M-001").json()["sessions_booked"] == 0   # HIT, wartość w cache

    broker.publish(ROUTING_KEY, session_booked())
    r = client.post("/memberships/consume-events")
    assert r.status_code == 200
    assert r.json() == {"queue": QUEUE_NAME, "consumed_messages": 1, "unique_events_processed": 1}
    assert key("M-001") not in fake_redis.values        # klucz unieważniony po zapisie w bazie

    after = client.get("/memberships/M-001")
    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["sessions_booked"] == 1
    assert client.get("/memberships/M-001").headers["X-Cache"] == "HIT"


def test_duplicate_event_id_is_applied_once(client, broker):
    broker.publish(ROUTING_KEY, session_booked())
    broker.publish(ROUTING_KEY, session_booked())        # ponowne dostarczenie (at-least-once)

    r = client.post("/memberships/consume-events")
    assert r.json()["consumed_messages"] == 2            # obie wiadomości pobrane i potwierdzone
    assert r.json()["unique_events_processed"] == 1
    assert client.get("/memberships/M-001").json()["sessions_booked"] == 1
    assert len(broker._queues[QUEUE_NAME]) == 0


def test_unknown_fields_are_ignored(client, broker):
    # tolerant reader: nowe pola producenta nie psują konsumenta
    broker.publish(ROUTING_KEY, session_booked(room="Sala 2", schema_version=2))
    assert client.post("/memberships/consume-events").json()["unique_events_processed"] == 1
    assert client.get("/memberships/M-001").json()["sessions_booked"] == 1


def test_invalid_events_are_acknowledged_without_change(client, broker):
    broker.publish(ROUTING_KEY, {"event_type": "PersonalSessionBooked", "membership_id": "M-001"})  # bez event_id
    broker.publish(ROUTING_KEY, session_booked(event_id="evt-unknown", membership_id="M-999"))

    r = client.post("/memberships/consume-events")
    assert r.json()["consumed_messages"] == 2            # nie blokują kolejki
    assert r.json()["unique_events_processed"] == 0
    assert client.get("/memberships/M-001").json()["sessions_booked"] == 0
    assert len(broker._queues[QUEUE_NAME]) == 0


def test_broker_down_returns_503_and_keeps_state(client, broker):
    broker.publish(ROUTING_KEY, session_booked())
    broker.down = True

    r = client.post("/memberships/consume-events")
    assert r.status_code == 503
    assert r.json() == {"detail": "RabbitMQ broker is unavailable"}
    assert client.get("/memberships/M-001").json()["sessions_booked"] == 0

    broker.down = False                                  # po powrocie brokera wiadomość nadal czeka
    assert client.post("/memberships/consume-events").json()["consumed_messages"] == 1
    assert client.get("/memberships/M-001").json()["sessions_booked"] == 1


def test_processing_error_returns_500_and_message_stays_in_queue(client, broker, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(client.app.state.repository, "apply_session_booked", broken)
    broker.publish(ROUTING_KEY, session_booked())

    r = client.post("/memberships/consume-events")
    assert r.status_code == 500
    assert len(broker._queues[QUEUE_NAME]) == 1          # NACK z requeue - wiadomość wraca do kolejki


def test_processed_event_ids_survive_restart(db_url):
    broker = InMemoryEventBroker()

    def app():
        return create_app(database_url=db_url, redis_client=MemoryRedis(), eureka_client=FakeEurekaClient(),
                          today=lambda: TODAY, event_broker=broker)

    with TestClient(app()) as first:
        broker.publish(ROUTING_KEY, session_booked())
        first.post("/memberships/consume-events")

    with TestClient(app()) as second:                    # ten sam event_id po restarcie usługi
        broker.publish(ROUTING_KEY, session_booked())
        r = second.post("/memberships/consume-events")
        assert r.json() == {"queue": QUEUE_NAME, "consumed_messages": 1, "unique_events_processed": 1}
        assert second.get("/memberships/M-001").json()["sessions_booked"] == 1


def test_database_from_lab4_gets_new_column(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE memberships (id VARCHAR(16) PRIMARY KEY, member_id VARCHAR(50), type VARCHAR(20), "
                   "valid_from DATE, valid_to DATE, status VARCHAR(20), suspended_until DATE)")
        db.execute("INSERT INTO memberships VALUES ('M-001', 'U-100', 'open', '2026-10-01', '2026-12-31', 'active', NULL)")

    app = create_app(database_url=f"sqlite:///{path.as_posix()}", redis_client=MemoryRedis(),
                     eureka_client=FakeEurekaClient(), today=lambda: TODAY, event_broker=InMemoryEventBroker())
    with TestClient(app) as client:
        assert client.get("/memberships/M-001").json()["sessions_booked"] == 0