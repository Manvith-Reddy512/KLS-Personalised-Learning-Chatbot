from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class ChunkIn(BaseModel):
    document_id: str = Field(min_length=1, max_length=64)
    filename: str = Field(max_length=255)
    text: str = Field(min_length=1, max_length=20000)
    page: Optional[int] = Field(None, ge=1)
    chunk_index: Optional[int] = Field(None, ge=0)
    score: Optional[float] = None
    title: Optional[str] = Field(None, max_length=200)


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20000)


class PreferencesIn(BaseModel):
    """The learner's preferences exactly as user-service returns them (unknown keys are ignored)."""

    model_config = ConfigDict(extra="ignore")

    learning_styles: list[str] = []
    difficulty_level: Optional[Literal["beginner", "intermediate", "advanced"]] = None
    explanation_style: Optional[Literal["concise", "detailed", "step_by_step", "analogy_based"]] = None
    answer_length: Optional[Literal["short", "medium", "long"]] = None
    preferred_language: Optional[str] = Field(None, max_length=12)


class BuildRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    chunks: list[ChunkIn] = Field(default_factory=list, max_length=50)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=50)
    preferences: Optional[PreferencesIn] = None
    personalization_instructions: Optional[str] = Field(None, max_length=2500)
    max_prompt_tokens: Optional[int] = Field(None, ge=500, le=32000)


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class Source(BaseModel):
    id: int = Field(description="Citation number used as [id] in the prompt and the answer")
    document_id: str
    filename: str
    title: Optional[str] = None
    page: Optional[int] = None
    chunk_index: Optional[int] = None
    score: Optional[float] = None
    snippet: str


class BuildStats(BaseModel):
    chunks_received: int
    chunks_included: int
    history_included: int
    estimated_prompt_tokens: int
    budget_tokens: int
    truncated: bool = Field(description="True if any chunk or history message was dropped or shortened")


class BuildResponse(BaseModel):
    messages: list[ChatMessage] = Field(description="Ready for llm-service /v1/generate. Empty when not grounded")
    sources: list[Source]
    grounded: bool = Field(description="False when no passage was available: do not call the LLM")
    stats: BuildStats


