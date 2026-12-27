import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[1]   # services/retrieval-service
ROOT = SERVICE.parents[1]
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from fastapi.testclient import TestClient

from app import dependencies as deps
from app.main import app
from app.searcher import Searcher
from shared.common.errors import AppError

KEY = {"X-Internal-Key": "dev-internal-key-change-me"}


class FakeEmbedder:
    def __init__(self):
        self.queries, self.fail = [], False

    async def embed_query(self, text):
        if self.fail:
            raise AppError(503, "llm_unavailable", "Cannot reach Ollama")
        self.queries.append(text)
        return [0.1, 0.2, 0.3]


class FakeSearcher(Searcher):
    def __init__(self):
        self.calls, self.results, self.fail = [], [], False

    async def search(self, vector, owner_id, top_k, min_score, document_ids):
        if self.fail:
            raise AppError(503, "vector_store_unavailable", "Cannot reach Qdrant")
        self.calls.append({"vector": vector, "owner_id": owner_id, "top_k": top_k, "min_score": min_score,
                           "document_ids": document_ids})
        return self.results

    async def ping(self):
        return True


@pytest.fixture
def env():
    class E: ...
    e = E()
    e.embedder, e.searcher = FakeEmbedder(), FakeSearcher()
    app.dependency_overrides[deps.get_embedder] = lambda: e.embedder
    app.dependency_overrides[deps.get_searcher] = lambda: e.searcher
    e.client = TestClient(app, raise_server_exceptions=False)
    yield e
    app.dependency_overrides.clear()
