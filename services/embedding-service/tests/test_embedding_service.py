"""Offline tests. Run from the project root:  pytest services/embedding-service/tests"""
import asyncio
import json

import httpx
import pytest

from app.embedder import Embedder
from app.vector_store import QdrantVectorStore, point_id
from shared.common.errors import AppError
from tests.conftest import DIMS, KEY, FakeLLM

V = "/api/v1"


def err(r):
    return r.json()["error"]


# ---------------- point ids ----------------
def test_point_ids_are_deterministic_and_unique():
    assert point_id("doc1", 0) == point_id("doc1", 0)
    assert len({point_id("doc1", i) for i in range(100)} | {point_id("doc2", 0)}) == 101


# ---------------- Embedder ----------------
def test_embedder_batches_and_preserves_order():
    llm = FakeLLM()
    vecs, model = asyncio.run(Embedder(llm, DIMS, 3).embed(["a", "bb", "ccc", "dddd", "eeeee"], "query"))
    assert [c["texts"] for c in llm.calls] == [["a", "bb", "ccc"], ["dddd", "eeeee"]]
    assert all(c["input_type"] == "query" for c in llm.calls)
    assert [v[0] for v in vecs] == [1.0, 2.0, 3.0, 4.0, 5.0] and model == "nomic-embed-text"


def test_embedder_rejects_wrong_dimensions_and_counts():
    with pytest.raises(AppError) as e:
        asyncio.run(Embedder(FakeLLM(dims=3), DIMS, 8).embed(["a"], "document"))
    assert e.value.code == "dimension_mismatch" and "expected 4" in e.value.message

    class Short:
        async def post(self, path, **kw):
            return {"embeddings": [[0.0] * DIMS], "model": "m"}

    with pytest.raises(AppError) as e:
        asyncio.run(Embedder(Short(), DIMS, 8).embed(["a", "b"], "document"))
    assert e.value.code == "embedding_failed"


# ---------------- API ----------------
def test_internal_key_required_everywhere(env):
    for method, path, body in [("post", f"{V}/embeddings", {"texts": ["a"]}),
                               ("post", f"{V}/vectors/upsert", {}),
                               ("delete", f"{V}/vectors/documents/d1", None),
                               ("get", f"{V}/collection", None)]:
        r = getattr(env.client, method)(path, **({"json": body} if body is not None else {}))
        assert r.status_code == 401 and err(r)["code"] == "invalid_internal_key", path
    assert env.client.get("/health").status_code == 200  # ops endpoints stay open


def test_embeddings_endpoint(env):
    r = env.client.post(f"{V}/embeddings", headers=KEY, json={"texts": ["hello", "hi"], "input_type": "query"})
    j = r.json()
    assert r.status_code == 200 and j["dimensions"] == DIMS and j["model"] == "nomic-embed-text"
    assert len(j["embeddings"]) == 2 and env.llm.calls[0]["input_type"] == "query"


@pytest.mark.parametrize("body", [{"texts": []}, {"texts": [""]}, {"texts": ["a"], "input_type": "x"}, {"texts": ["a"] * 257}, {}])
def test_embeddings_validation(env, body):
    r = env.client.post(f"{V}/embeddings", headers=KEY, json=body)
    assert r.status_code == 422 and err(r)["code"] == "validation_error"


def test_embeddings_llm_down_returns_503(env):
    env.llm.fail = True
    r = env.client.post(f"{V}/embeddings", headers=KEY, json={"texts": ["a"]})
    assert r.status_code == 503 and err(r)["code"] == "llm_unavailable"


def chunks(n, doc="doc1"):
    return {"document_id": doc, "owner_id": "u1", "filename": "a.pdf",
            "chunks": [{"index": i, "text": f"chunk {i}", "page": i + 1} for i in range(n)]}


def test_upsert_stores_points_with_payload_and_batches(env):
    r = env.client.post(f"{V}/vectors/upsert", headers=KEY, json=chunks(5))
    assert r.status_code == 200 and r.json() == {"document_id": "doc1", "upserted": 5, "model": "nomic-embed-text", "dimensions": DIMS}
    assert env.store.upsert_calls == 3                        # 5 points, batch size 2
    assert all(c["input_type"] == "document" for c in env.llm.calls)
    p = env.store.points[point_id("doc1", 2)]
    assert p["payload"] == {"document_id": "doc1", "owner_id": "u1", "filename": "a.pdf", "chunk_index": 2,
                            "page": 3, "text": "chunk 2"} and len(p["vector"]) == DIMS


def test_upsert_is_idempotent_and_delete_is_scoped(env):
    for _ in range(2):
        env.client.post(f"{V}/vectors/upsert", headers=KEY, json=chunks(3))
    env.client.post(f"{V}/vectors/upsert", headers=KEY, json=chunks(2, doc="doc2"))
    assert len(env.store.points) == 5
    r = env.client.delete(f"{V}/vectors/documents/doc1", headers=KEY)
    assert r.status_code == 200 and r.json()["deleted"] is True
    assert {p["payload"]["document_id"] for p in env.store.points.values()} == {"doc2"}
    assert env.client.delete(f"{V}/vectors/documents/ghost", headers=KEY).status_code == 200   # idempotent
    assert env.client.get(f"{V}/collection", headers=KEY).json()["points_count"] == 2


