from typing import Any, Optional

from shared.common.errors import AppError
from shared.common.http import ServiceClient
from shared.common.internal import internal_headers


class DocumentClient:
    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("document-service", base_url, timeout)

    async def set_status(self, document_id: str, status: str, detail: Optional[str] = None,
                         chunk_count: Optional[int] = None, page_count: Optional[int] = None) -> bool:
        """Returns False when the document is gone or being deleted (the job should stop and clean up)."""
        body = {"status": status, "detail": detail, "chunk_count": chunk_count, "page_count": page_count}
        try:
            await self._c.request("PATCH", f"/internal/v1/documents/{document_id}/status",
                                  json={k: v for k, v in body.items() if v is not None}, headers=internal_headers())
            return True
        except AppError as exc:
            if exc.status_code in (404, 409):
                return False
            raise


class EmbeddingClient:
    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("embedding-service", base_url, timeout)

    async def delete_vectors(self, document_id: str) -> None:
        await self._c.request("DELETE", f"/api/v1/vectors/documents/{document_id}", headers=internal_headers())

    async def upsert(self, document_id: str, owner_id: str, filename: str, chunks: list[dict[str, Any]]) -> None:
        await self._c.post("/api/v1/vectors/upsert", headers=internal_headers(),
                           json={"document_id": document_id, "owner_id": owner_id, "filename": filename, "chunks": chunks})
