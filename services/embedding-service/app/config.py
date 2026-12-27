from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class EmbeddingSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    embedding_dimensions: int = Field(768, ge=1)        # nomic-embed-text. Titan v2 = 1024 (needs a new collection)
    embed_batch_size: int = Field(64, ge=1, le=256)     # texts per llm-service call
    upsert_batch_size: int = Field(100, ge=1, le=500)   # points per Qdrant request
    qdrant_timeout: float = Field(30.0, gt=0)
    llm_timeout: float = Field(180.0, gt=0)


@lru_cache
def get_embedding_settings() -> EmbeddingSettings:
    return EmbeddingSettings()
