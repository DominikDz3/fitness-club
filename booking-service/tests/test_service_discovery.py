from urllib.error import HTTPError, URLError

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from tests.conftest import NOW, FakeEurekaClient, MemoryRedis

CLASS_CALL = ("CLASS-SERVICE", "/classes/C-003", "json", 3)
MEMBERSHIP_CALL = ("MEMBERSHIP-SERVICE", "/memberships/M-001", "json", 3)
SEED_IDS = ["B-001", "B-002", "B-003", "B-004"]


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def post_booking(db_url, fake, class_id="C-003", membership_id="M-001", before=()):
    """Uruchamia aplikację z atrapą Eureki, wysyła POST /bookings i zwraca odpowiedź, listę zapisów i health."""
    app = create_app(database_url=db_url, redis_client=MemoryRedis(), now=lambda: NOW, eureka_client=fake)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for body in before:
                assert (await client.post("/bookings", json=body)).status_code == 201
            response = await client.post("/bookings", json={"class_id": class_id, "membership_id": membership_id})
            bookings = (await client.get("/bookings")).json()
            health = await client.get("/health")
    return response, bookings, health


def ids(bookings):
    return [b["id"] for b in bookings]


# --- poprawne wywołanie po nazwach logicznych ---

@pytest.mark.anyio
async def test_booking_checks_class_and_membership_by_logical_names(db_url):
    fake = FakeEurekaClient()
    response, bookings, _ = await post_booking(db_url, fake)

    assert response.status_code == 201
    assert response.json()["id"] == "B-005"
    assert response.json()["status"] == "confirmed"
    assert fake.calls == [CLASS_CALL, MEMBERSHIP_CALL]
    assert ids(bookings) == SEED_IDS + ["B-005"]
    assert fake.starts == fake.stops == 1


@pytest.mark.anyio
async def test_full_class_puts_member_on_waitlist(db_url):
    # C-004 ma limit 1 miejsca: pierwsza osoba dostaje miejsce, druga trafia na listę rezerwową.
    first = {"class_id": "C-004", "membership_id": "M-001"}
    response, bookings, _ = await post_booking(db_url, FakeEurekaClient(), "C-004", "M-002", before=[first])

    assert response.status_code == 201
    assert response.json()["status"] == "waitlisted"
    by_id = {b["id"]: b["status"] for b in bookings}
    assert by_id["B-005"] == "confirmed" and by_id["B-006"] == "waitlisted"


# --- Class Service: 404, 409, 502, 503 ---

@pytest.mark.anyio
async def test_unknown_class_returns_404_without_asking_membership(db_url):
    fake = FakeEurekaClient()
    response, bookings, _ = await post_booking(db_url, fake, class_id="C-999")

    assert response.status_code == 404
    assert response.json() == {"detail": "Class not found"}
    assert fake.calls == [("CLASS-SERVICE", "/classes/C-999", "json", 3)]
    assert ids(bookings) == SEED_IDS


@pytest.mark.anyio
async def test_class_not_scheduled_returns_409(db_url):
    response, bookings, _ = await post_booking(db_url, FakeEurekaClient(), class_id="C-009")

    assert response.status_code == 409
    assert response.json() == {"detail": "Class is not open for booking (status 'cancelled')"}
    assert ids(bookings) == SEED_IDS


@pytest.mark.anyio
@pytest.mark.parametrize("error", [URLError("connection refused"), TimeoutError("timed out")])
async def test_class_service_unavailable_returns_503(db_url, error):
    fake = FakeEurekaClient(errors={"CLASS-SERVICE": error})
    response, bookings, health = await post_booking(db_url, fake)

    assert response.status_code == 503
    assert response.json() == {"detail": "Class Service is unavailable"}
    assert health.status_code == 200
    assert ids(bookings) == SEED_IDS


@pytest.mark.anyio
async def test_class_service_http_error_returns_502(db_url):
    error = HTTPError("http://class/classes/C-003", 500, "Internal Server Error", {}, None)
    response, bookings, _ = await post_booking(db_url, FakeEurekaClient(errors={"CLASS-SERVICE": error}))

    assert response.status_code == 502
    assert response.json() == {"detail": "Class Service returned an HTTP error"}
    assert ids(bookings) == SEED_IDS


