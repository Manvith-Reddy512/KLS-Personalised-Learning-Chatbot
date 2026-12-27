import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[2]   # services/user-service
ROOT = SERVICE.parents[1]                                # project root (contains shared/)
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from fastapi.testclient import TestClient

from app.config import UserServiceSettings, get_user_settings
from app.dependencies import get_repo
from app.main import app
from app.tests.fakes import InMemoryUserRepository

TEST_SECRET = "test-secret-key-that-is-at-least-32-chars-long"


@pytest.fixture
def cfg() -> UserServiceSettings:
    return UserServiceSettings(jwt_secret=TEST_SECRET, bcrypt_rounds=4)  # rounds=4: fast tests


@pytest.fixture
def repo():
    return InMemoryUserRepository()


@pytest.fixture
def client(repo, cfg):
    app.state.repo = repo
    app.dependency_overrides[get_user_settings] = lambda: cfg
    app.dependency_overrides[get_repo] = lambda: repo
    yield TestClient(app, raise_server_exceptions=False)  # no `with`: skips the Mongo lifespan
    app.dependency_overrides.clear()
    app.state.repo = None


CREDS = {"email": "Student@Example.com", "password": "StrongPass123", "full_name": "Test Student"}


@pytest.fixture
def registered(client):
    r = client.post("/api/v1/auth/register", json=CREDS)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def auth(client, registered):
    r = client.post("/api/v1/auth/login", json={"email": CREDS["email"], "password": CREDS["password"]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
