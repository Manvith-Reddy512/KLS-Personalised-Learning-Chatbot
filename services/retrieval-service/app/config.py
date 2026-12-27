from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RetrievalSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    default_top_k: int = Field(6, ge=1, le=20)
    max_top_k: int = Field(20, ge=1, le=100)
    qdrant_timeout: float = Field(15.0, gt=0)
    embedding_timeout: float = Field(60.0, gt=0)  # first call may wait for Ollama to load the model


@lru_cache
def get_retrieval_settings() -> RetrievalSettings:
    return RetrievalSettings()
