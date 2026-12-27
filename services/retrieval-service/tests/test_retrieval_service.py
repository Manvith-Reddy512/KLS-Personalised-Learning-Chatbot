"""Offline tests. Run from the project root:  pytest services/retrieval-service/tests"""
import asyncio
import json

import httpx
import pytest

from app.searcher import QdrantSearcher
from shared.common.errors import AppError
from tests.conftest import KEY

URL = "/api/v1/search"


def point(i, text="chunk", doc="d1", score=0.8, page=2):
    return {"id": f"id-{i}", "score": score, "payload": {"document_id": doc, "owner_id": "u1", "filename": "a.pdf",
                                                         "chunk_index": i, "page": page, "text": text}}


def err(r):
    return r.json()["error"]


def test_requires_internal_key(env):
    assert env.client.post(URL, json={"query": "q", "owner_id": "u1"}).status_code == 401
    assert env.client.post(URL, json={"query": "q", "owner_id": "u1"}, headers={"X-Internal-Key": "x"}).status_code == 401
    assert env.client.get("/health").status_code == 200


def test_search_embeds_query_filters_by_owner_and_maps_hits(env):
    env.searcher.results = [point(0, "Mitochondria make ATP", score=0.91), point(1, "Cells divide", score=0.7, page=None)]
    r = env.client.post(URL, headers=KEY, json={"query": "what makes ATP?", "owner_id": "u1",
                                                  "min_score": 0.4, "document_ids": ["d1", "d2"], "top_k": 3})
    j = r.json()
    assert r.status_code == 200 and j["count"] == 2 and j["query"] == "what makes ATP?"
    assert j["results"][0] == {"chunk_id": "id-0", "document_id": "d1", "filename": "a.pdf", "page": 2,
                               "chunk_index": 0, "text": "Mitochondria make ATP", "score": 0.91}
    assert j["results"][1]["page"] is None
    assert env.embedder.queries == ["what makes ATP?"]
    assert env.searcher.calls == [{"vector": [0.1, 0.2, 0.3], "owner_id": "u1", "top_k": 3, "min_score": 0.4,
                                   "document_ids": ["d1", "d2"]}]


def test_defaults_and_top_k_cap(env):
    env.client.post(URL, headers=KEY, json={"query": "q", "owner_id": "u1", "document_ids": ["d1"]})
    env.client.post(URL, headers=KEY, json={"query": "q", "owner_id": "u1", "document_ids": ["d1"], "top_k": 100})
    assert [c["top_k"] for c in env.searcher.calls] == [6, 20]
    assert env.searcher.calls[0]["min_score"] is None and env.searcher.calls[0]["document_ids"] == ["d1"]


def test_empty_results_and_malformed_points_are_dropped(env):
    assert env.client.post(URL, headers=KEY, json={"query": "q", "owner_id": "u1", "document_ids": ["d1"]}).json() == {"query": "q", "count": 0, "results": []}
    env.searcher.results = [{"id": "x", "score": 0.9, "payload": {"document_id": "d1"}},        # no text
                            {"id": "y", "score": 0.9, "payload": None}, point(2)]
    assert env.client.post(URL, headers=KEY, json={"query": "q", "owner_id": "u1", "document_ids": ["d1"]}).json()["count"] == 1


@pytest.mark.parametrize("body", [{}, {"query": "q"}, {"owner_id": "u1"}, {"query": "", "owner_id": "u1"},
                                  {"query": "q", "owner_id": ""}, {"query": "q", "owner_id": "u", "min_score": 2},
                                  {"query": "q", "owner_id": "u", "top_k": 0}, {"query": "q" * 2001, "owner_id": "u"},
                                  {"query": "q", "owner_id": "u", "document_ids": ["d"] * 51}])
def test_validation(env, body):
    r = env.client.post(URL, headers=KEY, json=body)
    assert r.status_code == 422 and err(r)["code"] == "validation_error"


def test_upstream_failures_are_reported(env):
    env.embedder.fail = True
    r = env.client.post(URL, headers=KEY, json={"query": "q", "owner_id": "u1", "document_ids": ["d1"]})
    assert r.status_code == 503 and err(r)["code"] == "llm_unavailable"
    env.embedder.fail, env.searcher.fail = False, True
    assert err(env.client.post(URL, headers=KEY, json={"query": "q", "owner_id": "u1", "document_ids": ["d1"]}))["code"] == "vector_store_unavailable"


def test_health_metrics_docs(env):
    assert env.client.get("/metrics").status_code == 200
    assert env.client.get("/openapi.json").json()["info"]["title"] == "KLS Retrieval Service"


# ---------------- Qdrant REST (MockTransport) ----------------
def searcher(handler):
    return QdrantSearcher("http://qdrant:6333", "chunks", 5, transport=httpx.MockTransport(handler))


def test_qdrant_request_shape_owner_filter_always_present():
    seen = []

    def handler(req):
        seen.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"result": [point(0)]})

    s = searcher(handler)
    assert asyncio.run(s.search([0.1], "u1", 5, None, [])) == []
    assert seen == []
    asyncio.run(s.search([0.1], "u1", 3, 0.5, ["d1"]))
    path, scoped = seen[0]
    assert path == "/collections/chunks/points/search"
    assert scoped["score_threshold"] == 0.5
    assert scoped["filter"]["must"] == [{"key": "owner_id", "match": {"value": "u1"}},
                                        {"key": "document_id", "match": {"any": ["d1"]}}]


def test_qdrant_missing_collection_means_no_results_and_errors_are_mapped():
    assert asyncio.run(searcher(lambda r: httpx.Response(404, json={"status": {"error": "Not found"}})).search([0.1], "u", 5, None, ["d1"])) == []

    def down(req):
        raise httpx.ConnectError("x")

    def slow(req):
        raise httpx.ReadTimeout("x")

    for handler, status, code in [(down, 503, "vector_store_unavailable"), (slow, 504, "vector_store_timeout"),
                                  (lambda r: httpx.Response(500, text="boom"), 502, "vector_store_error")]:
        with pytest.raises(AppError) as e:
            asyncio.run(searcher(handler).search([0.1], "u", 5, None, ["d1"]))
        assert (e.value.status_code, e.value.code) == (status, code)
    assert asyncio.run(searcher(down).ping()) is False


def test_empty_document_allowlist_does_not_embed_or_search(env):
    response = env.client.post(URL, headers=KEY, json={"query": "q", "owner_id": "u1", "document_ids": []})
    assert response.status_code == 200 and response.json()["results"] == []
    assert env.embedder.queries == [] and env.searcher.calls == []
