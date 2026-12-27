from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class IngestionSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    chunk_size: int = Field(1000, ge=200, le=8000)        # characters (~250 tokens)
    chunk_overlap: int = Field(150, ge=0)
    max_pdf_pages: int = Field(500, ge=1)
    pdf_ocr_enabled: bool = True
    pdf_ocr_dpi: int = Field(180, ge=100, le=300)
    pdf_ocr_min_chars: int = Field(40, ge=0, le=1000)
    ocr_language: str = "eng"
    max_extracted_chars: int = Field(3_000_000, ge=1000)
    max_zip_member_mb: int = Field(50, ge=1)              # zip-bomb guard for DOCX/PPTX parts
    embed_batch_size: int = Field(64, ge=1, le=500)       # chunks per embedding-service request
    max_attempts: int = Field(3, ge=1, le=10)             # for transient upstream failures
    retry_delay_seconds: float = Field(2.0, ge=0)
    queue_name: str = "ingestion:queue"
    service_call_timeout: float = Field(30.0, gt=0)
    embedding_timeout: float = Field(300.0, gt=0)

    @model_validator(mode="after")
    def _overlap_smaller_than_size(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")
        return self


@lru_cache
def get_ingestion_settings() -> IngestionSettings:
    return IngestionSettings()
