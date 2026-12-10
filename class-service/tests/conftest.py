import io
import json
from datetime import datetime
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError

from app.main import create_app
from app.messaging import InMemoryEventBroker


CACHE_PREFIX = "lab2:test:class-service"


class MemoryRedis:

    def __init__(self):
        self.values = {}
        self.expirations = {}
        self.down = False

    def check(self):
        if self.down:
            raise ConnectionError("Simulated outage")

    def get(self, key):
        self.check()
        return self.values.get(key)

    def set(self, key, value, ex):
        self.check()
        self.values[key] = value
        self.expirations[key] = ex

    def delete(self, key):
        self.check()
        self.values.pop(key, None)
        self.expirations.pop(key, None)

    def ping(self):
        self.check()
        return True

    def close(self):
        pass


TRAINERS = {
    "T-001": {"id": "T-001", "status": "active"},
    "T-002": {"id": "T-002", "status": "inactive"},
}


def http_error(service, code, detail=None):
    """Błąd HTTP z treścią JSON {"detail": ...}, tak jak zwraca go Trainer Service."""
    body = io.BytesIO(json.dumps({"detail": detail}).encode()) if detail else None
    return HTTPError(f"http://trainer{service}", code, "error", {}, body)


class FakeEurekaClient:
    """Zamiennik klienta Eureki: nie łączy się z rejestrem, liczy start() i stop()
    i odpowiada jak kalendarz Trainer Service (POST i DELETE rezerwacji terminu)."""

    def __init__(self, trainers=None, errors=None, responses=None):
        self.trainers = TRAINERS if trainers is None else trainers
        self.errors = errors or {}
        self.responses = responses or {}
        self.reservations = {}
        self.calls = []
        self.starts = 0
        self.stops = 0

    async def start(self):
        self.starts += 1

    async def stop(self):
        self.stops += 1

    async def do_service(self, app_name, service, return_type=None, method="GET", headers=None,
                         data=None, timeout=None):
        self.calls.append((app_name, method, service))
        if method in self.errors:
            raise self.errors[method]
        if method in self.responses:
            return self.responses[method]
        parts = service.strip("/").split("/")     # trainers/{id}/reservations[/{class_id}]
        trainer_id = parts[1]
        if method == "DELETE":
            reservation = self.reservations.get(parts[3])
            if reservation is not None and reservation["trainer_id"] == trainer_id:
                del self.reservations[parts[3]]
            return ""
        return self._reserve(service, trainer_id, data)

    def _reserve(self, service, trainer_id, data):
        trainer = self.trainers.get(trainer_id)
        if trainer is None:
            raise http_error(service, 404, "Trainer not found")
        reservation = {"class_id": data["class_id"], "trainer_id": trainer_id,
                       "starts_at": data["starts_at"], "ends_at": data["ends_at"]}
        if self.reservations.get(data["class_id"]) == reservation:
            return dict(reservation)              # ponowione żądanie -> 200, ta sama rezerwacja
        if trainer["status"] != "active":
            raise http_error(service, 409, "Trainer is inactive")
        start, end = datetime.fromisoformat(data["starts_at"]), datetime.fromisoformat(data["ends_at"])
        for other in self.reservations.values():
            if (other["trainer_id"] == trainer_id
                    and start < datetime.fromisoformat(other["ends_at"])
                    and datetime.fromisoformat(other["starts_at"]) < end):
                raise http_error(service, 409, "Trainer leads a group class at this time")
        self.reservations[data["class_id"]] = reservation
        return dict(reservation)


@pytest.fixture
def fake_eureka():
    return FakeEurekaClient()


@pytest.fixture(autouse=True)
def no_real_rabbitmq(monkeypatch):
    # LAB5: żaden test nie łączy się z prawdziwym RabbitMQ
    monkeypatch.setattr("app.main.RabbitEventBroker", InMemoryEventBroker)


@pytest.fixture
def broker():
    return InMemoryEventBroker()



@pytest.fixture(autouse=True)
def cache_env(monkeypatch):
    monkeypatch.setenv("CACHE_PREFIX", CACHE_PREFIX)
    monkeypatch.setenv("CACHE_TTL_SECONDS", "60")


@pytest.fixture
def db_url(tmp_path):
    return "sqlite:///" + (tmp_path / "test.db").as_posix()


@pytest.fixture
def fake_redis():
    return MemoryRedis()


@pytest.fixture
def client(db_url, fake_redis, fake_eureka, broker):
    app = create_app(database_url=db_url, redis_client=fake_redis, eureka_client=fake_eureka,
                     event_broker=broker)
    with TestClient(app) as test_client:
        yield test_client