
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWKClient

import app.cognito as cognito
from app.config import UserServiceSettings
from shared.common.errors import AppError


@pytest.fixture
def rsa_keys():
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )
    public_key = private_key.public_key()

    return private_key, public_key


@pytest.fixture
def cognito_cfg():
    return UserServiceSettings(
        environment="test",
        auth_provider="cognito",
        cognito_region="ap-south-2",
        cognito_user_pool_id="ap-south-2_TESTPOOL",
        cognito_app_client_id="test-app-client",
        cognito_jwks_cache_seconds=3600,
    )


@pytest.fixture(autouse=True)
def clear_jwks_cache():
    cognito._jwk_clients.clear()
    yield
    cognito._jwk_clients.clear()


def make_token(
    private_key,
    cfg,
    *,
    sub="test-sub",
    token_use="access",
    client_id="test-app-client",
    issuer=None,
    exp=None,
    include_required=True,
):
    now = int(time.time())

    claims = {
        "sub": sub,
        "token_use": token_use,
        "client_id": client_id,
        "exp": exp if exp is not None else now + 300,
        "iss": issuer or cfg.cognito_issuer,
        "iat": now,
    }

    if not include_required:
        claims.pop("sub")

    return jwt.encode(
        claims,
        private_key,
        algorithm="RS256",
        headers={"kid": "test-key-1"},
    )


def mock_jwks(monkeypatch, public_key):
    class FakeSigningKey:
        key = public_key

    class FakeJWKClient:
        def __init__(self, *args, **kwargs):
            pass

        def get_signing_key_from_jwt(self, token):
            return FakeSigningKey()

    monkeypatch.setattr(
        cognito,
        "PyJWKClient",
        FakeJWKClient,
    )


@pytest.mark.asyncio
async def test_valid_access_token_is_accepted(
    monkeypatch, rsa_keys, cognito_cfg
):
    private_key, public_key = rsa_keys
    mock_jwks(monkeypatch, public_key)

    token = make_token(private_key, cognito_cfg)

    claims = await cognito.verify_cognito_token(token, cognito_cfg)

    assert claims["sub"] == "test-sub"
    assert claims["token_use"] == "access"
    assert claims["client_id"] == cognito_cfg.cognito_app_client_id


@pytest.mark.asyncio
async def test_expired_token_is_rejected(
    monkeypatch, rsa_keys, cognito_cfg
):
    private_key, public_key = rsa_keys
    mock_jwks(monkeypatch, public_key)

    token = make_token(
        private_key,
        cognito_cfg,
        exp=int(time.time()) - 60,
    )

    with pytest.raises(AppError) as exc:
        await cognito.verify_cognito_token(token, cognito_cfg)

    assert exc.value.status_code == 401
    assert exc.value.code == "token_expired"


@pytest.mark.asyncio
async def test_wrong_issuer_is_rejected(
    monkeypatch, rsa_keys, cognito_cfg
):
    private_key, public_key = rsa_keys
    mock_jwks(monkeypatch, public_key)

    token = make_token(
        private_key,
        cognito_cfg,
        issuer="https://wrong-issuer.example.com",
    )

    with pytest.raises(AppError) as exc:
        await cognito.verify_cognito_token(token, cognito_cfg)

    assert exc.value.status_code == 401
    assert exc.value.code == "invalid_token"


@pytest.mark.asyncio
async def test_invalid_signature_is_rejected(
    monkeypatch, rsa_keys, cognito_cfg
):
    private_key, _ = rsa_keys

    other_private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    # JWKS returns the legitimate public key, but token uses another key.
    mock_jwks(monkeypatch, rsa_keys[1])

    token = make_token(other_private_key, cognito_cfg)

    with pytest.raises(AppError) as exc:
        await cognito.verify_cognito_token(token, cognito_cfg)

    assert exc.value.status_code == 401
    assert exc.value.code == "invalid_token"


@pytest.mark.asyncio
async def test_id_token_is_rejected(
    monkeypatch, rsa_keys, cognito_cfg
):
    private_key, public_key = rsa_keys
    mock_jwks(monkeypatch, public_key)

    token = make_token(
        private_key,
        cognito_cfg,
        token_use="id",
    )

    with pytest.raises(AppError) as exc:
        await cognito.verify_cognito_token(token, cognito_cfg)

    assert exc.value.status_code == 401
    assert exc.value.code == "invalid_token"


@pytest.mark.asyncio
async def test_wrong_app_client_is_rejected(
    monkeypatch, rsa_keys, cognito_cfg
):
    private_key, public_key = rsa_keys
    mock_jwks(monkeypatch, public_key)

    token = make_token(
        private_key,
        cognito_cfg,
        client_id="different-app-client",
    )

    with pytest.raises(AppError) as exc:
        await cognito.verify_cognito_token(token, cognito_cfg)

    assert exc.value.status_code == 401
    assert exc.value.code == "invalid_token"


@pytest.mark.asyncio
async def test_missing_required_claim_is_rejected(
    monkeypatch, rsa_keys, cognito_cfg
):
    private_key, public_key = rsa_keys
    mock_jwks(monkeypatch, public_key)

    token = make_token(
        private_key,
        cognito_cfg,
        include_required=False,
    )

    with pytest.raises(AppError) as exc:
        await cognito.verify_cognito_token(token, cognito_cfg)

    assert exc.value.status_code == 401
    assert exc.value.code == "invalid_token"


@pytest.mark.asyncio
async def test_jwks_failure_is_rejected(
    monkeypatch, cognito_cfg
):
    class BrokenJWKClient:
        def __init__(self, *args, **kwargs):
            pass

        def get_signing_key_from_jwt(self, token):
            raise jwt.PyJWKClientError("simulated JWKS failure")

    monkeypatch.setattr(
        cognito,
        "PyJWKClient",
        BrokenJWKClient,
    )

    token = "unverified-token"

    with pytest.raises(AppError) as exc:
        await cognito.verify_cognito_token(token, cognito_cfg)

    assert exc.value.status_code == 401
    assert exc.value.code == "invalid_token"



def test_auth_provider_rejects_unknown_value():
    with pytest.raises(ValueError, match="AUTH_PROVIDER"):
        UserServiceSettings(auth_provider="cognito-ish")


def test_cognito_mode_requires_pool_and_client_configuration():
    with pytest.raises(ValueError, match="COGNITO_USER_POOL_ID"):
        UserServiceSettings(auth_provider="cognito")
