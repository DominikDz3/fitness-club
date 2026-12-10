from datetime import datetime
from urllib.error import HTTPError
import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError

from app.main import create_app
from app.messaging import InMemoryEventBroker

NOW = datetime(2026, 11, 30, 12, 0)
CACHE_PREFIX = "lab2:test:booking-service"


class MemoryRedis:
    """Zamiennik Redis z paczki LAB2; nie symuluje upływu TTL."""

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

# Dane atrapy Class Service i Membership Service — dane testowe, dobrane do scenariuszy testów.
CLASSES = {
    "C-001": {"id": "C-001", "name": "Trening obwodowy", "trainer_id": "T-001",
              "starts_at": "2026-11-20T18:00:00", "ends_at": "2026-11-20T19:00:00",
              "capacity": 12, "status": "scheduled"},
    "C-002": {"id": "C-002", "name": "Pilates", "trainer_id": "T-001",
              "starts_at": "2026-11-18T17:00:00", "ends_at": "2026-11-18T18:00:00",
              "capacity": 10, "status": "scheduled"},
    "C-003": {"id": "C-003", "name": "Joga", "trainer_id": "T-001",
              "starts_at": "2026-11-21T09:00:00", "ends_at": "2026-11-21T10:00:00",
              "capacity": 15, "status": "scheduled"},
    "C-004": {"id": "C-004", "name": "Zumba", "trainer_id": "T-001",
              "starts_at": "2026-11-22T10:00:00", "ends_at": "2026-11-22T11:00:00",
              "capacity": 1, "status": "scheduled"},
    "C-009": {"id": "C-009", "name": "Odwołane", "trainer_id": "T-001",
              "starts_at": "2026-11-23T10:00:00", "ends_at": "2026-11-23T11:00:00",
              "capacity": 10, "status": "cancelled"},
}


def membership(membership_id, type_="open", status="active", valid_from="2026-10-01", valid_to="2026-12-31"):
    return {"id": membership_id, "member_id": "U-" + membership_id[2:], "type": type_,
            "valid_from": valid_from, "valid_to": valid_to, "status": status, "suspended_until": None}


MEMBERSHIPS = {
    **{m: membership(m) for m in ("M-001", "M-002", "M-003", "M-004", "M-005", "M-006")},
    "M-010": membership("M-010", type_="morning"),
    "M-011": membership("M-011", type_="gym_only"),
    "M-012": membership("M-012", status="suspended"),
    "M-013": membership("M-013", valid_to="2026-11-19"),
}


class FakeEurekaClient:
    """Zamiennik klienta Eureki: nie łączy się z rejestrem, liczy start() i stop()
    i odpowiada jak Class Service oraz Membership Service."""

    def __init__(self, classes=None, memberships=None, errors=None, responses=None):
        self.classes = CLASSES if classes is None else classes
        self.memberships = MEMBERSHIPS if memberships is None else memberships
        self.errors = errors or {}          # nazwa usługi -> wyjątek
        self.responses = responses or {}    # nazwa usługi -> stała odpowiedź
        self.calls = []
        self.starts = 0
        self.stops = 0

    async def start(self):
        self.starts += 1

    async def stop(self):
        self.stops += 1

    async def do_service(self, app_name, service, return_type=None, timeout=None):
        self.calls.append((app_name, service, return_type, timeout))
        if app_name in self.errors:
            raise self.errors[app_name]
        if app_name in self.responses:
            return self.responses[app_name]
        resource_id = service.rsplit("/", 1)[-1]
        data = {"CLASS-SERVICE": self.classes, "MEMBERSHIP-SERVICE": self.memberships}.get(app_name, {})
        if resource_id in data:
            return dict(data[resource_id])
        raise HTTPError(f"http://{app_name.lower()}{service}", 404, "Not Found", {}, None)


@pytest.fixture
def fake_eureka():
    return FakeEurekaClient()


@pytest.fixture(autouse=True)
def no_real_rabbitmq(monkeypatch):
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
    app = create_app(database_url=db_url, redis_client=fake_redis, now=lambda: NOW, eureka_client=fake_eureka,
                     event_broker=broker)
    with TestClient(app) as test_client:
        yield test_client