from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ChatSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    retrieval_top_k: int = Field(6, ge=1, le=12)
    # Cosine similarity floor for nomic-embed-text. Related passages usually score ~0.55-0.8, unrelated ~0.3-0.5.
    # Lower it if good answers are reported as "not found"; raise it if off-topic passages get through.
    retrieval_min_score: float = Field(0.40, ge=-1.0, le=1.0)
    history_messages: int = Field(6, ge=0, le=20)       # previous messages sent to the model
    rewrite_follow_ups: bool = True                      # one extra short LLM call for follow-up questions
    answer_max_tokens: int = Field(700, ge=50, le=4000)
    answer_temperature: float = Field(0.2, ge=0.0, le=1.0)
    context_max_prompt_tokens: int = Field(2800, ge=500, le=32000)  # keep equal to the context builder's setting
    service_call_timeout: float = Field(30.0, gt=0)
    retrieval_timeout: float = Field(90.0, gt=0)         # first query may wait for Ollama to load the embedding model


@lru_cache
def get_chat_settings() -> ChatSettings:
    return ChatSettings()
