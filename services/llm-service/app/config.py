"""LLM-service-only tunables (kept out of shared/ on purpose). All have safe defaults."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMExtraSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    # Ollama defaults to a small context window, which silently truncates RAG prompts.
    ollama_num_ctx: int = 4096
    ollama_keep_alive: str = "10m"  # keep models loaded between requests
    ollama_embed_batch_size: int = 32
    ollama_request_timeout: float | None = None
    ollama_connect_timeout: float = 5.0


@lru_cache
def get_extra_settings() -> LLMExtraSettings:
    return LLMExtraSettings()
