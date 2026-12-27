"""Qdrant access over its REST API (httpx). One collection holds every chunk; each point's payload
carries document_id / owner_id so retrieval and deletion can filter on them."""
import asyncio
import logging
import uuid
from abc import ABC, abstractmethod
from typing import Optional

import httpx

from shared.common.errors import AppError

logger = logging.getLogger("embedding.qdrant")
_NS = uuid.UUID("6f1c1f0e-6f43-4a53-9a39-0f6f2a1f2f10")  # fixed namespace -> deterministic point ids


def point_id(document_id: str, chunk_index: int) -> str:
    return str(uuid.uuid5(_NS, f"{document_id}:{chunk_index}"))


class VectorStore(ABC):
    @abstractmethod
    async def ensure_collection(self) -> None: ...
    @abstractmethod
    async def upsert(self, points: list[dict]) -> None: ...
    @abstractmethod
    async def delete_document(self, document_id: str) -> None: ...
    @abstractmethod
    async def info(self) -> dict: ...
    @abstractmethod
    async def ping(self) -> bool: ...
    async def aclose(self) -> None: ...


class QdrantVectorStore(VectorStore):
    def __init__(self, base_url: str, collection: str, dimensions: int, timeout: float,
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        self.collection = collection
        self.dimensions = dimensions
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)
        self._ready = False
        self._lock = asyncio.Lock()

    async def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            r = await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException:
            raise AppError(504, "vector_store_timeout", "Qdrant timed out")
        except httpx.HTTPError:
            raise AppError(503, "vector_store_unavailable", "Cannot reach Qdrant")
        if r.status_code >= 400:
            logger.error("Qdrant %s %s -> %s %s", method, path, r.status_code, r.text[:300])
            raise AppError(502, "vector_store_error", f"Qdrant returned HTTP {r.status_code}")
        return r.json()

    async def ensure_collection(self) -> None:
        if self._ready:
            return
        async with self._lock:
            if self._ready:
                return
            path = f"/collections/{self.collection}"
            exists = (await self._call("GET", f"{path}/exists"))["result"]["exists"]
            if exists:
                size = self._vector_size((await self._call("GET", path))["result"])
                if size != self.dimensions:
                    raise AppError(
                        409, "collection_dimension_mismatch",
                        f"Collection '{self.collection}' has {size}-dimension vectors but EMBEDDING_DIMENSIONS="
                        f"{self.dimensions}. Use a new QDRANT_COLLECTION or recreate the collection and re-ingest.")
            else:
                await self._call("PUT", path, json={"vectors": {"size": self.dimensions, "distance": "Cosine"}})
                logger.info("Created collection %s (%d dims, cosine)", self.collection, self.dimensions)
            for field in ("document_id", "owner_id"):  # keyword indexes make filtered search/delete fast
                await self._call("PUT", f"{path}/index", params={"wait": "true"},
                                 json={"field_name": field, "field_schema": "keyword"})
            self._ready = True

    @staticmethod
    def _vector_size(info: dict) -> Optional[int]:
        vectors = info.get("config", {}).get("params", {}).get("vectors", {})
        return vectors.get("size") if "size" in vectors else None

    async def upsert(self, points: list[dict]) -> None:
        # Fail locally before any network write; Qdrant must never receive a vector from
        # a different provider/model dimension than the collection was created for.
        for point in points:
            vector = point.get("vector")
            if not isinstance(vector, list) or len(vector) != self.dimensions:
                actual = len(vector) if isinstance(vector, list) else "invalid"
                raise AppError(
                    409,
                    "dimension_mismatch",
                    f"Point vector has {actual} dimensions; collection '{self.collection}' expects {self.dimensions}",
                )
        await self.ensure_collection()
        await self._call("PUT", f"/collections/{self.collection}/points", params={"wait": "true"},
                         json={"points": points})

    async def delete_document(self, document_id: str) -> None:
        await self.ensure_collection()
        flt = {"filter": {"must": [{"key": "document_id", "match": {"value": document_id}}]}}
        await self._call("POST", f"/collections/{self.collection}/points/delete", params={"wait": "true"}, json=flt)

    async def info(self) -> dict:
        path = f"/collections/{self.collection}"
        if not (await self._call("GET", f"{path}/exists"))["result"]["exists"]:
            return {"collection": self.collection, "exists": False, "points_count": 0, "dimensions": None}
        result = (await self._call("GET", path))["result"]
        return {"collection": self.collection, "exists": True, "points_count": result.get("points_count") or 0,
                "dimensions": self._vector_size(result)}

    async def ping(self) -> bool:
        try:
            return (await self._client.get("/healthz", timeout=2.0)).status_code < 400
        except httpx.HTTPError:
            return False

    async def aclose(self) -> None:
        await self._client.aclose()
