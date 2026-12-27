"""Job persistence (MongoDB `ingestion_jobs`)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Optional

from pymongo import ReturnDocument

ACTIVE = ["queued", "processing"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobRepository(ABC):
    @abstractmethod
    async def ensure_indexes(self) -> None: ...
    @abstractmethod
    async def create(self, job: dict) -> dict: ...
    @abstractmethod
    async def get(self, job_id: str) -> Optional[dict]: ...
    @abstractmethod
    async def find_active(self, document_id: str) -> Optional[dict]: ...
    @abstractmethod
    async def list_for_document(self, document_id: str, limit: int) -> list[dict]: ...
    @abstractmethod
    async def claim(self, job_id: str) -> Optional[dict]:
        """Atomically queued -> processing (attempts += 1). None if the job is missing or already claimed."""
    @abstractmethod
    async def finish(self, job_id: str, status: str, error: Optional[dict] = None, stats: Optional[dict] = None) -> None: ...
    @abstractmethod
    async def recover(self) -> list[str]:
        """After a restart: processing -> queued; returns ids of every queued job (oldest first)."""
    @abstractmethod
    async def ping(self) -> bool: ...


class MongoJobRepository(JobRepository):
    def __init__(self, collection, client=None):
        self.col = collection
        self.client = client
        self._indexed = False

    async def ensure_indexes(self) -> None:
        if not self._indexed:
            await self.col.create_index([("document_id", 1), ("created_at", -1)], name="doc_created")
            await self.col.create_index("status", name="status")
            self._indexed = True

    async def create(self, job: dict) -> dict:
        await self.ensure_indexes()
        await self.col.insert_one(job)
        return job

    async def get(self, job_id):
        return await self.col.find_one({"_id": job_id})

    async def find_active(self, document_id):
        return await self.col.find_one({"document_id": document_id, "status": {"$in": ACTIVE}})

    async def list_for_document(self, document_id, limit):
        return await self.col.find({"document_id": document_id}).sort("created_at", -1).limit(limit).to_list(length=limit)

    async def claim(self, job_id):
        now = utcnow()
        return await self.col.find_one_and_update(
            {"_id": job_id, "status": "queued"},
            {"$set": {"status": "processing", "started_at": now, "updated_at": now}, "$inc": {"attempts": 1}},
            return_document=ReturnDocument.AFTER,
        )

    async def finish(self, job_id, status, error=None, stats=None):
        now = utcnow()
        await self.col.find_one_and_update(
            {"_id": job_id},
            {"$set": {"status": status, "error": error, "stats": stats, "finished_at": now, "updated_at": now}},
        )

    async def recover(self):
        await self.col.update_many({"status": "processing"}, {"$set": {"status": "queued", "updated_at": utcnow()}})
        jobs = await self.col.find({"status": "queued"}).sort("created_at", 1).to_list(length=None)
        return [j["_id"] for j in jobs]

    async def ping(self) -> bool:
        await self.client.admin.command("ping")
        return True
