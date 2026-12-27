import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[1]   # services/embedding-service
ROOT = SERVICE.parents[1]
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from fastapi.testclient import TestClient

from app import dependencies as deps
from app.config import EmbeddingSettings
from app.embedder import Embedder
from app.main import app
from app.vector_store import VectorStore
from shared.common.errors import AppError

KEY = {"X-Internal-Key": "dev-internal-key-change-me"}
DIMS = 4


class FakeLLM:
    """Deterministic fake for llm-service /v1/embed."""

    def __init__(self, dims=DIMS):
        self.calls: list[dict] = []
        self.dims = dims
        self.fail = False

    async def post(self, path, **kw):
        assert path == "/v1/embed"
        if self.fail:
            raise AppError(503, "llm_unavailable", "Cannot reach Ollama")
        self.calls.append(kw["json"])
        texts = kw["json"]["texts"]
        return {"embeddings": [[float(len(t))] * self.dims for t in texts], "model": "nomic-embed-text",
                "provider": "ollama", "dimensions": self.dims}


class FakeStore(VectorStore):
    def __init__(self):
        self.points: dict[str, dict] = {}
        self.upsert_calls = 0
        self.fail = False

    async def ensure_collection(self): ...

    async def upsert(self, points):
        if self.fail:
            raise AppError(503, "vector_store_unavailable", "Cannot reach Qdrant")
        self.upsert_calls += 1
        for p in points:
            self.points[p["id"]] = p

    async def delete_document(self, document_id):
        if self.fail:
            raise AppError(503, "vector_store_unavailable", "Cannot reach Qdrant")
        self.points = {k: v for k, v in self.points.items() if v["payload"]["document_id"] != document_id}

    async def info(self):
        return {"collection": "document_chunks", "exists": True, "points_count": len(self.points), "dimensions": DIMS}

    async def ping(self):
        return True


@pytest.fixture
def env():
    class E: ...
    e = E()
    e.llm, e.store = FakeLLM(), FakeStore()
    e.cfg = EmbeddingSettings(embedding_dimensions=DIMS, embed_batch_size=3, upsert_batch_size=2)
    e.embedder = Embedder(e.llm, DIMS, e.cfg.embed_batch_size)
    app.dependency_overrides[deps.get_embedder] = lambda: e.embedder
    app.dependency_overrides[deps.get_store] = lambda: e.store
    app.dependency_overrides[deps.get_cfg] = lambda: e.cfg
    e.client = TestClient(app, raise_server_exceptions=False)
    yield e
    app.dependency_overrides.clear()
