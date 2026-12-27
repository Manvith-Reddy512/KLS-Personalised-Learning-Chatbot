from fastapi import Request

from app.config import RetrievalSettings, get_retrieval_settings
from app.searcher import Searcher
from shared.common.errors import AppError


def _state(request: Request, name: str):
    obj = getattr(request.app.state, name, None)
    if obj is None:
        raise AppError(503, "service_unavailable", "Service is not initialised")
    return obj


def get_cfg() -> RetrievalSettings:
    return get_retrieval_settings()


def get_searcher(request: Request) -> Searcher:
    return _state(request, "searcher")


def get_embedder(request: Request):
    return _state(request, "embedder")
