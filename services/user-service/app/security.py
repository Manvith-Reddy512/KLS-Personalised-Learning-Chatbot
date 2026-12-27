"""Password hashing (bcrypt) and JWT helpers. bcrypt is CPU-bound, so it runs in a thread."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import bcrypt
import jwt

from app.config import UserServiceSettings
from shared.common.errors import AppError


def _hash(password: str, rounds: int) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds)).decode("ascii")


async def hash_password(password: str, rounds: int) -> str:
    return await asyncio.to_thread(_hash, password, rounds)


def _verify(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], hashed.encode("ascii"))
    except (ValueError, TypeError):
        return False


async def verify_password(password: str, hashed: str) -> bool:
    return await asyncio.to_thread(_verify, password, hashed)


@lru_cache
def dummy_hash(rounds: int) -> str:
    """Used when the email is unknown so login takes about as long as for a real account."""
    return _hash("not-a-real-password-0", rounds)


def create_access_token(user: dict, cfg: UserServiceSettings) -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    expires = timedelta(minutes=cfg.access_token_expire_minutes)
    payload = {
        "sub": user["_id"],
        "email": user["email"],
        "role": user.get("role", "student"),
        "iss": cfg.jwt_issuer,
        "iat": now,
        "exp": now + expires,
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, cfg.signing_key, algorithm=cfg.jwt_algorithm), int(expires.total_seconds())


def decode_access_token(token: str, cfg: UserServiceSettings) -> dict:
    try:
        return jwt.decode(
            token,
            cfg.signing_key,
            algorithms=[cfg.jwt_algorithm],  # pinned: rejects alg=none / algorithm confusion
            issuer=cfg.jwt_issuer,
            options={"require": ["exp", "sub", "iss"]},
        )
    except jwt.ExpiredSignatureError:
        raise AppError(401, "token_expired", "Access token has expired")
    except jwt.InvalidTokenError:
        raise AppError(401, "invalid_token", "Access token is invalid")
