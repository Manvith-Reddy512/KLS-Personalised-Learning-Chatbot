"""Service-to-service authentication: a shared secret sent in the X-Internal-Key header.
Dev fallback only when ENVIRONMENT=development; elsewhere INTERNAL_API_KEY is mandatory."""
import hmac
import os
from typing import Optional

from fastapi import Header

from shared.common.errors import AppError

_DEV_KEY = "dev-internal-key-change-me"


def internal_key() -> str:
    key = os.environ.get("INTERNAL_API_KEY", "")
    if key:
        return key
    if os.environ.get("ENVIRONMENT", "development") == "development":
        return _DEV_KEY
    raise RuntimeError("INTERNAL_API_KEY must be set when ENVIRONMENT is not 'development'")


def internal_headers() -> dict[str, str]:
    return {"X-Internal-Key": internal_key()}


async def require_internal_key(x_internal_key: Optional[str] = Header(None)) -> None:
    """FastAPI dependency for internal endpoints."""
    if not x_internal_key or not hmac.compare_digest(x_internal_key, internal_key()):
        raise AppError(401, "invalid_internal_key", "Missing or invalid internal API key")
