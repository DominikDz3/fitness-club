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


def new_membership(client, days=365):
    """Nowy karnet dla unikalnego członka - powtarzalny zapis bez konfliktu 409."""
    today = date.today()
    response = client.post("/api/memberships", json={
        "member_id": f"U-{uuid.uuid4().hex[:8].upper()}",
        "type": "open",
        "valid_from": today.isoformat(),
        "valid_to": (today + timedelta(days=days)).isoformat(),
    })
    assert response.status_code == 201, response.text
    return response.json()


def free_day(client):
    """Pierwszy dzień po ostatnim bloku dostępności T-001 (nie wcześniej niż jutro) - wolny termin przy każdym uruchomieniu."""
    blocks = client.get("/api/trainers/T-001/availability").json()
    last = max((datetime.fromisoformat(b["ends_at"]).date() for b in blocks), default=date.today())
    return max(last, date.today()) + timedelta(days=1)


#  Test 1: odczyt z pierwszej usługi (Membership) - X-Gateway z bramki i X-Cache z LAB2

def test_membership_read_through_gateway_has_gateway_and_cache_headers(client):
    first = client.get("/api/memberships/M-001")
    assert first.status_code == 200
    assert first.json()["id"] == "M-001"
    assert first.json()["member_id"] == "U-100"
    assert first.headers["x-gateway"] == "lab4"
    assert first.headers["x-cache"] in {"MISS", "HIT", "BYPASS"}

    second = client.get("/api/memberships/M-001")
    assert second.json() == first.json()
    if first.headers["x-cache"] != "BYPASS":   # przy działającym Redis drugi odczyt jest z cache
        assert second.headers["x-cache"] == "HIT"


# Test 2: odczyt z drugiej usługi (Trainer) i przepływ z LAB3 (Trainer -> Membership)

def test_trainer_read_through_gateway(client):
    response = client.get("/api/trainers/T-001")
    assert response.status_code == 200
    assert response.json() == {"id": "T-001", "name": "Anna Nowak", "specialization": "strength",
                               "status": "active"}
    assert response.headers["x-gateway"] == "lab4"
    assert response.headers["x-cache"] in {"MISS", "HIT", "BYPASS"}


def test_session_through_gateway_runs_lab3_membership_check(client):
    membership = new_membership(client)
    day = free_day(client)
    block = client.post("/api/trainers/T-001/availability", json={
        "starts_at": f"{day}T08:00:00", "ends_at": f"{day}T12:00:00"})
    assert block.status_code == 201

    # karnet aktywny -> Trainer Service odnajduje Membership w Eurece i tworzy sesję
    created = client.post("/api/sessions", json={
        "trainer_id": "T-001", "membership_id": membership["id"],
        "starts_at": f"{day}T09:00:00", "ends_at": f"{day}T10:00:00"})
    assert created.status_code == 201, created.text
    assert created.headers["x-gateway"] == "lab4"
    session = client.get(f"/api/sessions/{created.json()['id']}").json()
    assert session["membership_id"] == membership["id"]
    assert session["status"] == "scheduled"

    # status karnetu pochodzi z Membership Service (M-002 ważny do 2026-11-30 -> expired)
    rejected = client.post("/api/sessions", json={
        "trainer_id": "T-001", "membership_id": "M-002",
        "starts_at": f"{day}T10:00:00", "ends_at": f"{day}T11:00:00"})
    assert rejected.status_code == 409
    assert rejected.json() == {"detail": "Membership is not active (status 'expired')"}
    assert rejected.headers["x-gateway"] == "lab4"


#  Test 3: zapis przez bramkę, unieważnienie cache i odczyt

def test_write_through_gateway_invalidates_cache(client):
    membership = new_membership(client)
    path = f"/api/memberships/{membership['id']}"

    assert client.get(path).headers["x-cache"] in {"MISS", "BYPASS"}
    cached = client.get(path)
    assert cached.json()["status"] == "active"

    suspended = client.patch(f"{path}/suspend", json={"days": 7})
    assert suspended.status_code == 200
    assert suspended.headers["x-gateway"] == "lab4"
    assert suspended.json()["status"] == "suspended"

    after = client.get(path)                       # klucz usunięty po zapisie -> odczyt z bazy
    assert after.json()["status"] == "suspended"
    assert after.json()["suspended_until"] == (date.today() + timedelta(days=7)).isoformat()
    if cached.headers["x-cache"] != "BYPASS":
        assert after.headers["x-cache"] == "MISS"
        assert client.get(path).headers["x-cache"] == "HIT"


# Test 4: błędy walidacji (422) i reguły biznesowej (409) przekazane przez bramkę bez zmiany stanu

def test_validation_and_business_rule_errors_are_forwarded(client):
    before = len(client.get("/api/memberships").json())

    invalid = client.post("/api/memberships", json={
        "member_id": "U-ERR", "type": "open", "valid_from": "2027-02-01", "valid_to": "2027-01-01"})
    assert invalid.status_code == 422
    assert invalid.headers["x-gateway"] == "lab4"
    assert "valid_to must be after valid_from" in invalid.json()["detail"][0]["msg"]

    duplicate = client.post("/api/memberships", json={    # U-100 ma już bieżący karnet M-001
        "member_id": "U-100", "type": "open", "valid_from": "2026-12-01", "valid_to": "2027-02-28"})
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Member already has a current membership"}
    assert duplicate.headers["x-gateway"] == "lab4"

    assert len(client.get("/api/memberships").json()) == before


# Dodatkowo: 404 z usługi vs 404 z bramki, endpointy wewnętrzne niedostępne

def test_domain_404_passes_through_route(client):
    response = client.get("/api/memberships/M-999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Membership not found"}
    assert response.headers["x-gateway"] == "lab4"


@pytest.mark.parametrize("method, path", [
    ("GET", "/not-a-route"),
    ("GET", "/api/health"),
    ("POST", "/api/trainers/T-001/reservations"),         # tylko dla Class Service, nie dla klienta
    ("DELETE", "/api/trainers/T-001/reservations/C-001"),
])
def test_unknown_and_internal_paths_are_not_routed(client, method, path):
    response = client.request(method, path)
    assert response.status_code == 404
    assert "x-gateway" not in response.headers