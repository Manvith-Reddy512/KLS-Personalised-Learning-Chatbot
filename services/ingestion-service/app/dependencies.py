from fastapi import Request

from app.queue import JobQueue
from app.repository import JobRepository
from shared.common.errors import AppError


def _state(request: Request, name: str):
    obj = getattr(request.app.state, name, None)
    if obj is None:
        raise AppError(503, "service_unavailable", "Service is not initialised")
    return obj


def get_repo(request: Request) -> JobRepository:
    return _state(request, "repo")


def get_queue(request: Request) -> JobQueue:
    return _state(request, "queue")
