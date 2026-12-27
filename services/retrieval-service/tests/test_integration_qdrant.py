"""Opt-in integration test against a REAL Qdrant. Run:
    $env:KLS_INTEGRATION="1"; pytest services/retrieval-service/tests/test_integration_qdrant.py
Verifies the exact filter semantics (owner isolation, document restriction, score threshold)."""
import asyncio
import os
import uuid

import httpx
import pytest

from app.searcher import QdrantSearcher

pytestmark = pytest.mark.skipif(os.environ.get("KLS_INTEGRATION") != "1", reason="set KLS_INTEGRATION=1")
URL = os.environ.get("QDRANT_URL", "http://localhost:6333")
DIMS = 8


def vec(hot):
    v = [0.0] * DIMS
    v[hot] = 1.0
    return v


def test_owner_isolation_document_filter_threshold_and_missing_collection():
    name = f"kls_ret_{uuid.uuid4().hex[:8]}"
    s = QdrantSearcher(URL, name, 10)

    async def go():
        assert await s.search(vec(0), "u1", 5, None, ["d1"]) == []                  # collection absent -> []
        async with httpx.AsyncClient(base_url=URL) as c:
            await c.put(f"/collections/{name}", json={"vectors": {"size": DIMS, "distance": "Cosine"}})
            pts = [{"id": str(uuid.uuid4()), "vector": vec(h), "payload": {"owner_id": o, "document_id": d, "filename": f"{d}.pdf",
                                                                            "chunk_index": 0, "page": 1, "text": f"{o}-{d}"}}
                   for o, d, h in [("u1", "d1", 0), ("u1", "d2", 1), ("u2", "d3", 0)]]
            await c.put(f"/collections/{name}/points", params={"wait": "true"}, json={"points": pts})
        try:
            assert await s.search(vec(0), "u1", 10, None, None) == []              # no saved document scope -> no search
            assert await s.search(vec(0), "u1", 10, None, []) == []
            hits = await s.search(vec(0), "u1", 10, None, ["d1", "d2", "d3"])
            assert {h["payload"]["owner_id"] for h in hits} == {"u1"}              # u2's identical vector never appears
            assert hits[0]["payload"]["text"] == "u1-d1"
            only_d2 = await s.search(vec(0), "u1", 10, None, ["d2"])
            assert [h["payload"]["document_id"] for h in only_d2] == ["d2"]
            assert await s.search(vec(0), "u1", 10, None, ["d3"]) == []             # other user's doc id: nothing
            strict = await s.search(vec(0), "u1", 10, 0.9, ["d1", "d2", "d3"])
            assert [h["payload"]["text"] for h in strict] == ["u1-d1"]              # threshold drops the orthogonal chunk
            assert await s.search(vec(0), "nobody", 10, None, ["d1", "d2", "d3"]) == []
        finally:
            async with httpx.AsyncClient(base_url=URL) as c:
                await c.delete(f"/collections/{name}")
            await s.aclose()

    asyncio.run(go())
