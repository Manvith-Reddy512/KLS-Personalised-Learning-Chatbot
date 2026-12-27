import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[1]   # services/chat-orchestrator-service
ROOT = SERVICE.parents[1]
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from fastapi.testclient import TestClient

from app import dependencies as deps
from app.config import ChatSettings
from app.main import app
from app.rag import RagPipeline
from app.repository import MongoChatRepository
from tests.fakes import (FakeCollection, FakeContext, FakeDocuments, FakeLLM, FakeMongoClient, FakeRetrieval, FakeUsers)

A = {"Authorization": "Bearer tokA"}
B = {"Authorization": "Bearer tokB"}
HIT1 = {"chunk_id": "c1", "document_id": "d1", "filename": "bio.pdf", "page": 2, "chunk_index": 0, "score": 0.9,
        "text": "Mitochondria produce ATP."}
HIT2 = {"chunk_id": "c2", "document_id": "d1", "filename": "bio.pdf", "page": 3, "chunk_index": 1, "score": 0.7,
        "text": "Cells divide by mitosis."}


@pytest.fixture
def env():
    class E: ...
    e = E()
    e.convs, e.msgs, e.mongo = FakeCollection(), FakeCollection(), FakeMongoClient()
    e.repo = MongoChatRepository(e.convs, e.msgs, e.mongo)
    e.retrieval, e.context, e.llm = FakeRetrieval(), FakeContext(), FakeLLM()
    e.documents = FakeDocuments()
    e.retrieval.hits = [HIT1, HIT2]
    e.cfg = ChatSettings()
    e.rag = RagPipeline(e.retrieval, e.context, e.llm, e.cfg)
    ov = app.dependency_overrides
    ov[deps.get_repo] = lambda: e.repo
    ov[deps.get_users] = lambda: FakeUsers()
    ov[deps.get_documents] = lambda: e.documents
    ov[deps.get_rag] = lambda: e.rag
    ov[deps.get_llm] = lambda: e.llm
    ov[deps.get_cfg] = lambda: e.cfg
    app.state.repo = e.repo
    e.client = TestClient(app, raise_server_exceptions=False)  # no `with`: skips the real lifespan
    e.ask = lambda msg, headers=A, **kw: e.client.post("/api/v1/chat/messages", headers=headers, json={"message": msg, **kw})
    yield e
    ov.clear()
    app.state.repo = None
