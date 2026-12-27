import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[1]   # services/ingestion-service
ROOT = SERVICE.parents[1]
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from fastapi.testclient import TestClient

from app import dependencies as deps
from app.main import app
from app.repository import MongoJobRepository
from tests.fakes import FakeCollection, FakeMongoClient, FakeQueue

KEY = {"X-Internal-Key": "dev-internal-key-change-me"}


@pytest.fixture
def env():
    class E: ...
    e = E()
    e.col, e.mongo, e.queue = FakeCollection(), FakeMongoClient(), FakeQueue()
    e.repo = MongoJobRepository(e.col, e.mongo)
    app.dependency_overrides[deps.get_repo] = lambda: e.repo
    app.dependency_overrides[deps.get_queue] = lambda: e.queue
    app.state.repo, app.state.queue = e.repo, e.queue
    app.state.storage, app.state.worker_task = None, None
    e.client = TestClient(app, raise_server_exceptions=False)  # no `with`: real lifespan/worker not started
    yield e
    app.dependency_overrides.clear()
    app.state.repo = app.state.queue = None
