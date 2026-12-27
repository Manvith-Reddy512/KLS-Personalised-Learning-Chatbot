"""Similarity search over Qdrant's REST API. Every query is filtered by owner_id (user isolation)."""
import logging
from abc import ABC, abstractmethod
from typing import Optional

import httpx

from shared.common.errors import AppError

logger = logging.getLogger("retrieval.qdrant")


class Searcher(ABC):
    @abstractmethod
    async def search(self, vector: list[float], owner_id: str, top_k: int, min_score: Optional[float],
                     document_ids: Optional[list[str]]) -> list[dict]: ...
    @abstractmethod
    async def ping(self) -> bool: ...
    async def aclose(self) -> None: ...


class QdrantSearcher(Searcher):
    def __init__(self, base_url: str, collection: str, timeout: float,
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        self.collection = collection
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)

    async def search(self, vector, owner_id, top_k, min_score, document_ids):
        if not document_ids:
            return []
        must: list[dict] = [{"key": "owner_id", "match": {"value": owner_id}}]
        if document_ids:
            must.append({"key": "document_id", "match": {"any": document_ids}})
        body: dict = {"vector": vector, "limit": top_k, "with_payload": True, "filter": {"must": must}}
        if min_score is not None:
            body["score_threshold"] = min_score
        try:
            r = await self._client.post(f"/collections/{self.collection}/points/search", json=body)
        except httpx.TimeoutException:
            raise AppError(504, "vector_store_timeout", "Qdrant timed out")
        except httpx.HTTPError:
            raise AppError(503, "vector_store_unavailable", "Cannot reach Qdrant")
        if r.status_code == 404:  # collection does not exist yet: nothing has been ingested
            return []
        if r.status_code >= 400:
            logger.error("Qdrant search -> %s %s", r.status_code, r.text[:300])
            raise AppError(502, "vector_store_error", f"Qdrant returned HTTP {r.status_code}")
        return r.json().get("result", [])

    async def ping(self) -> bool:
        try:
            return (await self._client.get("/healthz", timeout=2.0)).status_code < 400
        except httpx.HTTPError:
            return False

    async def aclose(self) -> None:
        await self._client.aclose()
