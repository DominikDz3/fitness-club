from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

NOW = datetime(2026, 11, 30, 12, 0)


@pytest.fixture
def client():
    with TestClient(create_app(now=lambda: NOW)) as test_client:
        yield test_client