"""Amazon Cognito User Pool JWT verification.

Validates everything a resource server must check on a Cognito-issued token:
  - signature, against the user pool's own public keys (JWKS), matched by `kid`
  - issuer (`iss` == this exact user pool's issuer URL)
  - expiration (`exp`, via PyJWT)
  - token_use (must be "access"; a Cognito ID token is REJECTED -- it authenticates a user to a
    client application, it does not authorize that client to call an API, and accepting it here
    would let any party holding a user's ID token (e.g. a different, unrelated app client the
    same user happens to be signed into) call this API)
  - client/audience: an access token carries `client_id` (not `aud`); it must equal the
    configured app client.

The Cognito `sub` claim is the stable user identity: it never changes for the lifetime of the
Cognito user, unlike email (which a user can change in their pool profile).
"""
from __future__ import annotations

import logging
import time
import threading
from typing import Any, Optional

import httpx
import jwt
from jwt import PyJWKClient

from app.config import UserServiceSettings
from shared.common.errors import AppError

logger = logging.getLogger("user.cognito")

_jwk_clients: dict[str, tuple[PyJWKClient, float]] = {}
_jwk_lock = threading.RLock()


def _jwk_client(cfg: UserServiceSettings) -> PyJWKClient:
    """Thread-safe, bounded per-process JWKS cache. PyJWKClient refreshes unknown kids;
    rebuilding periodically also bounds stale key retention during Cognito rotation."""
    now = time.monotonic()
    with _jwk_lock:
        cached = _jwk_clients.get(cfg.cognito_jwks_url)
        if cached and now - cached[1] < cfg.cognito_jwks_cache_seconds:
            return cached[0]
        client = PyJWKClient(cfg.cognito_jwks_url, cache_keys=True, timeout=5)
        _jwk_clients[cfg.cognito_jwks_url] = (client, now)
        # Avoid unbounded growth if configuration ever changes dynamically.
        if len(_jwk_clients) > 8:
            oldest = min(_jwk_clients, key=lambda key: _jwk_clients[key][1])
            if oldest != cfg.cognito_jwks_url:
                _jwk_clients.pop(oldest, None)
        return client


async def verify_cognito_token(token: str, cfg: UserServiceSettings) -> dict[str, Any]:
    """Returns the verified claims, or raises AppError(401, ...). Network/JWKS failures also
    raise AppError(401, ...): a token that cannot be verified is treated as invalid, never as
    implicitly trusted. Only an access token (token_use == "access") is accepted; an ID token is
    rejected regardless of signature/issuer/expiration validity."""
    try:
        jwk_client = _jwk_client(cfg)
        signing_key = await _in_thread(jwk_client.get_signing_key_from_jwt, token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],  # pinned: rejects alg=none / algorithm confusion
            issuer=cfg.cognito_issuer,
            options={"require": ["exp", "iss", "sub", "token_use"], "verify_aud": False},
        )
    except jwt.ExpiredSignatureError:
        raise AppError(401, "token_expired", "Access token has expired")
    except jwt.InvalidIssuerError:
        raise AppError(401, "invalid_token", "Token was not issued by the configured Cognito user pool")
    except jwt.InvalidTokenError as exc:
        raise AppError(401, "invalid_token", f"Access token is invalid: {exc.__class__.__name__}")
    except (
        jwt.PyJWKClientError,
        httpx.HTTPError,
        TimeoutError,
        OSError,
    ) as exc:
        logger.error(
            "Could not fetch/verify Cognito signing key: %s",
            exc.__class__.__name__,
        )
        raise AppError(
            401,
            "invalid_token",
            "Could not verify access token",
        ) from exc

    token_use = claims.get("token_use")
    if token_use != "access":
        # Specifically includes "id": an ID token is never a valid API credential here, however
        # well-formed and however it's signed -- only an access token authorizes an API call.
        raise AppError(401, "invalid_token", "Unsupported token_use: access token required")
    if claims.get("client_id") != cfg.cognito_app_client_id:
        raise AppError(401, "invalid_token", "Token was not issued for this app client")
    return claims


async def _in_thread(fn, *args):
    import asyncio

    return await asyncio.to_thread(fn, *args)


def claims_to_profile_seed(claims: dict[str, Any]) -> dict[str, Optional[str]]:
    """Best-effort display fields for just-in-time provisioning. Cognito tokens don't
    guarantee email/name are present (depends on pool attribute + scope configuration)."""
    sub = claims["sub"]
    email = claims.get("email") or f"{sub}@cognito.local"
    full_name = claims.get("name") or claims.get("cognito:username") or email
    return {"email": email.strip().lower(), "full_name": full_name}
