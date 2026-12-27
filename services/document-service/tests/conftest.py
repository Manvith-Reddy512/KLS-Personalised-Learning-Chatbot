import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[1]   # services/document-service
ROOT = SERVICE.parents[1]
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from fastapi.testclient import TestClient

from app import dependencies as deps
from app.config import DocumentSettings
from app.main import app
from app.repository import MongoDocumentRepository
from tests.fakes import (FakeCollection, FakeEmbedding, FakeIngestion, FakeMongoClient, FakeStorage, FakeUsers)

A = {"Authorization": "Bearer tokA"}
B = {"Authorization": "Bearer tokB"}


class Env:
    """Everything a test may want to inspect."""


@pytest.fixture
def env():
    e = Env()
    e.col, e.mongo = FakeCollection(), FakeMongoClient()
    e.repo = MongoDocumentRepository(e.col, e.mongo)
    e.storage, e.ingestion, e.embedding = FakeStorage(), FakeIngestion(), FakeEmbedding()
    e.cfg = DocumentSettings(max_upload_mb=1)
    ov = app.dependency_overrides
    ov[deps.get_repo] = lambda: e.repo
    ov[deps.get_storage] = lambda: e.storage
    ov[deps.get_users] = lambda: FakeUsers()
    ov[deps.get_ingestion] = lambda: e.ingestion
    ov[deps.get_embedding] = lambda: e.embedding
    ov[deps.get_cfg] = lambda: e.cfg
    app.state.repo, app.state.storage = e.repo, e.storage
    e.client = TestClient(app, raise_server_exceptions=False)  # no `with`: skips the real lifespan
    yield e
    ov.clear()
    app.state.repo = app.state.storage = None
