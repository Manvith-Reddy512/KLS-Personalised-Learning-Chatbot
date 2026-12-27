import uuid

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.cognito import claims_to_profile_seed, verify_cognito_token
from app.config import UserServiceSettings, get_user_settings
from app.repository import (
    DuplicateEmailError,
    DuplicateCognitoSubError,
    UserRepository,
    utcnow,
)
from app.schemas import Preferences, Profile
from app.security import decode_access_token
from shared.common.errors import AppError

bearer_scheme = HTTPBearer(auto_error=False, description="Paste the access_token from /auth/login")


def get_repo(request: Request) -> UserRepository:
    repo = getattr(request.app.state, "repo", None)
    if repo is None:
        raise AppError(503, "service_unavailable", "Database is not initialised")
    return repo


async def _get_current_user_local(creds: HTTPAuthorizationCredentials, repo: UserRepository,
                                   cfg: UserServiceSettings) -> dict:
    claims = decode_access_token(creds.credentials, cfg)
    user = await repo.get_by_id(claims["sub"])
    if user is None or not user.get("is_active", True):
        raise AppError(401, "invalid_token", "Access token is invalid")
    return user


async def _get_current_user_cognito(creds: HTTPAuthorizationCredentials, repo: UserRepository,
                                     cfg: UserServiceSettings) -> dict:
    claims = await verify_cognito_token(creds.credentials, cfg)
    sub = claims["sub"]
    user = await repo.get_by_cognito_sub(sub)
    if user is None:
        user = await _provision_cognito_user(sub, claims, repo)
    if not user.get("is_active", True):
        raise AppError(401, "invalid_token", "Access token is invalid")
    return user


def _new_cognito_profile_doc(sub: str, email: str, full_name: str) -> dict:
    now = utcnow()
    return {
        "_id": str(uuid.uuid4()), "cognito_sub": sub, "email": email, "full_name": full_name,
        "password_hash": None, "role": "student", "is_active": True,
        "profile": Profile().model_dump(), "preferences": Preferences().model_dump(),
        "created_at": now, "updated_at": now, "last_login_at": now,
    }


async def _provision_cognito_user(
    sub: str,
    claims: dict,
    repo: UserRepository,
) -> dict:
    seed = claims_to_profile_seed(claims)
    doc = _new_cognito_profile_doc(
        sub, seed["email"], seed["full_name"]
    )

    try:
        return await repo.create(doc)

    except DuplicateCognitoSubError:
        existing = await repo.get_by_cognito_sub(sub)
        if existing is not None:
            return existing
        raise AppError(
            503,
            "identity_provisioning_conflict",
            "Could not resolve Cognito identity provisioning conflict",
        )

    except DuplicateEmailError:
        # Never link accounts by email.
        doc["email"] = f"{sub}@cognito.local"

        try:
            return await repo.create(doc)

        except (DuplicateEmailError, DuplicateCognitoSubError):
            existing = await repo.get_by_cognito_sub(sub)
            if existing is not None:
                return existing

            raise AppError(
                503,
                "identity_provisioning_conflict",
                "Could not resolve Cognito identity provisioning conflict",
            )


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    repo: UserRepository = Depends(get_repo),
    cfg: UserServiceSettings = Depends(get_user_settings),
) -> dict:
    if creds is None:
        raise AppError(401, "not_authenticated", "Missing bearer token")
    if cfg.auth_provider == "cognito":
        return await _get_current_user_cognito(creds, repo, cfg)
    return await _get_current_user_local(creds, repo, cfg)
