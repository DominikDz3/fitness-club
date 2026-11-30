# Dane początkowe: C-001 - B-001 (M-001, confirmed), B-002 (M-002, waitlisted), B-003 (M-003, waitlisted);
# C-002 - B-004 (M-001, cancelled). Fixture `client` jest w tests/conftest.py.


def statuses(client):
    return {b["id"]: b["status"] for b in client.get("/bookings").json()}


def test_list_and_details(client):
    r = client.get("/bookings")
    assert r.status_code == 200
    assert [b["id"] for b in r.json()] == ["B-001", "B-002", "B-003", "B-004"]

    r = client.get("/bookings/B-001")
    assert r.status_code == 200
    assert r.json() == {"id": "B-001", "class_id": "C-001", "membership_id": "M-001",
                        "status": "confirmed", "created_at": "2026-11-15T10:00:00"}


def test_list_can_be_filtered_by_class_and_member(client):
    assert [b["id"] for b in client.get("/bookings?class_id=C-002").json()] == ["B-004"]
    assert [b["id"] for b in client.get("/bookings?membership_id=M-001").json()] == ["B-001", "B-004"]
    assert client.get("/bookings?class_id=C-999").json() == []


def test_unknown_booking_returns_404(client):
    r = client.get("/bookings/B-999")
    assert r.status_code == 404
    assert r.json()["detail"] == "Booking not found"


def test_create_then_read(client):
    r = client.post("/bookings", json={"class_id": "C-003", "membership_id": "M-001"})
    assert r.status_code == 201
    assert r.json() == {"id": "B-005", "class_id": "C-003", "membership_id": "M-001",
                        "status": "confirmed", "created_at": "2026-11-30T12:00:00"}

    r = client.get("/bookings/B-005")
    assert r.status_code == 200
    assert r.json()["status"] == "confirmed"


def test_new_booking_joins_existing_waitlist(client):
    # Na C-001 czekają B-002 i B-003 - nowa osoba nie może ich ominąć
    r = client.post("/bookings", json={"class_id": "C-001", "membership_id": "M-004"})
    assert r.status_code == 201
    assert r.json()["status"] == "waitlisted"
    assert [b["id"] for b in client.get("/classes/C-001/waitlist").json()] == ["B-002", "B-003", "B-005"]


def test_invalid_ids_return_422_and_keep_store(client):
    r = client.post("/bookings", json={"class_id": "X-1", "membership_id": "M-001"})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "class_id"]

    r = client.post("/bookings", json={"class_id": "C-001"})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "membership_id"]

    assert len(client.get("/bookings").json()) == 4


def test_duplicate_active_booking_returns_409_and_keeps_store(client):
    before = statuses(client)
    r = client.post("/bookings", json={"class_id": "C-001", "membership_id": "M-002"})  # M-002 czeka już na liście
    assert r.status_code == 409
    assert r.json()["detail"] == "Member already has an active booking for this class"
    assert statuses(client) == before


def test_member_can_book_again_after_cancellation(client):
    # B-004 (M-001 na C-002) jest anulowany, więc nie blokuje nowego zapisu
    r = client.post("/bookings", json={"class_id": "C-002", "membership_id": "M-001"})
    assert r.status_code == 201
    assert r.json()["status"] == "confirmed"


def test_cancel_confirmed_promotes_first_waitlisted(client):
    r = client.patch("/bookings/B-001/cancel")
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"

    assert client.get("/bookings/B-002").json()["status"] == "confirmed"
    assert client.get("/bookings/B-003").json()["status"] == "waitlisted"
    assert [b["id"] for b in client.get("/classes/C-001/waitlist").json()] == ["B-003"]


def test_cancel_waitlisted_does_not_promote_anyone(client):
    r = client.patch("/bookings/B-002/cancel")
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"

    assert client.get("/bookings/B-001").json()["status"] == "confirmed"
    assert client.get("/bookings/B-003").json()["status"] == "waitlisted"


def test_cancel_cancelled_booking_returns_409_and_keeps_state(client):
    before = statuses(client)
    r = client.patch("/bookings/B-004/cancel")
    assert r.status_code == 409
    assert r.json()["detail"] == "Cannot change booking status from 'cancelled' to 'cancelled'"
    assert statuses(client) == before


def test_attend_confirmed_booking(client):
    r = client.patch("/bookings/B-001/attend")
    assert r.status_code == 200
    assert r.json()["status"] == "attended"
    # Obecność na zajęciach nie zwalnia miejsca, więc nikt nie awansuje z listy
    assert client.get("/bookings/B-002").json()["status"] == "waitlisted"


def test_attend_waitlisted_booking_returns_409_and_keeps_state(client):
    before = statuses(client)
    r = client.patch("/bookings/B-002/attend")
    assert r.status_code == 409
    assert r.json()["detail"] == "Cannot change booking status from 'waitlisted' to 'attended'"
    assert statuses(client) == before


def test_attended_booking_cannot_be_cancelled(client):
    assert client.patch("/bookings/B-001/attend").status_code == 200
    r = client.patch("/bookings/B-001/cancel")
    assert r.status_code == 409
    assert client.get("/bookings/B-001").json()["status"] == "attended"
    assert client.get("/bookings/B-002").json()["status"] == "waitlisted"


def test_status_change_of_unknown_booking_returns_404(client):
    assert client.patch("/bookings/B-999/cancel").status_code == 404
    assert client.patch("/bookings/B-999/attend").status_code == 404


def test_waitlist_is_ordered_and_empty_list_is_200(client):
    r = client.get("/classes/C-001/waitlist")
    assert r.status_code == 200
    assert [b["id"] for b in r.json()] == ["B-002", "B-003"]

    r = client.get("/classes/C-003/waitlist")
    assert r.status_code == 200
    assert r.json() == []