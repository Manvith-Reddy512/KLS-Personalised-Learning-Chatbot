import pytest
from fastapi.security import HTTPAuthorizationCredentials

import app.dependencies as dependencies
from app.dependencies import _get_current_user_cognito
from app.repository import (
    DuplicateCognitoSubError,
)
from app.tests.fakes import InMemoryUserRepository
from shared.common.errors import AppError


@pytest.fixture
def credentials():
    return HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="fake-cognito-token",
    )


def mock_verified_claims(monkeypatch, claims):
    async def fake_verify(token, cfg):
        assert token == "fake-cognito-token"
        return claims

    monkeypatch.setattr(
        dependencies,
        "verify_cognito_token",
        fake_verify,
    )


@pytest.mark.asyncio
async def test_first_cognito_login_provisions_user(
    monkeypatch, cfg, credentials
):
    repo = InMemoryUserRepository()

    mock_verified_claims(
        monkeypatch,
        {
            "sub": "cognito-user-001",
            "email": "Student@Example.com",
            "name": "Test Student",
        },
    )

    user = await _get_current_user_cognito(
        credentials, repo, cfg
    )

    assert user["cognito_sub"] == "cognito-user-001"
    assert user["email"] == "student@example.com"
    assert user["full_name"] == "Test Student"
    assert user["role"] == "student"
    assert user["is_active"] is True
    assert user["password_hash"] is None
    assert len(repo.docs) == 1


@pytest.mark.asyncio
async def test_returning_cognito_user_is_not_provisioned_twice(
    monkeypatch, cfg, credentials
):
    repo = InMemoryUserRepository()

    mock_verified_claims(
        monkeypatch,
        {
            "sub": "cognito-user-002",
            "email": "student2@example.com",
            "name": "Returning Student",
        },
    )

    first = await _get_current_user_cognito(
        credentials, repo, cfg
    )
    second = await _get_current_user_cognito(
        credentials, repo, cfg
    )

    assert first["_id"] == second["_id"]
    assert len(repo.docs) == 1


@pytest.mark.asyncio
async def test_email_collision_uses_synthetic_email_without_linking(
    monkeypatch, cfg, credentials
):
    repo = InMemoryUserRepository()

    # Existing local account must remain separate.
    await repo.create({
        "_id": "existing-local-user",
        "email": "student@example.com",
        "full_name": "Local Student",
        "cognito_sub": None,
    })

    mock_verified_claims(
        monkeypatch,
        {
            "sub": "new-cognito-user",
            "email": "student@example.com",
            "name": "Cognito Student",
        },
    )

    user = await _get_current_user_cognito(
        credentials, repo, cfg
    )

    assert user["_id"] != "existing-local-user"
    assert user["cognito_sub"] == "new-cognito-user"
    assert user["email"] == "new-cognito-user@cognito.local"

    assert len(repo.docs) == 2

    local_user = await repo.get_by_id("existing-local-user")
    assert local_user["cognito_sub"] is None


@pytest.mark.asyncio
async def test_duplicate_subject_race_returns_existing_user(
    monkeypatch, cfg, credentials
):
    class RacingRepository(InMemoryUserRepository):
        async def create(self, doc):
            # Simulate another request winning the insert race.
            await super().create(doc)
            raise DuplicateCognitoSubError(doc["cognito_sub"])

    repo = RacingRepository()

    mock_verified_claims(
        monkeypatch,
        {
            "sub": "concurrent-cognito-user",
            "email": "race@example.com",
            "name": "Concurrent Student",
        },
    )

    user = await _get_current_user_cognito(
        credentials, repo, cfg
    )

    assert user["cognito_sub"] == "concurrent-cognito-user"
    assert len(repo.docs) == 1


@pytest.mark.asyncio
async def test_different_cognito_subjects_are_not_linked_by_email(
    monkeypatch, cfg, credentials
):
    repo = InMemoryUserRepository()

    mock_verified_claims(
        monkeypatch,
        {
            "sub": "cognito-sub-A",
            "email": "shared@example.com",
            "name": "Student A",
        },
    )

    first = await _get_current_user_cognito(
        credentials, repo, cfg
    )

    mock_verified_claims(
        monkeypatch,
        {
            "sub": "cognito-sub-B",
            "email": "shared@example.com",
            "name": "Student B",
        },
    )

    second = await _get_current_user_cognito(
        credentials, repo, cfg
    )

    assert first["_id"] != second["_id"]
    assert first["cognito_sub"] == "cognito-sub-A"
    assert second["cognito_sub"] == "cognito-sub-B"
    assert second["email"] == "cognito-sub-B@cognito.local"
    assert len(repo.docs) == 2


@pytest.mark.asyncio
async def test_inactive_cognito_user_is_rejected(
    monkeypatch, cfg, credentials
):
    repo = InMemoryUserRepository()

    await repo.create({
        "_id": "inactive-user",
        "email": "inactive@example.com",
        "full_name": "Inactive Student",
        "cognito_sub": "inactive-sub",
        "is_active": False,
    })

    mock_verified_claims(
        monkeypatch,
        {
            "sub": "inactive-sub",
            "email": "inactive@example.com",
        },
    )

    with pytest.raises(AppError):
        await _get_current_user_cognito(
            credentials, repo, cfg
        )


@pytest.mark.asyncio
async def test_invalid_cognito_token_does_not_provision_user(
    monkeypatch, cfg, credentials
):
    repo = InMemoryUserRepository()

    async def reject_token(token, settings):
        raise AppError(401, "invalid_token", "Invalid token")

    monkeypatch.setattr(
        dependencies,
        "verify_cognito_token",
        reject_token,
    )

    with pytest.raises(AppError):
        await _get_current_user_cognito(
            credentials, repo, cfg
        )

    assert len(repo.docs) == 0