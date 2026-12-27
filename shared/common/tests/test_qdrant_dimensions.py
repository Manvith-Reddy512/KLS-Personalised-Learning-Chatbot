import asyncio
import json

import httpx
import pytest

from app.vector_store import QdrantVectorStore
from shared.common.errors import AppError


def test_upsert_rejects_wrong_dimension_before_qdrant_request():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"result": {"exists": False}})
    store = QdrantVectorStore("http://qdrant", "chunks", 3, 2, transport=httpx.MockTransport(handler))
    with pytest.raises(AppError) as exc:
        asyncio.run(store.upsert([{"id": "1", "vector": [0.1, 0.2], "payload": {}}]))
    assert exc.value.code == "dimension_mismatch"
    assert calls == []


def test_collection_dimension_mismatch_does_not_recreate_collection():
    calls = []
    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/exists"):
            return httpx.Response(200, json={"result": {"exists": True}})
        if request.url.path == "/collections/chunks":
            return httpx.Response(200, json={"result": {"config": {"params": {"vectors": {"size": 768}}}}})
        return httpx.Response(500, json={})
    store = QdrantVectorStore("http://qdrant", "chunks", 1024, 2, transport=httpx.MockTransport(handler))
    with pytest.raises(AppError) as exc:
        asyncio.run(store.ensure_collection())
    assert exc.value.code == "collection_dimension_mismatch"
    assert calls == [
        ("GET", "/collections/chunks/exists"),
        ("GET", "/collections/chunks"),
    ]
