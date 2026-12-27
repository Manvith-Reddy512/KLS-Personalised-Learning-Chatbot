from fastapi import Request

from app.config import EmbeddingSettings, get_embedding_settings
from app.embedder import Embedder
from app.vector_store import VectorStore
from shared.common.errors import AppError


def _state(request: Request, name: str):
    obj = getattr(request.app.state, name, None)
    if obj is None:
        raise AppError(503, "service_unavailable", "Service is not initialised")
    return obj


def get_cfg() -> EmbeddingSettings:
    return get_embedding_settings()


def get_store(request: Request) -> VectorStore:
    return _state(request, "store")


def get_embedder(request: Request) -> Embedder:
    return _state(request, "embedder")
