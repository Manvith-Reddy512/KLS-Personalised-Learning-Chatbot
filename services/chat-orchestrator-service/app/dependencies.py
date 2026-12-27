from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.clients import DocumentClient, LLMClient, UserClient
from app.config import ChatSettings, get_chat_settings
from app.rag import RagPipeline
from app.repository import ChatRepository
from shared.common.errors import AppError

bearer_scheme = HTTPBearer(auto_error=False, description="access_token from user-service /api/v1/auth/login")


def _state(request: Request, name: str):
    obj = getattr(request.app.state, name, None)
    if obj is None:
        raise AppError(503, "service_unavailable", "Service is not initialised")
    return obj


def get_cfg() -> ChatSettings:
    return get_chat_settings()


def get_repo(request: Request) -> ChatRepository:
    return _state(request, "repo")


def get_users(request: Request) -> UserClient:
    return _state(request, "users")


def get_documents(request: Request) -> DocumentClient:
    return _state(request, "documents")


def get_rag(request: Request) -> RagPipeline:
    return _state(request, "rag")


def get_llm(request: Request) -> LLMClient:
    return _state(request, "llm")


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    users: UserClient = Depends(get_users),
) -> dict:
    """{"id", "email", "role", "preferences", ...} as reported by user-service."""
    if creds is None:
        raise AppError(401, "not_authenticated", "Missing bearer token")
    return await users.me(f"Bearer {creds.credentials}")
