import os
import uuid
from datetime import date, datetime, timedelta

import httpx
import pytest


@pytest.fixture
def client():
    base_url = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as http:
        yield http


def new_membership(client):
    today = date.today()
    response = client.post("/api/memberships", json={
        "member_id": f"U-{uuid.uuid4().hex[:8].upper()}", "type": "open",
        "valid_from": today.isoformat(), "valid_to": (today + timedelta(days=365)).isoformat()})
    assert response.status_code == 201, response.text
    return response.json()


def free_day(client):
    blocks = client.get("/api/trainers/T-001/availability").json()
    last = max((datetime.fromisoformat(b["ends_at"]).date() for b in blocks), default=date.today())
    return max(last, date.today()) + timedelta(days=1)


def test_session_booked_event_updates_membership_through_gateway(client):
    membership = new_membership(client)
    path = f"/api/memberships/{membership['id']}"
    assert client.post("/api/memberships/consume-events").status_code == 200   # stare wiadomości z kolejki

    first = client.get(path)
    assert first.json()["sessions_booked"] == 0
    cached = client.get(path)                                # karnet w cache (HIT)

    day = free_day(client)
    assert client.post("/api/trainers/T-001/availability", json={
        "starts_at": f"{day}T08:00:00", "ends_at": f"{day}T12:00:00"}).status_code == 201
    created = client.post("/api/sessions", json={
        "trainer_id": "T-001", "membership_id": membership["id"],
        "starts_at": f"{day}T09:00:00", "ends_at": f"{day}T10:00:00"})
    assert created.status_code == 201, created.text
    assert created.headers["x-gateway"] == "lab4"
    assert created.headers["x-event-id"].startswith("evt-")

    # spójność ostateczna: zdarzenie czeka w kolejce, Membership jeszcze go nie zastosował
    assert client.get(path).json()["sessions_booked"] == 0

    consumed = client.post("/api/memberships/consume-events")
    assert consumed.status_code == 200
    assert consumed.headers["x-gateway"] == "lab4"
    assert consumed.json()["consumed_messages"] >= 1

    after = client.get(path)
    assert after.json()["sessions_booked"] == 1
    if cached.headers["x-cache"] != "BYPASS":                # konsument unieważnił klucz po zapisie w bazie
        assert after.headers["x-cache"] == "MISS"
        assert client.get(path).headers["x-cache"] == "HIT"


def test_rejected_booking_does_not_change_membership(client):
    membership = new_membership(client)
    client.post("/api/memberships/consume-events")

    day = free_day(client)                                     # dzień bez bloku dostępności trenera
    rejected = client.post("/api/sessions", json={
        "trainer_id": "T-001", "membership_id": membership["id"],
        "starts_at": f"{day}T09:00:00", "ends_at": f"{day}T10:00:00"})
    assert rejected.status_code == 409
    assert rejected.json() == {"detail": "Session is outside trainer availability"}
    assert "x-event-id" not in rejected.headers

    client.post("/api/memberships/consume-events")
    assert client.get(f"/api/memberships/{membership['id']}").json()["sessions_booked"] == 0