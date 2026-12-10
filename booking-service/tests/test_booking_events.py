"""LAB5 - Booking Service jako producent zdarzenia BookingCreated (broker w pamięci)."""

from urllib.error import URLError

from fastapi.testclient import TestClient

from app.main import EVENT_TYPE, ROUTING_KEY, create_app
from tests.conftest import NOW, FakeEurekaClient, MemoryRedis

QUEUE = "class.booking-events"


def booking(class_id="C-003", membership_id="M-001"):
    return {"class_id": class_id, "membership_id": membership_id}


def test_booking_publishes_event_after_commit(client, broker):
    broker.bind_queue(QUEUE, ROUTING_KEY)
    r = client.post("/bookings", json=booking())
    assert r.status_code == 201

    assert len(broker.published) == 1
    routing_key, event = broker.published[0]
    assert routing_key == ROUTING_KEY
    assert event["event_type"] == EVENT_TYPE
    assert event["event_id"].startswith("evt-")
    assert r.headers["X-Event-Id"] == event["event_id"]
    assert {k: event[k] for k in ("booking_id", "class_id", "membership_id", "status")} == {
        "booking_id": "B-005", "class_id": "C-003", "membership_id": "M-001", "status": "confirmed"}
    assert event["occurred_at"].endswith("+00:00")
    assert len(broker._queues[QUEUE]) == 1               # wiadomość czeka na konsumenta

    # zdarzenie opisuje to, co jest zapisane w bazie
    assert client.get("/bookings/B-005").json()["status"] == "confirmed"


def test_waitlisted_booking_publishes_its_status(client, broker):
    client.post("/bookings", json=booking("C-004", "M-001"))
    client.post("/bookings", json=booking("C-004", "M-002"))
    assert [event["status"] for _, event in broker.published] == ["confirmed", "waitlisted"]
    assert len({event["event_id"] for _, event in broker.published}) == 2   # każde zdarzenie ma własne event_id


def test_rejected_operations_publish_nothing(client, broker):
    assert client.post("/bookings", json=booking("X-1")).status_code == 422                # walidacja
    assert client.post("/bookings", json=booking("C-999")).status_code == 404              # brak zajęć
    assert client.post("/bookings", json=booking("C-009")).status_code == 409              # zajęcia odwołane
    assert client.post("/bookings", json=booking(membership_id="M-011")).status_code == 409  # gym_only
    assert client.post("/bookings", json=booking("C-001", "M-001")).status_code == 409     # duplikat (B-001)
    assert broker.published == []


def test_class_service_down_publishes_nothing(db_url, broker):
    app = create_app(database_url=db_url, redis_client=MemoryRedis(), now=lambda: NOW,
                     eureka_client=FakeEurekaClient(errors={"CLASS-SERVICE": URLError("connection refused")}),
                     event_broker=broker)
    with TestClient(app) as client:
        assert client.post("/bookings", json=booking()).status_code == 503
    assert broker.published == []


def test_broker_down_returns_503_and_booking_is_not_kept(client, broker):
    before = [b["id"] for b in client.get("/bookings").json()]
    broker.down = True
    r = client.post("/bookings", json=booking())
    assert r.status_code == 503
    assert r.json() == {"detail": "RabbitMQ broker is unavailable"}
    assert [b["id"] for b in client.get("/bookings").json()] == before

    broker.down = False
    retry = client.post("/bookings", json=booking())
    assert retry.status_code == 201
    assert len(broker.published) == 1


def test_other_endpoints_do_not_publish(client, broker):
    client.patch("/bookings/B-001/cancel")
    client.patch("/bookings/B-002/attend")
    client.get("/bookings/B-003")
    assert broker.published == []
