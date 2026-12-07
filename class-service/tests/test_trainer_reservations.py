from urllib.error import URLError

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.repository import Conflict
from tests.conftest import FakeEurekaClient, MemoryRedis, http_error

NEW_CLASS = {"name": "Joga", "trainer_id": "T-001", "capacity": 15,
             "starts_at": "2026-11-21T09:00:00", "ends_at": "2026-11-21T10:00:00"}
RESERVE = ("TRAINER-SERVICE", "POST", "/trainers/T-001/reservations")
RELEASE_C003 = ("TRAINER-SERVICE", "DELETE", "/trainers/T-001/reservations/C-003")
SEED_IDS = ["C-001", "C-002"]


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def run(db_url, fake, *requests, monkeypatch_repo=None):
    """Uruchamia aplikację z atrapą Eureki, wykonuje żądania (metoda, ścieżka, body) i zwraca odpowiedzi,
    listę zajęć i health."""
    app = create_app(database_url=db_url, redis_client=MemoryRedis(), eureka_client=fake)
    async with app.router.lifespan_context(app):
        if monkeypatch_repo:
            monkeypatch_repo(app.state.repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            responses = [await client.request(method, path, json=body) for method, path, body in requests]
            classes = (await client.get("/classes")).json()
            health = await client.get("/health")
    return responses, classes, health


def ids(classes):
    return [c["id"] for c in classes]


# --- rezerwacja przy tworzeniu zajęć ---

@pytest.mark.anyio
async def test_create_reserves_trainer_time_by_logical_name(db_url):
    fake = FakeEurekaClient()
    (r,), classes, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS))

    assert r.status_code == 201
    assert r.json()["id"] == "C-003"
    assert fake.calls == [RESERVE]
    assert fake.reservations["C-003"] == {"class_id": "C-003", "trainer_id": "T-001",
                                          "starts_at": "2026-11-21T09:00:00", "ends_at": "2026-11-21T10:00:00"}
    assert ids(classes) == SEED_IDS + ["C-003"]
    assert fake.starts == fake.stops == 1


@pytest.mark.anyio
async def test_existing_identical_reservation_is_accepted(db_url):
    # Trainer odpowiada 200 (ta sama rezerwacja już istnieje, np. po ponowieniu żądania) - zajęcia też powstają.
    fake = FakeEurekaClient()
    fake.reservations["C-003"] = {"class_id": "C-003", "trainer_id": "T-001",
                                  "starts_at": "2026-11-21T09:00:00", "ends_at": "2026-11-21T10:00:00"}
    (r,), classes, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS))

    assert r.status_code == 201
    assert ids(classes) == SEED_IDS + ["C-003"]


@pytest.mark.anyio
async def test_unknown_trainer_returns_404_and_no_class(db_url):
    fake = FakeEurekaClient()
    (r,), classes, _ = await run(db_url, fake, ("POST", "/classes", {**NEW_CLASS, "trainer_id": "T-999"}))

    assert r.status_code == 404
    assert r.json() == {"detail": "Trainer not found"}
    assert ids(classes) == SEED_IDS


@pytest.mark.anyio
async def test_trainer_conflict_is_passed_through_as_409(db_url):
    (r,), classes, _ = await run(db_url, FakeEurekaClient(), ("POST", "/classes", {**NEW_CLASS, "trainer_id": "T-002"}))

    assert r.status_code == 409
    assert r.json() == {"detail": "Trainer is inactive"}
    assert ids(classes) == SEED_IDS


@pytest.mark.anyio
async def test_conflict_without_readable_detail_gets_default_message(db_url):
    fake = FakeEurekaClient(errors={"POST": http_error("/trainers/T-001/reservations", 409)})
    (r,), _, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS))

    assert r.status_code == 409
    assert r.json() == {"detail": "Trainer is not available at this time"}


@pytest.mark.anyio
@pytest.mark.parametrize("code", [422, 500])
async def test_other_trainer_http_error_returns_502(db_url, code):
    fake = FakeEurekaClient(errors={"POST": http_error("/trainers/T-001/reservations", code, "boom")})
    (r,), classes, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS))

    assert r.status_code == 502
    assert r.json() == {"detail": "Trainer Service returned an HTTP error"}
    assert ids(classes) == SEED_IDS


