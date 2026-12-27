import logging
import uuid

from fastapi import APIRouter, Depends, Query

from app.dependencies import get_queue, get_repo
from app.queue import JobQueue
from app.repository import JobRepository, utcnow
from app.schemas import JobCreate, JobOut, to_out
from shared.common.errors import AppError
from shared.common.internal import require_internal_key

logger = logging.getLogger("ingestion.api")
router = APIRouter(prefix="/api/v1", tags=["jobs"], dependencies=[Depends(require_internal_key)])


@router.post("/jobs", response_model=JobOut, status_code=202, summary="Queue a document for ingestion",
             description="Called by document-service after an upload. Idempotent per document: if a job is already "
                         "queued or processing it is returned instead of creating a second one. "
                         "Requires the `X-Internal-Key` header.")
async def create_job(body: JobCreate, repo: JobRepository = Depends(get_repo), queue: JobQueue = Depends(get_queue)):
    existing = await repo.find_active(body.document_id)
    if existing:
        return to_out(existing)
    now = utcnow()
    job = {"_id": str(uuid.uuid4()), **body.model_dump(), "status": "queued", "attempts": 0, "error": None,
           "stats": None, "created_at": now, "updated_at": now, "started_at": None, "finished_at": None}
    await repo.create(job)
    try:
        await queue.push(job["_id"])
    except AppError as exc:
        await repo.finish(job["_id"], "failed", error={"code": exc.code, "message": exc.message})
        raise
    logger.info("Job %s queued for document %s", job["_id"], body.document_id)
    return to_out(job)


@router.get("/jobs/{job_id}", response_model=JobOut, summary="Get a job")
async def get_job(job_id: str, repo: JobRepository = Depends(get_repo)):
    job = await repo.get(job_id)
    if job is None:
        raise AppError(404, "job_not_found", "Job not found")
    return to_out(job)


@router.get("/jobs", response_model=list[JobOut], summary="Jobs of a document (newest first)")
async def list_jobs(document_id: str = Query(..., min_length=1, max_length=64), limit: int = Query(10, ge=1, le=100),
                    repo: JobRepository = Depends(get_repo)):
    return [to_out(j) for j in await repo.list_for_document(document_id, limit)]
