from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DocumentSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    max_upload_mb: int = Field(25, ge=1, le=200)
    max_image_upload_mb: int = Field(10, ge=1, le=50)
    service_call_timeout: float = Field(10.0, gt=0)  # user-service / ingestion-service calls


@lru_cache
def get_document_settings() -> DocumentSettings:
    return DocumentSettings()
