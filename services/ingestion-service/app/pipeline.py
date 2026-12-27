"""Ingestion orchestration: S3 get -> extract -> chunk -> embed/store -> status callbacks.
Transient upstream failures (502/503/504) are retried; everything else fails the job with a clear reason."""
import asyncio
import logging
from typing import Awaitable, Callable, Optional

from app.chunker import Chunk, chunk_sections
from app.clients import DocumentClient, EmbeddingClient
from app.config import IngestionSettings
from app.extractors import ExtractionError, extract_text
from app.queue import JobQueue
from app.repository import JobRepository
from shared.common.errors import AppError

logger = logging.getLogger("ingestion")
_TRANSIENT = (502, 503, 504)


class JobCancelled(Exception):
    """The document was deleted while it was being processed."""


class IngestionError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


class IngestionPipeline:
    def __init__(self, repo: JobRepository, storage, docs: DocumentClient, embedding: EmbeddingClient,
                 cfg: IngestionSettings, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.repo, self.storage, self.docs, self.embedding, self.cfg, self.sleep = repo, storage, docs, embedding, cfg, sleep

    # ---------- public ----------
    async def process(self, job_id: str) -> None:
        job = await self.repo.claim(job_id)
        if job is None:  # duplicate queue entry or already handled
            logger.info("Job %s skipped (not queued)", job_id)
            return
        doc_id = job["document_id"]
        logger.info("Job %s started for document %s", job_id, doc_id)
        try:
            stats = await self._run(job)
        except JobCancelled:
            await self._cleanup_vectors(doc_id)
            await self.repo.finish(job_id, "cancelled", error={"code": "document_deleted",
                                                               "message": "Document was deleted during processing"})
            logger.info("Job %s cancelled: document %s no longer exists", job_id, doc_id)
        except IngestionError as exc:
            await self._fail(job, exc.code, exc.message, user_message=exc.message)
        except AppError as exc:
            await self._fail(job, exc.code, exc.message,
                             user_message=f"Processing failed ({exc.code}). Retry with POST /api/v1/documents/{doc_id}/ingest")
        except Exception:
            logger.exception("Job %s crashed", job_id)
            await self._fail(job, "internal_error", "Unexpected error during ingestion",
                             user_message="Unexpected error during processing")
        else:
            await self.repo.finish(job_id, "completed", stats=stats)
            logger.info("Job %s completed: %s", job_id, stats)

    # ---------- steps ----------
    async def _run(self, job: dict) -> dict:
        doc_id = job["document_id"]
        if not await self._retry("status update", lambda: self.docs.set_status(doc_id, "processing")):
            raise JobCancelled()

        try:
            data = await self._retry("download", lambda: self.storage.get(job["storage_key"]))
        except AppError as exc:
            if exc.status_code == 404:
                raise IngestionError("file_not_found", "The stored file could not be found")
            raise

        try:
            extracted = await asyncio.to_thread(extract_text, job["filename"], data, self.cfg)
        except ExtractionError as exc:
            raise IngestionError(exc.code, exc.message)

        chunks = chunk_sections(extracted.sections, self.cfg.chunk_size, self.cfg.chunk_overlap)
        if not chunks:
            raise IngestionError("no_extractable_text", "No text could be extracted from this document")

        await self._retry("embedding", lambda: self._index(job, chunks))

        ok = await self._retry("status update", lambda: self.docs.set_status(
            doc_id, "ready", chunk_count=len(chunks), page_count=extracted.page_count))
        if not ok:
            raise JobCancelled()
        return {"pages": extracted.page_count, "chunks": len(chunks), "characters": extracted.char_count}

    async def _index(self, job: dict, chunks: list[Chunk]) -> None:
        """Replace the document's vectors: delete old ones (re-index), then upsert in batches."""
        doc_id = job["document_id"]
        await self.embedding.delete_vectors(doc_id)
        size = self.cfg.embed_batch_size
        for i in range(0, len(chunks), size):
            batch = [{"index": c.index, "text": c.text, "page": c.page} for c in chunks[i : i + size]]
            await self.embedding.upsert(doc_id, job["owner_id"], job["filename"], batch)

    async def _retry(self, label: str, fn: Callable[[], Awaitable]):
        for attempt in range(1, self.cfg.max_attempts + 1):
            try:
                return await fn()
            except AppError as exc:
                if exc.status_code not in _TRANSIENT or attempt == self.cfg.max_attempts:
                    raise
                logger.warning("%s failed (%s); retry %d/%d", label, exc.code, attempt, self.cfg.max_attempts - 1)
                await self.sleep(self.cfg.retry_delay_seconds * attempt)

    # ---------- failure handling ----------
    async def _cleanup_vectors(self, doc_id: str) -> None:
        try:
            await self.embedding.delete_vectors(doc_id)
        except Exception:
            logger.warning("Could not clean up vectors for %s", doc_id)

    async def _fail(self, job: dict, code: str, message: str, user_message: Optional[str]) -> None:
        doc_id = job["document_id"]
        logger.warning("Job %s failed: %s - %s", job["_id"], code, message)
        await self._cleanup_vectors(doc_id)  # never leave a half-indexed document searchable
        try:
            await self.docs.set_status(doc_id, "failed", detail=user_message)
        except Exception:
            logger.warning("Could not report failure of %s to document-service", doc_id)
        await self.repo.finish(job["_id"], "failed", error={"code": code, "message": message})


class Worker:
    """Single in-process consumer. Run one ingestion-service replica per queue."""

    def __init__(self, repo: JobRepository, queue: JobQueue, pipeline: IngestionPipeline, poll_timeout: int = 5):
        self.repo, self.queue, self.pipeline, self.poll_timeout = repo, queue, pipeline, poll_timeout

    async def recover(self) -> None:
        for job_id in await self.repo.recover():
            await self.queue.push(job_id)  # duplicates are harmless: claim() is atomic

    async def run(self) -> None:
        while True:  # startup recovery, retried until Mongo/Redis are reachable
            try:
                await self.recover()
                break
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Recovery failed; retrying")
                await asyncio.sleep(2)
        logger.info("Ingestion worker started")
        while True:
            try:
                job_id = await self.queue.pop(self.poll_timeout)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Queue error; retrying")
                await asyncio.sleep(2)
                continue
            if job_id:
                try:
                    await self.pipeline.process(job_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Unhandled error while processing job %s", job_id)
