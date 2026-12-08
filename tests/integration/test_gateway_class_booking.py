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
    """Nowy karnet open dla unikalnego członka - zapis da się powtarzać bez 409"""
    today = date.today()
    response = client.post("/api/memberships", json={
        "member_id": f"U-{uuid.uuid4().hex[:8].upper()}",
        "type": "open",
        "valid_from": today.isoformat(),
        "valid_to": (today + timedelta(days=365)).isoformat(),
    })
    assert response.status_code == 201, response.text
    return response.json()


def new_class(client, capacity=1):
    """Nowe zajęcia T-001 w pierwszym wolnym dniu: blok dostępności, potem POST /api/classes (rezerwacja z LAB3)"""
    blocks = client.get("/api/trainers/T-001/availability").json()
    last = max((datetime.fromisoformat(b["ends_at"]).date() for b in blocks), default=date.today())
    day = max(last, date.today()) + timedelta(days=1)
    block = client.post("/api/trainers/T-001/availability", json={
        "starts_at": f"{day}T08:00:00", "ends_at": f"{day}T12:00:00"})
    assert block.status_code == 201, block.text

    response = client.post("/api/classes", json={
        "name": "Test bramki", "trainer_id": "T-001", "capacity": capacity,
        "starts_at": f"{day}T10:00:00", "ends_at": f"{day}T11:00:00"})
    assert response.status_code == 201, response.text
    assert response.headers["x-gateway"] == "lab4"
    return response.json()


# Test 1: odczyt z Class Service - X-Gateway z bramki i X-Cache z LAB2

def test_class_read_through_gateway_has_gateway_and_cache_headers(client):
    first = client.get("/api/classes/C-001")
    assert first.status_code == 200
    assert first.json()["id"] == "C-001"
    assert first.json()["trainer_id"] == "T-001"
    assert first.headers["x-gateway"] == "lab4"
    assert first.headers["x-cache"] in {"MISS", "HIT", "BYPASS"}

    second = client.get("/api/classes/C-001")
    assert second.json() == first.json()
    if first.headers["x-cache"] != "BYPASS":   # przy działającym Redis drugi odczyt jest z cache
        assert second.headers["x-cache"] == "HIT"


# Test 2: Booking przez bramkę - przepływ z LAB3 (Booking -> Class i Booking -> Membership)

def test_booking_through_gateway_runs_lab3_checks_and_waitlist(client):
    group_class = new_class(client, capacity=1)
    first, second = new_membership(client), new_membership(client)

    confirmed = client.post("/api/bookings", json={"class_id": group_class["id"], "membership_id": first["id"]})
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.headers["x-gateway"] == "lab4"
    assert confirmed.json()["status"] == "confirmed"

    waitlisted = client.post("/api/bookings", json={"class_id": group_class["id"], "membership_id": second["id"]})
    assert waitlisted.status_code == 201
    assert waitlisted.json()["status"] == "waitlisted"

    waitlist = client.get(f"/api/classes/{group_class['id']}/waitlist")
    assert waitlist.status_code == 200
    assert waitlist.headers["x-gateway"] == "lab4"
    assert [b["id"] for b in waitlist.json()] == [waitlisted.json()["id"]]

    booking = client.get(f"/api/bookings/{confirmed.json()['id']}")
    assert booking.status_code == 200
    assert booking.headers["x-cache"] in {"MISS", "HIT", "BYPASS"}

    # status karnetu pochodzi z Membership Service (M-002 ważny do 2026-11-30 -> expired)
    rejected = client.post("/api/bookings", json={"class_id": group_class["id"], "membership_id": "M-002"})
    assert rejected.status_code == 409
    assert rejected.json() == {"detail": "Membership is not active (status 'expired')"}
    assert rejected.headers["x-gateway"] == "lab4"


# Test 3: zapis przez bramkę, unieważnienie cache i odczyt (Class i Booking)