@pytest.mark.parametrize("mutate", [
    lambda b: b.update(chunks=[]), lambda b: b["chunks"][0].update(index=-1),
    lambda b: b["chunks"][0].update(page=0), lambda b: b["chunks"][0].update(text=""), lambda b: b.pop("owner_id"),
])
def test_upsert_validation(env, mutate):
    body = chunks(2)
    mutate(body)
    assert env.client.post(f"{V}/vectors/upsert", headers=KEY, json=body).status_code == 422


def test_upsert_store_failure_maps_to_503(env):
    env.store.fail = True
    r = env.client.post(f"{V}/vectors/upsert", headers=KEY, json=chunks(1))
    assert r.status_code == 503 and err(r)["code"] == "vector_store_unavailable"


def test_health_ready_metrics_and_docs(env):
    assert env.client.get("/health").json()["status"] == "ok"
    assert env.client.get("/metrics").status_code == 200
    spec = env.client.get("/openapi.json").json()
    assert "/api/v1/vectors/upsert" in spec["paths"] and spec["info"]["title"] == "KLS Embedding Service"


# ---------------- Qdrant REST client (httpx MockTransport) ----------------
class QdrantMock:
    def __init__(self, exists=False, size=DIMS):
        self.exists, self.size, self.requests = exists, size, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        self.requests.append((req.method, req.url.path, dict(req.url.params), body))
        path = req.url.path
        if path.endswith("/exists"):
            return httpx.Response(200, json={"result": {"exists": self.exists}})
        if req.method == "GET" and path == "/collections/chunks":
            return httpx.Response(200, json={"result": {"points_count": 7, "config": {"params": {"vectors": {"size": self.size, "distance": "Cosine"}}}}})
        return httpx.Response(200, json={"result": True, "status": "ok"})


def store(mock, dims=DIMS):
    return QdrantVectorStore("http://qdrant:6333", "chunks", dims, 5, transport=httpx.MockTransport(mock))


def test_qdrant_creates_collection_and_indexes_once():
    mock = QdrantMock(exists=False)
    s = store(mock)
    asyncio.run(s.ensure_collection())
    asyncio.run(s.ensure_collection())                        # cached
    create = [r for r in mock.requests if r[0] == "PUT" and r[1] == "/collections/chunks"]
    assert create[0][3] == {"vectors": {"size": DIMS, "distance": "Cosine"}} and len(create) == 1
    idx = [r[3] for r in mock.requests if r[1].endswith("/index")]
    assert idx == [{"field_name": "document_id", "field_schema": "keyword"}, {"field_name": "owner_id", "field_schema": "keyword"}]


def test_qdrant_existing_collection_is_reused_and_size_mismatch_rejected():
    mock = QdrantMock(exists=True)
    asyncio.run(store(mock).ensure_collection())
    assert not [r for r in mock.requests if r[0] == "PUT" and r[1] == "/collections/chunks"]
    with pytest.raises(AppError) as e:
        asyncio.run(store(QdrantMock(exists=True, size=1024)).ensure_collection())
    assert e.value.status_code == 409 and e.value.code == "collection_dimension_mismatch"


def test_qdrant_upsert_delete_and_info_requests():
    mock = QdrantMock(exists=True)
    s = store(mock)
    pts = [{"id": "x", "vector": [0.1] * DIMS, "payload": {"document_id": "d"}}]
    asyncio.run(s.upsert(pts))
    asyncio.run(s.delete_document("d"))
    info = asyncio.run(s.info())
    up = next(r for r in mock.requests if r[0] == "PUT" and r[1].endswith("/points"))
    assert up[2] == {"wait": "true"} and up[3] == {"points": pts}
    dl = next(r for r in mock.requests if r[1].endswith("/points/delete"))
    assert dl[3] == {"filter": {"must": [{"key": "document_id", "match": {"value": "d"}}]}}
    assert info == {"collection": "chunks", "exists": True, "points_count": 7, "dimensions": DIMS}


def test_qdrant_error_mapping():
    def down(req):
        raise httpx.ConnectError("x")

    def slow(req):
        raise httpx.ReadTimeout("x")

    for handler, code, status in [(down, "vector_store_unavailable", 503), (slow, "vector_store_timeout", 504),
                                  (lambda r: httpx.Response(500, text="boom"), "vector_store_error", 502)]:
        with pytest.raises(AppError) as e:
            asyncio.run(store(handler).upsert([]))
        assert (e.value.status_code, e.value.code) == (status, code)
    assert asyncio.run(store(down).ping()) is False
    assert asyncio.run(store(lambda r: httpx.Response(200)).ping()) is True
