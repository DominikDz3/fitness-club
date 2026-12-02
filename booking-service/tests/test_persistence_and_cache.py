import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError
from sqlalchemy.exc import IntegrityError

from app.db_models import BookingRow
from app.main import create_app
from tests.conftest import CACHE_PREFIX, NOW, FakeEurekaClient, MemoryRedis

def key(booking_id):
    return f"{CACHE_PREFIX}:booking:{booking_id}"


def test_changes_survive_new_app_instance(db_url):
    with TestClient(create_app(database_url=db_url, redis_client=MemoryRedis(), now=lambda: NOW, eureka_client=FakeEurekaClient())) as first:
        assert first.post("/bookings", json={"class_id": "C-003", "membership_id": "M-001"}).status_code == 201
        assert first.patch("/bookings/B-001/cancel").status_code == 200

    with TestClient(create_app(database_url=db_url, redis_client=MemoryRedis(), now=lambda: NOW, eureka_client=FakeEurekaClient())) as second:
        r = second.get("/bookings/B-005")
        assert r.status_code == 200
        assert r.headers["X-Cache"] == "MISS"
        assert r.json()["class_id"] == "C-003"
        statuses = {b["id"]: b["status"] for b in second.get("/bookings").json()}
        assert statuses["B-001"] == "cancelled"
        assert statuses["B-002"] == "confirmed"  # awans z listy rezerwowej też przetrwał restart
        assert len(statuses) == 5  # seed() nie dodał danych drugi raz


def test_miss_then_hit_reads_database_once(client, fake_redis, monkeypatch):
    repository = client.app.state.repository
    reads = []
    original = repository.get_booking

    def counted(booking_id):
        reads.append(booking_id)
        return original(booking_id)

    monkeypatch.setattr(repository, "get_booking", counted)

    first = client.get("/bookings/B-001")
    assert first.headers["X-Cache"] == "MISS"
    assert fake_redis.expirations[key("B-001")] == 60

    second = client.get("/bookings/B-001")
    assert second.headers["X-Cache"] == "HIT"
    assert second.json() == first.json()
    assert reads == ["B-001"]


def test_missing_booking_is_not_cached(client, fake_redis):
    assert client.get("/bookings/B-999").status_code == 404
    assert key("B-999") not in fake_redis.values


def test_cancel_invalidates_cancelled_and_promoted_booking(client, fake_redis):
    # oba zapisy w cache: B-001 confirmed, B-002 waitlisted
    client.get("/bookings/B-001")
    client.get("/bookings/B-002")
    assert client.get("/bookings/B-002").headers["X-Cache"] == "HIT"

    assert client.patch("/bookings/B-001/cancel").status_code == 200
    assert key("B-001") not in fake_redis.values
    assert key("B-002") not in fake_redis.values  # awansowany zapis też musi zniknąć z cache

    promoted = client.get("/bookings/B-002")
    assert promoted.headers["X-Cache"] == "MISS"
    assert promoted.json()["status"] == "confirmed"


def test_attend_invalidates_cache(client, fake_redis):
    client.get("/bookings/B-001")
    assert client.patch("/bookings/B-001/attend").status_code == 200
    after = client.get("/bookings/B-001")
    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["status"] == "attended"


def test_redis_outage_does_not_block_read_or_write(client, fake_redis):
    fake_redis.down = True

    r = client.get("/bookings/B-001")
    assert r.status_code == 200
    assert r.headers["X-Cache"] == "BYPASS"
    assert client.patch("/bookings/B-001/cancel").status_code == 200
    assert client.post("/bookings", json={"class_id": "C-003", "membership_id": "M-002"}).status_code == 201

    fake_redis.down = False
    after = client.get("/bookings/B-002")
    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["status"] == "confirmed"


def test_cache_set_failure_returns_database_value_as_bypass(client, fake_redis, monkeypatch):
    def broken_set(key_, value, ex):
        raise ConnectionError("SET failed")

    monkeypatch.setattr(fake_redis, "set", broken_set)
    r = client.get("/bookings/B-001")
    assert r.status_code == 200
    assert r.headers["X-Cache"] == "BYPASS"
    assert r.json()["status"] == "confirmed"
    assert key("B-001") not in fake_redis.values


def test_failed_invalidation_can_leave_stale_value(client, fake_redis):
    client.get("/bookings/B-002")  # B-002 waitlisted trafia do cache
    fake_redis.down = True
    assert client.patch("/bookings/B-001/cancel").status_code == 200  # B-002 awansuje w bazie
    fake_redis.down = False

    stale = client.get("/bookings/B-002")
    assert stale.headers["X-Cache"] == "HIT"
    assert stale.json()["status"] == "waitlisted"
    assert client.app.state.repository.get_booking("B-002").status == "confirmed"


def test_rejected_operation_rolls_back(client):
    before = client.app.state.repository.list_bookings()
    assert client.patch("/bookings/B-004/cancel").status_code == 409  # B-004 już cancelled
    assert client.app.state.repository.list_bookings() == before


def test_database_rejects_second_active_booking(client):
    # Indeks częściowy chroni regułę "jeden aktywny zapis na zajęcia" także z pominięciem repozytorium
    # (np. dwa równoległe żądania, które oba minęły sprawdzenie w kodzie).
    sessions = client.app.state.repository.sessions
    with pytest.raises(IntegrityError) as exc:
        with sessions.begin() as db:
            db.add(BookingRow(id="B-900", class_id="C-001", membership_id="M-001",
                              status="waitlisted", created_at=NOW))
    assert "bookings.class_id" in str(exc.value.orig)

    with sessions.begin() as db:
        db.add(BookingRow(id="B-901", class_id="C-001", membership_id="M-001",
                          status="cancelled", created_at=NOW))