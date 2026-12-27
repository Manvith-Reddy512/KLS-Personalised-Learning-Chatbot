from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, field_validator

DocStatus = Literal["uploaded", "queued", "processing", "ready", "failed"]
_Tag = Annotated[str, Field(min_length=1, max_length=40)]


def clean_tags(values: list[str]) -> list[str]:
    """Trim, drop blanks, de-duplicate case-insensitively (first spelling wins)."""
    seen, out = set(), []
    for v in values:
        v = v.strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


class DocumentOut(BaseModel):
    id: str
    title: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    description: Optional[str] = None
    tags: list[str] = []
    status: DocStatus = Field(description="uploaded → queued → processing → ready | failed")
    status_detail: Optional[str] = None
    chunk_count: Optional[int] = None
    page_count: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    ready_at: Optional[datetime] = None


class DocumentList(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class DocumentUpdate(BaseModel):
    """Partial update: omitted/null fields are left unchanged."""

    title: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=1000)
    tags: Optional[list[_Tag]] = Field(None, max_length=20)

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Title must not be blank")
        return v.strip() if v else v

    @field_validator("tags")
    @classmethod
    def tidy_tags(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return None if v is None else clean_tags(v)


class StatusUpdate(BaseModel):
    """Internal: sent by ingestion-service."""

    status: Literal["processing", "ready", "failed"]
    detail: Optional[str] = Field(None, max_length=500)
    chunk_count: Optional[int] = Field(None, ge=0)
    page_count: Optional[int] = Field(None, ge=0)


def to_out(doc: dict) -> DocumentOut:
    return DocumentOut(
        id=doc["_id"], title=doc["title"], filename=doc["filename"], content_type=doc["content_type"],
        size_bytes=doc["size_bytes"], sha256=doc["sha256"], description=doc.get("description"),
        tags=doc.get("tags", []), status=doc["status"], status_detail=doc.get("status_detail"),
        chunk_count=doc.get("chunk_count"), page_count=doc.get("page_count"),
        created_at=doc["created_at"], updated_at=doc["updated_at"], ready_at=doc.get("ready_at"),
    )
