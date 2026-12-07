from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import FakeEurekaClient, MemoryRedis


def reservation(start, end, class_id="C-010"):
    return {"class_id": class_id,
            "starts_at": f"2026-11-16T{start}:00", "ends_at": f"2026-11-16T{end}:00"}


def session(start, end):
    return {"trainer_id": "T-001", "membership_id": "M-001",
            "starts_at": f"2026-11-16T{start}:00", "ends_at": f"2026-11-16T{end}:00"}


def test_reserve_then_read_schedule(client):
    r = client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00"))
    assert r.status_code == 201
    assert r.json() == {"class_id": "C-010", "trainer_id": "T-001",
                        "starts_at": "2026-11-16T17:00:00", "ends_at": "2026-11-16T18:00:00"}

    r = client.get("/trainers/T-001/schedule")
    assert r.status_code == 200
    assert [(e["kind"], e["id"]) for e in r.json()] == [("session", "S-001"), ("class", "C-010")]


def test_repeated_reservation_is_idempotent(client):
    assert client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00")).status_code == 201
    r = client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00"))
    assert r.status_code == 200
    assert r.json()["class_id"] == "C-010"
    assert len(client.get("/trainers/T-001/schedule").json()) == 2


def test_same_class_with_different_data_returns_409(client):
    client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00"))
    r = client.post("/trainers/T-001/reservations", json=reservation("18:00", "19:00"))
    assert r.status_code == 409
    assert r.json()["detail"] == "Class already has a different trainer reservation"
    assert [e["starts_at"] for e in client.get("/trainers/T-001/schedule").json()][-1] == "2026-11-16T17:00:00"


def test_reservation_colliding_with_session_returns_409_and_keeps_state(client):
    r = client.post("/trainers/T-001/reservations", json=reservation("09:30", "10:30"))
    assert r.status_code == 409
    assert r.json()["detail"] == "Trainer already has a session at this time"
    assert len(client.get("/trainers/T-001/schedule").json()) == 1


def test_session_colliding_with_class_returns_409_and_keeps_state(client):
    # reguła działa w obie strony: zajęcia grupowe blokują trening personalny
    client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00"))
    r = client.post("/sessions", json=session("17:30", "18:30"))
    assert r.status_code == 409
    assert r.json()["detail"] == "Trainer leads a group class at this time"
    assert len(client.get("/sessions").json()) == 1


def test_two_classes_cannot_overlap(client):
    client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00"))
    r = client.post("/trainers/T-001/reservations", json=reservation("17:30", "18:30", class_id="C-011"))
    assert r.status_code == 409
    assert r.json()["detail"] == "Trainer leads a group class at this time"


def test_reservation_outside_availability_returns_409(client):
    r = client.post("/trainers/T-001/reservations", json=reservation("13:00", "14:00"))
    assert r.status_code == 409
    assert r.json()["detail"] == "Class is outside trainer availability"


def test_inactive_and_unknown_trainer(client):
    r = client.post("/trainers/T-002/reservations", json=reservation("17:00", "18:00"))
    assert r.status_code == 409
    assert r.json()["detail"] == "Trainer is inactive"
    assert client.post("/trainers/T-999/reservations", json=reservation("17:00", "18:00")).status_code == 404
    assert client.get("/trainers/T-999/schedule").status_code == 404


def test_invalid_class_id_returns_422(client):
    r = client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00", class_id="X-1"))
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "class_id"]


def test_release_frees_the_slot_and_is_idempotent(client):
    client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00"))
    assert client.delete("/trainers/T-001/reservations/C-010").status_code == 204
    assert client.delete("/trainers/T-001/reservations/C-010").status_code == 204  # ponowiona kompensacja
    assert client.post("/sessions", json=session("17:00", "18:00")).status_code == 201


def test_trainer_with_reserved_classes_cannot_be_deactivated(client):
    client.patch("/sessions/S-001/cancel")
    client.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00"))

    r = client.patch("/trainers/T-001/status", json={"status": "inactive"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Trainer leads group classes and cannot be deactivated"
    assert client.get("/trainers/T-001").json()["status"] == "active"

    client.delete("/trainers/T-001/reservations/C-010")
    assert client.patch("/trainers/T-001/status", json={"status": "inactive"}).status_code == 200


def test_reservation_survives_restart(db_url):
    def make():
        return create_app(database_url=db_url, redis_client=MemoryRedis(), eureka_client=FakeEurekaClient())

    with TestClient(make()) as first:
        assert first.post("/trainers/T-001/reservations", json=reservation("17:00", "18:00")).status_code == 201
    with TestClient(make()) as second:
        assert ("class", "C-010") in [(e["kind"], e["id"]) for e in second.get("/trainers/T-001/schedule").json()]