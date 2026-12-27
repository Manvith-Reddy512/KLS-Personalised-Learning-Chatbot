from typing import Annotated, Optional

from pydantic import BaseModel, Field

DocId = Annotated[str, Field(min_length=1, max_length=64)]


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    owner_id: str = Field(min_length=1, max_length=64, description="Only this user's documents are searched")
    top_k: Optional[int] = Field(None, ge=1, le=100, description="Defaults to the service setting (6)")
    min_score: Optional[float] = Field(None, ge=-1.0, le=1.0, description="Cosine similarity threshold")
    document_ids: list[DocId] = Field(default_factory=list, max_length=50, description="Required allow-list; empty means no documents")


class SearchHit(BaseModel):
    chunk_id: str
    document_id: str
    filename: str
    page: Optional[int] = None
    chunk_index: Optional[int] = None
    text: str
    score: float


class SearchResponse(BaseModel):
    query: str
    count: int
    results: list[SearchHit]