def test_cancel_class_through_gateway_invalidates_cache_and_frees_trainer(client):
    group_class = new_class(client)
    path = f"/api/classes/{group_class['id']}"

    assert client.get(path).headers["x-cache"] in {"MISS", "BYPASS"}
    cached = client.get(path)
    assert cached.json()["status"] == "scheduled"

    cancelled = client.patch(f"{path}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.headers["x-gateway"] == "lab4"
    assert cancelled.json()["status"] == "cancelled"

    after = client.get(path)
    assert after.json()["status"] == "cancelled"
    if cached.headers["x-cache"] != "BYPASS":
        assert after.headers["x-cache"] == "MISS"
        assert client.get(path).headers["x-cache"] == "HIT"

    schedule = client.get("/api/trainers/T-001/schedule").json()
    assert group_class["id"] not in [entry["id"] for entry in schedule]

    membership = new_membership(client)
    closed = client.post("/api/bookings", json={"class_id": group_class["id"], "membership_id": membership["id"]})
    assert closed.status_code == 409
    assert closed.json() == {"detail": "Class is not open for booking (status 'cancelled')"}


def test_cancel_booking_through_gateway_promotes_waitlisted_and_invalidates_cache(client):
    group_class = new_class(client, capacity=1)
    first = client.post("/api/bookings", json={"class_id": group_class["id"],
                                               "membership_id": new_membership(client)["id"]}).json()
    second = client.post("/api/bookings", json={"class_id": group_class["id"],
                                                "membership_id": new_membership(client)["id"]}).json()
    second_path = f"/api/bookings/{second['id']}"
    assert client.get(second_path).json()["status"] == "waitlisted"
    client.get(second_path)

    cancelled = client.patch(f"/api/bookings/{first['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.headers["x-gateway"] == "lab4"
    assert cancelled.json()["status"] == "cancelled"

    promoted = client.get(second_path)
    assert promoted.json()["status"] == "confirmed"
    assert promoted.headers["x-cache"] in {"MISS", "BYPASS"}


# Test 4: błędy walidacji (422) i reguł biznesowych (409) przekazane przez bramkę bez zmiany stanu

def test_validation_and_business_rule_errors_are_forwarded(client):
    classes_before = len(client.get("/api/classes").json())

    invalid_class = client.post("/api/classes", json={
        "name": "Joga", "trainer_id": "T-001", "capacity": 10,
        "starts_at": "2027-01-10T11:00:00", "ends_at": "2027-01-10T10:00:00"})
    assert invalid_class.status_code == 422
    assert invalid_class.headers["x-gateway"] == "lab4"
    assert "ends_at must be after starts_at" in invalid_class.json()["detail"][0]["msg"]

    inactive = client.post("/api/classes", json={
        "name": "Joga", "trainer_id": "T-002", "capacity": 10,
        "starts_at": "2027-01-10T10:00:00", "ends_at": "2027-01-10T11:00:00"})
    assert inactive.status_code == 409
    assert inactive.json() == {"detail": "Trainer is inactive"}
    assert inactive.headers["x-gateway"] == "lab4"
    assert len(client.get("/api/classes").json()) == classes_before

    group_class = new_class(client)
    membership = new_membership(client)
    body = {"class_id": group_class["id"], "membership_id": membership["id"]}
    assert client.post("/api/bookings", json=body).status_code == 201
    bookings_before = len(client.get("/api/bookings").json())

    invalid_booking = client.post("/api/bookings", json={"class_id": "X-1", "membership_id": membership["id"]})
    assert invalid_booking.status_code == 422
    assert invalid_booking.json()["detail"][0]["loc"] == ["body", "class_id"]
    assert invalid_booking.headers["x-gateway"] == "lab4"

    duplicate = client.post("/api/bookings", json=body)
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Member already has an active booking for this class"}
    assert duplicate.headers["x-gateway"] == "lab4"
    assert len(client.get("/api/bookings").json()) == bookings_before


# Dodatkowo: 404 z usługi vs 404 z bramki

@pytest.mark.parametrize("path, detail", [
    ("/api/classes/C-999", "Class not found"),
    ("/api/bookings/B-999", "Booking not found"),
])
def test_domain_404_passes_through_route(client, path, detail):
    response = client.get(path)
    assert response.status_code == 404
    assert response.json() == {"detail": detail}
    assert response.headers["x-gateway"] == "lab4"


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/classes/C-001/unknown"),
    ("GET", "/api/booking/B-001"),
    ("GET", "/classes/C-001"),
])
def test_unknown_paths_are_not_routed(client, method, path):
    response = client.request(method, path)
    assert response.status_code == 404
    assert "x-gateway" not in response.headers