@pytest.mark.anyio
@pytest.mark.parametrize("error", [URLError("connection refused"), TimeoutError("timed out")])
async def test_trainer_unavailable_returns_503_and_compensates(db_url, error):
    fake = FakeEurekaClient(errors={"POST": error})
    (r,), classes, health = await run(db_url, fake, ("POST", "/classes", NEW_CLASS))

    assert r.status_code == 503
    assert r.json() == {"detail": "Trainer Service is unavailable"}
    assert fake.calls == [RESERVE, RELEASE_C003]          # kompensacja: rezerwacja mogła dojść
    assert health.status_code == 200
    assert ids(classes) == SEED_IDS


@pytest.mark.anyio
async def test_invalid_reservation_response_returns_502_and_compensates(db_url):
    fake = FakeEurekaClient(responses={"POST": {"unexpected": True}})
    (r,), classes, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS))

    assert r.status_code == 502
    assert r.json() == {"detail": "Trainer Service returned an invalid response"}
    assert fake.calls == [RESERVE, RELEASE_C003]
    assert ids(classes) == SEED_IDS


@pytest.mark.anyio
async def test_failed_save_releases_reservation(db_url):
    # Rezerwacja się udała, ale zapis zajęć nie - termin trenera musi zostać zwolniony (kompensacja).
    def failing_create(repository):
        def fail(payload, class_id):
            raise Conflict("Resource with this id already exists")
        repository.create_class = fail

    fake = FakeEurekaClient()
    (r,), classes, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS), monkeypatch_repo=failing_create)

    assert r.status_code == 409
    assert fake.calls == [RESERVE, RELEASE_C003]
    assert fake.reservations == {}
    assert ids(classes) == SEED_IDS


@pytest.mark.anyio
async def test_invalid_data_is_rejected_without_calling_trainer_service(db_url):
    fake = FakeEurekaClient()
    (r,), _, _ = await run(db_url, fake, ("POST", "/classes", {**NEW_CLASS, "trainer_id": "X-1"}))

    assert r.status_code == 422
    assert fake.calls == []


# --- zwolnienie terminu przy odwołaniu zajęć ---

@pytest.mark.anyio
async def test_cancel_releases_trainer_reservation(db_url):
    fake = FakeEurekaClient()
    (created, cancelled), classes, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS),
                                                 ("PATCH", "/classes/C-003/cancel", None))

    assert created.status_code == 201
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert fake.calls == [RESERVE, RELEASE_C003]
    assert fake.reservations == {}


@pytest.mark.anyio
@pytest.mark.parametrize("error", [URLError("connection refused"), TimeoutError("timed out")])
async def test_cancel_with_trainer_unavailable_returns_503_and_keeps_class_scheduled(db_url, error):
    fake = FakeEurekaClient(errors={"DELETE": error})
    (r,), classes, _ = await run(db_url, fake, ("PATCH", "/classes/C-001/cancel", None))

    assert r.status_code == 503
    assert r.json() == {"detail": "Trainer Service is unavailable"}
    assert {c["id"]: c["status"] for c in classes}["C-001"] == "scheduled"


@pytest.mark.anyio
async def test_rejected_cancel_does_not_call_trainer_service(db_url):
    fake = FakeEurekaClient()
    (r,), _, _ = await run(db_url, fake, ("PATCH", "/classes/C-002/cancel", None))   # C-002 już odwołane

    assert r.status_code == 409
    assert fake.calls == []


@pytest.mark.anyio
async def test_finish_keeps_reservation(db_url):
    # Zajęcia, które się odbyły, zostają w planie trenera - finish nie zwalnia terminu.
    fake = FakeEurekaClient()
    (_, finished), _, _ = await run(db_url, fake, ("POST", "/classes", NEW_CLASS),
                                    ("PATCH", "/classes/C-003/finish", None))

    assert finished.status_code == 200
    assert fake.calls == [RESERVE]
    assert "C-003" in fake.reservations