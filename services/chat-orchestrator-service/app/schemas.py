from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

DocId = Annotated[str, Field(min_length=1, max_length=64)]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000, description="The student's question")
    conversation_id: Optional[str] = Field(None, max_length=64, description="Omit to start a new conversation")
    document_ids: Optional[list[DocId]] = Field(None, max_length=20, description="Initial conversation scope; later changes use the scope endpoint")
    top_k: Optional[int] = Field(None, ge=1, le=12)


class SourceOut(BaseModel):
    id: int = Field(description="Citation number: [id] in the answer")
    document_id: str
    filename: str
    title: Optional[str] = None
    page: Optional[int] = None
    chunk_index: Optional[int] = None
    score: Optional[float] = None
    snippet: str


class AssistantMessage(BaseModel):
    id: str
    content: str
    sources: list[SourceOut] = Field(description="Passages the model was given")
    citations: list[int] = Field(description="Source ids actually cited in the answer")
    grounded: bool = Field(description="True when the answer is grounded in retrieved document passages")
    response_mode: Literal["direct", "rag"] = "rag"
    created_at: datetime


class ChatResponse(BaseModel):
    conversation_id: str
    user_message_id: str
    message: AssistantMessage
    query_used: str = Field(description="Original question for direct answers; standalone retrieval query for RAG")
    model: Optional[str] = None
    usage: Optional[dict] = None


class ConversationOut(BaseModel):
    id: str
    title: str
    selected_document_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    message_count: int


class ConversationList(BaseModel):
    items: list[ConversationOut]
    total: int
    limit: int
    offset: int


class MessageOut(BaseModel):
    id: str
    seq: int
    role: Literal["user", "assistant"]
    content: str
    sources: list[SourceOut] = []
    citations: list[int] = []
    grounded: Optional[bool] = None
    response_mode: Literal["direct", "rag"] = "rag"
    created_at: datetime


class ConversationDetail(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]
    limit: int
    offset: int


class ConversationScopeUpdate(BaseModel):
    selected_document_ids: list[DocId] = Field(default_factory=list, max_length=20)
