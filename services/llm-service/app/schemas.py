from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints

NonEmptyStr = Annotated[str, StringConstraints(min_length=1, max_length=20000)]


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class GenerateRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1)
    temperature: float = Field(0.2, ge=0.0, le=2.0)
    max_tokens: Optional[int] = Field(None, ge=1, le=8192)


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class GenerateResponse(BaseModel):
    content: str
    provider: str
    model: str
    usage: Usage = Usage()


class EmbedRequest(BaseModel):
    texts: list[NonEmptyStr] = Field(min_length=1, max_length=256)
    # Retrieval quality hint. Providers that need task prefixes (e.g. nomic-embed-text)
    # apply them; others ignore it. Use "document" when indexing, "query" when searching.
    input_type: Optional[Literal["document", "query"]] = None


class EmbedResponse(BaseModel):
    embeddings: list[list[float]]
    provider: str
    model: str
    dimensions: int