@pytest.mark.anyio
async def test_invalid_class_response_returns_502(db_url):
    fake = FakeEurekaClient(responses={"CLASS-SERVICE": {"unexpected": True}})
    response, bookings, _ = await post_booking(db_url, fake)

    assert response.status_code == 502
    assert response.json() == {"detail": "Class Service returned an invalid response"}
    assert ids(bookings) == SEED_IDS


# --- Membership Service: 404, 409, 502, 503 ---

@pytest.mark.anyio
async def test_unknown_membership_returns_404(db_url):
    fake = FakeEurekaClient()
    response, bookings, _ = await post_booking(db_url, fake, membership_id="M-999")

    assert response.status_code == 404
    assert response.json() == {"detail": "Membership not found"}
    assert fake.calls == [CLASS_CALL, ("MEMBERSHIP-SERVICE", "/memberships/M-999", "json", 3)]
    assert ids(bookings) == SEED_IDS


@pytest.mark.anyio
@pytest.mark.parametrize("membership_id, detail", [
    ("M-012", "Membership is not active (status 'suspended')"),
    ("M-011", "Membership type 'gym_only' does not include group classes"),
    ("M-013", "Membership is not valid on the class date"),
])
async def test_membership_rules_return_409(db_url, membership_id, detail):
    response, bookings, _ = await post_booking(db_url, FakeEurekaClient(), membership_id=membership_id)

    assert response.status_code == 409
    assert response.json() == {"detail": detail}
    assert ids(bookings) == SEED_IDS


@pytest.mark.anyio
async def test_morning_membership_only_for_classes_before_noon(db_url):
    # M-010 to karnet "morning": C-003 zaczyna się o 9:00 (dozwolone), C-001 o 18:00 (odrzucone).
    allowed, _, _ = await post_booking(db_url, FakeEurekaClient(), "C-003", "M-010")
    assert allowed.status_code == 201

    rejected, bookings, _ = await post_booking(db_url, FakeEurekaClient(), "C-001", "M-010")
    assert rejected.status_code == 409
    assert rejected.json() == {"detail": "Membership type 'morning' allows only classes starting before 12:00"}
    assert "M-010" not in {b["membership_id"] for b in bookings if b["class_id"] == "C-001"}


@pytest.mark.anyio
@pytest.mark.parametrize("error", [URLError("connection refused"), TimeoutError("timed out")])
async def test_membership_service_unavailable_returns_503(db_url, error):
    fake = FakeEurekaClient(errors={"MEMBERSHIP-SERVICE": error})
    response, bookings, health = await post_booking(db_url, fake)

    assert response.status_code == 503
    assert response.json() == {"detail": "Membership Service is unavailable"}
    assert health.status_code == 200
    assert ids(bookings) == SEED_IDS


@pytest.mark.anyio
async def test_membership_service_http_error_returns_502(db_url):
    error = HTTPError("http://membership/memberships/M-001", 500, "Internal Server Error", {}, None)
    response, bookings, _ = await post_booking(db_url, FakeEurekaClient(errors={"MEMBERSHIP-SERVICE": error}))

    assert response.status_code == 502
    assert response.json() == {"detail": "Membership Service returned an HTTP error"}
    assert ids(bookings) == SEED_IDS


# --- walidacja i reguły lokalne ---

@pytest.mark.anyio
async def test_invalid_ids_are_rejected_without_calling_other_services(db_url):
    fake = FakeEurekaClient()
    response, _, _ = await post_booking(db_url, fake, class_id="X-1")

    assert response.status_code == 422
    assert fake.calls == []


@pytest.mark.anyio
async def test_remote_checks_do_not_bypass_local_duplicate_rule(db_url):
    fake = FakeEurekaClient()
    response, bookings, _ = await post_booking(db_url, fake, "C-001", "M-002")

    assert response.status_code == 409
    assert response.json() == {"detail": "Member already has an active booking for this class"}
    assert len(fake.calls) == 2
    assert ids(bookings) == SEED_IDS