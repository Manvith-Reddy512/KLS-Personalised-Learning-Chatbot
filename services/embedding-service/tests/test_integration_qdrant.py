"""Opt-in integration test against a REAL Qdrant. Run:
    $env:KLS_INTEGRATION="1"; pytest services/embedding-service/tests/test_integration_qdrant.py
Uses QDRANT_URL (default http://localhost:6333, published by docker compose) and a throw-away collection."""
import asyncio
import os
import uuid

import httpx
import pytest

from app.vector_store import QdrantVectorStore, point_id
from shared.common.errors import AppError

pytestmark = pytest.mark.skipif(os.environ.get("KLS_INTEGRATION") != "1", reason="set KLS_INTEGRATION=1")
URL = os.environ.get("QDRANT_URL", "http://localhost:6333")
DIMS = 768


def vec(hot: int) -> list[float]:
    v = [0.0] * DIMS
    v[hot] = 1.0
    return v


def test_collection_lifecycle_search_and_delete():
    name = f"kls_it_{uuid.uuid4().hex[:8]}"
    store = QdrantVectorStore(URL, name, DIMS, 30)

    async def go():
        try:
            assert await store.ping() is True
            assert (await store.info())["exists"] is False
            pts = [{"id": point_id(doc, i), "vector": vec(i if doc == "docA" else i + 10),
                    "payload": {"document_id": doc, "owner_id": "u1", "filename": "f.pdf", "chunk_index": i,
                                "page": i + 1, "text": f"{doc} chunk {i}"}} for doc in ("docA", "docB") for i in range(3)]
            await store.upsert(pts)
            await store.upsert(pts)                                     # idempotent
            info = await store.info()
            assert info == {"collection": name, "exists": True, "points_count": 6, "dimensions": DIMS}

            async with httpx.AsyncClient(base_url=URL) as c:            # filtered similarity search, as retrieval will do
                r = await c.post(f"/collections/{name}/points/search", json={
                    "vector": vec(1), "limit": 3, "with_payload": True,
                    "filter": {"must": [{"key": "owner_id", "match": {"value": "u1"}}]}})
                top = r.json()["result"][0]
                assert top["payload"]["text"] == "docA chunk 1" and top["payload"]["page"] == 2 and top["score"] > 0.99

            await store.delete_document("docA")
            assert (await store.info())["points_count"] == 3
            await store.delete_document("docA")                         # idempotent
            await store.delete_document("never-existed")

            with pytest.raises(AppError) as e:                          # existing collection, different dimension
                await QdrantVectorStore(URL, name, 1024, 30).ensure_collection()
            assert e.value.code == "collection_dimension_mismatch"
        finally:
            async with httpx.AsyncClient(base_url=URL) as c:
                await c.delete(f"/collections/{name}")
            await store.aclose()

    asyncio.run(go())
