from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

Text = Annotated[str, Field(min_length=1, max_length=20000)]


class EmbedTextsRequest(BaseModel):
    texts: list[Text] = Field(min_length=1, max_length=256)
    input_type: Literal["document", "query"] = Field(
        "document", description="Use 'query' for search questions and 'document' for passages to index")


class EmbedTextsResponse(BaseModel):
    embeddings: list[list[float]]
    model: str
    dimensions: int


class ChunkIn(BaseModel):
    index: int = Field(ge=0, description="Position of the chunk inside the document")
    text: Text
    page: Optional[int] = Field(None, ge=1, description="Page or slide number, when known")


class UpsertRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=64)
    owner_id: str = Field(min_length=1, max_length=64)
    filename: str = Field(min_length=1, max_length=255)
    chunks: list[ChunkIn] = Field(min_length=1, max_length=500)


class UpsertResponse(BaseModel):
    document_id: str
    upserted: int
    model: str
    dimensions: int


class DeleteResponse(BaseModel):
    document_id: str
    deleted: bool = True


class CollectionInfo(BaseModel):
    collection: str
    exists: bool
    points_count: int = 0
    dimensions: Optional[int] = None
    expected_dimensions: int
