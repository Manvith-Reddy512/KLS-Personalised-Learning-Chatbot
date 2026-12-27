from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ContextSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    # Whole prompt (system + history + passages + question). llm-service runs Ollama with num_ctx=4096 by default,
    # which must also fit the answer, so 2800 leaves ~1300 tokens. Raise both together (OLLAMA_NUM_CTX=8192 -> 6000).
    context_max_prompt_tokens: int = Field(2800, ge=500, le=32000)
    max_chunks: int = Field(8, ge=1, le=30)
    history_budget_ratio: float = Field(0.25, ge=0.0, le=0.8)   # share of the free budget history may use
    history_message_max_chars: int = Field(600, ge=100)
    chars_per_token: float = Field(3.5, gt=1.0)                  # conservative estimate for English prose


@lru_cache
def get_context_settings() -> ContextSettings:
    return ContextSettings()
