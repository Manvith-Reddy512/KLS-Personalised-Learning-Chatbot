"""Persistence for document metadata. Routers use DocumentRepository only."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Optional

from pymongo import ReturnDocument


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DocumentRepository(ABC):
    @abstractmethod
    async def ensure_indexes(self) -> None: ...
    @abstractmethod
    async def create(self, doc: dict) -> dict: ...
    @abstractmethod
    async def get(self, doc_id: str, owner_id: Optional[str] = None, include_deleting: bool = False) -> Optional[dict]: ...
    @abstractmethod
    async def find_by_hash(self, owner_id: str, sha256: str) -> Optional[dict]: ...
    @abstractmethod
    async def list(self, owner_id: str, status: Optional[str], limit: int, offset: int) -> tuple[list[dict], int]: ...
    @abstractmethod
    async def update_fields(self, doc_id: str, owner_id: str, fields: dict[str, Any]) -> Optional[dict]: ...
    @abstractmethod
    async def update_status(
        self, doc_id: str, status: str, detail: Optional[str] = None, fields: Optional[dict] = None,
        only_if_in: Optional[list[str]] = None, not_in: Optional[list[str]] = None,
    ) -> Optional[dict]:
        """Conditional status change; returns the new doc, or None if the document is missing
        or the condition (current status in only_if_in / not in not_in) is not met."""
    @abstractmethod
    async def delete(self, doc_id: str) -> None: ...
    @abstractmethod
    async def ping(self) -> bool: ...


class MongoDocumentRepository(DocumentRepository):
    def __init__(self, collection, client=None):
        self.col = collection
        self.client = client
        self._indexed = False

    async def ensure_indexes(self) -> None:
        if not self._indexed:
            await self.col.create_index([("owner_id", 1), ("created_at", -1)], name="owner_created")
            await self.col.create_index([("owner_id", 1), ("sha256", 1)], name="owner_sha256")
            self._indexed = True

    async def create(self, doc: dict) -> dict:
        await self.ensure_indexes()  # retried here if Mongo was down at startup
        await self.col.insert_one(doc)
        return doc

    async def get(self, doc_id, owner_id=None, include_deleting=False):
        flt: dict = {"_id": doc_id}
        if owner_id is not None:
            flt["owner_id"] = owner_id
        if not include_deleting:
            flt["status"] = {"$ne": "deleting"}
        return await self.col.find_one(flt)

    async def find_by_hash(self, owner_id, sha256):
        return await self.col.find_one({"owner_id": owner_id, "sha256": sha256, "status": {"$ne": "deleting"}})

    async def list(self, owner_id, status, limit, offset):
        flt: dict = {"owner_id": owner_id, "status": status if status else {"$ne": "deleting"}}
        total = await self.col.count_documents(flt)
        items = await self.col.find(flt).sort("created_at", -1).skip(offset).limit(limit).to_list(length=limit)
        return items, total

    async def update_fields(self, doc_id, owner_id, fields):
        return await self.col.find_one_and_update(
            {"_id": doc_id, "owner_id": owner_id, "status": {"$ne": "deleting"}},
            {"$set": {**fields, "updated_at": utcnow()}},
            return_document=ReturnDocument.AFTER,
        )

    async def update_status(self, doc_id, status, detail=None, fields=None, only_if_in=None, not_in=None):
        cond: dict = {}
        if only_if_in:
            cond["$in"] = only_if_in
        if not_in:
            cond["$nin"] = not_in
        flt: dict = {"_id": doc_id}
        if cond:
            flt["status"] = cond
        now = utcnow()
        changes = {"status": status, "status_detail": detail, "updated_at": now, **(fields or {})}
        if status == "ready":
            changes["ready_at"] = now
        return await self.col.find_one_and_update(flt, {"$set": changes}, return_document=ReturnDocument.AFTER)

    async def delete(self, doc_id):
        await self.col.delete_one({"_id": doc_id})

    async def ping(self) -> bool:
        await self.client.admin.command("ping")
        return True
