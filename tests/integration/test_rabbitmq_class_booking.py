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


def new_class(client):
    """Nowe zajęcia T-001 w pierwszym wolnym dniu (blok dostępności + rezerwacja terminu z LAB3)."""
    blocks = client.get("/api/trainers/T-001/availability").json()
    last = max((datetime.fromisoformat(b["ends_at"]).date() for b in blocks), default=date.today())
    day = max(last, date.today()) + timedelta(days=1)
    assert client.post("/api/trainers/T-001/availability", json={
        "starts_at": f"{day}T08:00:00", "ends_at": f"{day}T12:00:00"}).status_code == 201
    response = client.post("/api/classes", json={
        "name": "Test RabbitMQ", "trainer_id": "T-001", "capacity": 5,
        "starts_at": f"{day}T10:00:00", "ends_at": f"{day}T11:00:00"})
    assert response.status_code == 201, response.text
    return response.json()


def test_booking_created_event_updates_class_through_gateway(client):
    group_class = new_class(client)
    membership = new_membership(client)
    path = f"/api/classes/{group_class['id']}"
    assert client.post("/api/classes/consume-events").status_code == 200

    first = client.get(path)
    assert first.json()["bookings_count"] == 0
    cached = client.get(path)

    created = client.post("/api/bookings", json={"class_id": group_class["id"], "membership_id": membership["id"]})
    assert created.status_code == 201, created.text
    assert created.headers["x-gateway"] == "lab4"
    assert created.headers["x-event-id"].startswith("evt-")

    assert client.get(path).json()["bookings_count"] == 0

    consumed = client.post("/api/classes/consume-events")
    assert consumed.status_code == 200
    assert consumed.headers["x-gateway"] == "lab4"
    assert consumed.json()["consumed_messages"] >= 1

    after = client.get(path)
    assert after.json()["bookings_count"] == 1
    if cached.headers["x-cache"] != "BYPASS":
        assert after.headers["x-cache"] == "MISS"
        assert client.get(path).headers["x-cache"] == "HIT"


def test_rejected_booking_does_not_change_class(client):
    group_class = new_class(client)
    membership = new_membership(client)
    body = {"class_id": group_class["id"], "membership_id": membership["id"]}
    assert client.post("/api/bookings", json=body).status_code == 201
    client.post("/api/classes/consume-events")

    duplicate = client.post("/api/bookings", json=body)        # ta sama osoba drugi raz -> 409
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Member already has an active booking for this class"}
    assert "x-event-id" not in duplicate.headers

    expired = client.post("/api/bookings", json={"class_id": group_class["id"], "membership_id": "M-002"})
    assert expired.status_code == 409
    assert "x-event-id" not in expired.headers

    client.post("/api/classes/consume-events")
    assert client.get(f"/api/classes/{group_class['id']}").json()["bookings_count"] == 1
