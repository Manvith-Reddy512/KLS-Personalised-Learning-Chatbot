"""DynamoUserRepository tests against a mocked DynamoDB (moto) -- no live AWS or DynamoDB Local
needed. Run (once moto is installed): pytest app/tests/test_dynamo_repository.py -q
Skips cleanly if moto isn't installed, matching this repo's existing test_integration_* pattern
for dependencies that aren't always present. Uses asyncio.run(), matching the convention in
services/document-service/tests/test_storage_and_repo.py rather than a pytest-asyncio plugin."""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest

moto = pytest.importorskip("moto")
boto3 = pytest.importorskip("boto3")
from moto import mock_aws  # noqa: E402

from app.dynamo_repository import DynamoUserRepository  # noqa: E402
from app.repository import DuplicateEmailError, DuplicateCognitoSubError

from shared.common.config import Settings  # noqa: E402
from shared.common.dynamo import DynamoTable  # noqa: E402


def _settings() -> Settings:
    return Settings(db_backend="dynamodb-local", dynamodb_region="us-east-1")


def _user(email: str, cognito_sub: str | None = None) -> dict:
    now = datetime.now(timezone.utc)
    doc = {
        "_id": str(uuid.uuid4()), "email": email, "password_hash": "hashed", "full_name": "Test Student",
        "role": "student", "is_active": True, "profile": {"bio": None}, "preferences": {"difficulty_level": "beginner"},
        "created_at": now, "updated_at": now, "last_login_at": None,
    }
    if cognito_sub:
        doc["cognito_sub"] = cognito_sub
    return doc


@pytest.fixture
def repo():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        table = DynamoTable(_settings(), "kls-users-test", client=client)
        r = DynamoUserRepository(table)
        asyncio.run(r.ensure_indexes())  # table must exist before a bare get/update on an id that
        # was never create()'d in this test (create() itself also calls ensure_indexes(), but
        # get-of-unknown/update-of-unknown tests never call create() first)
        yield r


def test_create_then_get_by_id_and_by_email_roundtrip(repo):
    doc = _user("student@example.com")

    async def run():
        await repo.create(doc)
        return await repo.get_by_id(doc["_id"]), await repo.get_by_email("student@example.com")

    by_id, by_email = asyncio.run(run())
    assert by_id["_id"] == doc["_id"] and by_id["email"] == "student@example.com"
    assert by_email["_id"] == doc["_id"]
    assert isinstance(by_id["created_at"], datetime) and by_id["created_at"].tzinfo is not None


def test_duplicate_email_is_rejected(repo):
    async def run():
        await repo.create(_user("dupe@example.com"))
        await repo.create(_user("dupe@example.com"))

    with pytest.raises(DuplicateEmailError):
        asyncio.run(run())


def test_get_by_id_for_unknown_user_returns_none(repo):
    async def run():
        return await repo.get_by_id(str(uuid.uuid4())), await repo.get_by_email("nobody@example.com")

    by_id, by_email = asyncio.run(run())
    assert by_id is None and by_email is None


def test_update_sets_nested_preference_and_bumps_updated_at(repo):
    doc = _user("prefs@example.com")

    async def run():
        await repo.create(doc)
        return await repo.update(doc["_id"], {"preferences.difficulty_level": "advanced"})

    updated = asyncio.run(run())
    assert updated["preferences"]["difficulty_level"] == "advanced"
    assert updated["updated_at"] >= doc["updated_at"]


def test_update_of_unknown_user_returns_none_not_an_error(repo):
    assert asyncio.run(repo.update(str(uuid.uuid4()), {"full_name": "x"})) is None


def test_get_by_cognito_sub_supports_just_in_time_provisioning_lookup(repo):
    doc = _user("sso@example.com", cognito_sub="sub-123")

    async def run():
        await repo.create(doc)
        return await repo.get_by_cognito_sub("sub-123"), await repo.get_by_cognito_sub("sub-does-not-exist")

    found, missing = asyncio.run(run())
    assert found["_id"] == doc["_id"]
    assert missing is None


def test_float_like_values_round_trip_through_update(repo):
    doc = _user("floaty@example.com")

    async def run():
        await repo.create(doc)
        return await repo.update(doc["_id"], {"profile.rating": 4.5})

    updated = asyncio.run(run())
    assert updated["profile"]["rating"] == 4.5

def test_duplicate_cognito_sub_is_rejected(repo):
    async def run():
        await repo.create(
            _user("first@example.com", cognito_sub="same-sub")
        )
        await repo.create(
            _user("second@example.com", cognito_sub="same-sub")
        )

    with pytest.raises(DuplicateCognitoSubError):
        asyncio.run(run())


def test_duplicate_cognito_sub_does_not_create_second_user(repo):
    first = _user("first@example.com", cognito_sub="same-sub")
    second = _user("second@example.com", cognito_sub="same-sub")

    async def run():
        await repo.create(first)
        with pytest.raises(DuplicateCognitoSubError):
            await repo.create(second)

        return (
            await repo.get_by_cognito_sub("same-sub"),
            await repo.get_by_email("second@example.com"),
        )

    existing, second_email = asyncio.run(run())

    assert existing["_id"] == first["_id"]
    assert second_email is None