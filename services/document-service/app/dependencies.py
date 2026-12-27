from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.clients import EmbeddingClient, IngestionClient, UserClient
from app.config import DocumentSettings, get_document_settings
from app.repository import DocumentRepository
from shared.common.errors import AppError
from shared.common.storage import S3ObjectStorage

bearer_scheme = HTTPBearer(auto_error=False, description="access_token from user-service /api/v1/auth/login")


def _state(request: Request, name: str):
    obj = getattr(request.app.state, name, None)
    if obj is None:
        raise AppError(503, "service_unavailable", "Service is not initialised")
    return obj


def get_cfg() -> DocumentSettings:
    return get_document_settings()


def get_repo(request: Request) -> DocumentRepository:
    return _state(request, "repo")


def get_storage(request: Request) -> S3ObjectStorage:
    return _state(request, "storage")


def get_users(request: Request) -> UserClient:
    return _state(request, "users")


def get_ingestion(request: Request) -> IngestionClient:
    return _state(request, "ingestion")


def get_embedding(request: Request) -> EmbeddingClient:
    return _state(request, "embedding")


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    users: UserClient = Depends(get_users),
) -> dict:
    """Returns {"id", "email", "role", ...} as reported by user-service."""
    if creds is None:
        raise AppError(401, "not_authenticated", "Missing bearer token")
    return await users.me(f"Bearer {creds.credentials}")
