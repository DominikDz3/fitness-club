from urllib.error import URLError

from fastapi.testclient import TestClient

from app.main import EVENT_TYPE, ROUTING_KEY, create_app
from app.messaging import InMemoryEventBroker
from tests.conftest import FakeEurekaClient, MemoryRedis

QUEUE = "membership.session-events"   # kolejka konsumenta (Membership Service)


def session(start, end, membership="M-001"):
    return {"trainer_id": "T-001", "membership_id": membership,
            "starts_at": f"2026-11-16T{start}:00", "ends_at": f"2026-11-16T{end}:00"}


def test_booking_publishes_event_after_commit(client, broker):
    broker.bind_queue(QUEUE, ROUTING_KEY)
    r = client.post("/sessions", json=session("10:00", "11:00"))
    assert r.status_code == 201

    assert len(broker.published) == 1
    routing_key, event = broker.published[0]
    assert routing_key == ROUTING_KEY
    assert event["event_type"] == EVENT_TYPE
    assert event["event_id"].startswith("evt-")
    assert r.headers["X-Event-Id"] == event["event_id"]
    assert {k: event[k] for k in ("session_id", "trainer_id", "membership_id", "starts_at", "ends_at")} == {
        "session_id": "S-002", "trainer_id": "T-001", "membership_id": "M-001",
        "starts_at": "2026-11-16T10:00:00", "ends_at": "2026-11-16T11:00:00"}
    assert event["occurred_at"].endswith("+00:00")       # ISO 8601 UTC
    assert len(broker._queues[QUEUE]) == 1               # wiadomość czeka na konsumenta

    # zdarzenie opisuje to, co jest zapisane w bazie
    assert client.get("/sessions/S-002").json()["membership_id"] == "M-001"


def test_each_booking_has_its_own_event_id(client, broker):
    client.post("/sessions", json=session("10:00", "11:00"))
    client.post("/sessions", json=session("11:00", "12:00"))
    assert len({event["event_id"] for _, event in broker.published}) == 2


def test_rejected_operations_publish_nothing(client, broker):
    assert client.post("/sessions", json=session("11:30", "12:30")).status_code == 409        # poza dostępnością
    assert client.post("/sessions", json=session("09:30", "10:30")).status_code == 409        # kolizja z S-001
    assert client.post("/sessions", json=session("10:00", "10:15")).status_code == 422        # za krótka
    assert client.post("/sessions", json=session("10:00", "11:00", "M-002")).status_code == 409  # karnet nieaktywny
    assert client.post("/sessions", json=session("10:00", "11:00", "M-999")).status_code == 404  # brak karnetu
    assert broker.published == []


def test_membership_service_down_publishes_nothing(db_url, broker):
    app = create_app(database_url=db_url, redis_client=MemoryRedis(),
                     eureka_client=FakeEurekaClient(error=URLError("connection refused")), event_broker=broker)
    with TestClient(app) as client:
        assert client.post("/sessions", json=session("10:00", "11:00")).status_code == 503
    assert broker.published == []


def test_broker_down_returns_503_and_session_is_not_kept(client, broker):
    broker.down = True
    r = client.post("/sessions", json=session("10:00", "11:00"))
    assert r.status_code == 503
    assert r.json() == {"detail": "RabbitMQ broker is unavailable"}
    assert [s["id"] for s in client.get("/sessions").json()] == ["S-001"]   # kompensacja usunęła zapis

    broker.down = False                                   # termin jest wolny, można powtórzyć
    retry = client.post("/sessions", json=session("10:00", "11:00"))
    assert retry.status_code == 201
    assert len(broker.published) == 1


def test_other_endpoints_do_not_publish(client, broker):
    client.post("/trainers/T-001/availability", json={"starts_at": "2026-11-17T08:00:00",
                                                       "ends_at": "2026-11-17T12:00:00"})
    client.patch("/sessions/S-001/cancel")
    assert broker.published == []