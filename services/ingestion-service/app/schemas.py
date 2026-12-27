from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

JobStatus = Literal["queued", "processing", "completed", "failed", "cancelled"]


class JobCreate(BaseModel):
    document_id: str = Field(min_length=1, max_length=64)
    owner_id: str = Field(min_length=1, max_length=64)
    filename: str = Field(min_length=1, max_length=255)
    storage_key: str = Field(min_length=1, max_length=1024)
    content_type: Optional[str] = Field(None, max_length=200)


class JobError(BaseModel):
    code: str
    message: str


class JobStats(BaseModel):
    pages: Optional[int] = None
    chunks: int
    characters: int


class JobOut(BaseModel):
    id: str
    document_id: str
    filename: str
    status: JobStatus
    attempts: int = 0
    error: Optional[JobError] = None
    stats: Optional[JobStats] = None
    created_at: datetime
    updated_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


def to_out(job: dict) -> JobOut:
    return JobOut(
        id=job["_id"], document_id=job["document_id"], filename=job["filename"], status=job["status"],
        attempts=job.get("attempts", 0), error=job.get("error"), stats=job.get("stats"),
        created_at=job["created_at"], updated_at=job["updated_at"],
        started_at=job.get("started_at"), finished_at=job.get("finished_at"),
    )
