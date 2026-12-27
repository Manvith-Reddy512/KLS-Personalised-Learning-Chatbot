"""Thin wrappers over the shared ServiceClient for the services this one talks to."""
from typing import Any

from shared.common.http import ServiceClient
from shared.common.internal import internal_headers


class UserClient:
    """Authenticates callers by asking user-service who owns the bearer token."""

    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("user-service", base_url, timeout)

    async def me(self, authorization: str) -> dict:
        return await self._c.get("/api/v1/users/me", headers={"Authorization": authorization})


class IngestionClient:
    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("ingestion-service", base_url, timeout)

    async def create_job(self, doc: dict) -> dict[str, Any]:
        payload = {
            "document_id": doc["_id"], "owner_id": doc["owner_id"], "filename": doc["filename"],
            "content_type": doc["content_type"], "storage_key": doc["storage_key"],
        }
        return await self._c.post("/api/v1/jobs", json=payload, headers=internal_headers())


class EmbeddingClient:
    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("embedding-service", base_url, timeout)

    async def delete_vectors(self, document_id: str) -> dict[str, Any]:
        return await self._c.request("DELETE", f"/api/v1/vectors/documents/{document_id}", headers=internal_headers())
