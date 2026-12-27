
"""Opt-in integration tests against a real DynamoDB Local container.

Run with KLS_DYNAMODB_LOCAL_TESTS=1.
Never targets AWS.
"""
import asyncio
import os
import uuid
from datetime import datetime, timezone

import boto3
import pytest

from app.dynamo_repository import DynamoUserRepository
from app.repository import DuplicateEmailError, DuplicateCognitoSubError
from shared.common.config import Settings
from shared.common.dynamo import DynamoTable


pytestmark = pytest.mark.skipif(
    os.getenv("KLS_DYNAMODB_LOCAL_TESTS") != "1",
    reason="Set KLS_DYNAMODB_LOCAL_TESTS=1 to run DynamoDB Local integration tests",
)

ENDPOINT = os.environ.get("KLS_DYNAMODB_LOCAL_URL", "http://localhost:8010")
REGION = "ap-south-2"


@pytest.fixture
def repo():
    suffix = uuid.uuid4().hex[:12]
    table_name = f"kls-users-it-{suffix}"

    settings = Settings(
        db_backend="dynamodb-local",
        dynamodb_region=REGION,
        dynamodb_endpoint_url=ENDPOINT,
        dynamodb_access_key="local",
        dynamodb_secret_key="local",
    )

    client = boto3.client(
        "dynamodb",
        endpoint_url=ENDPOINT,
        region_name=REGION,
        aws_access_key_id="local",
        aws_secret_access_key="local",
    )

    table = DynamoTable(settings, table_name, client=client)
    repository = DynamoUserRepository(table)

    try:
        asyncio.run(repository.ensure_indexes())
        yield repository
    finally:
        try:
            client.delete_table(TableName=table_name)
            client.get_waiter("table_not_exists").wait(
                TableName=table_name,
                WaiterConfig={"Delay": 1, "MaxAttempts": 10},
            )
        except client.exceptions.ResourceNotFoundException:
            pass


def make_user(email, cognito_sub=None):
    now = datetime.now(timezone.utc)
    user = {
        "_id": str(uuid.uuid4()),
        "email": email,
        "password_hash": "integration-test-hash",
        "full_name": "Dynamo Local Test",
        "role": "student",
        "is_active": True,
        "profile": {"bio": None},
        "preferences": {"difficulty_level": "beginner"},
        "created_at": now,
        "updated_at": now,
        "last_login_at": None,
    }
    if cognito_sub:
        user["cognito_sub"] = cognito_sub
    return user


def test_local_create_and_lookup_by_id_email_and_cognito_sub(repo):
    user = make_user(
        f"{uuid.uuid4().hex}@example.test",
        cognito_sub=f"sub-{uuid.uuid4().hex}",
    )

    async def run():
        await repo.create(user)
        return (
            await repo.get_by_id(user["_id"]),
            await repo.get_by_email(user["email"]),
            await repo.get_by_cognito_sub(user["cognito_sub"]),
        )

    by_id, by_email, by_sub = asyncio.run(run())

    assert by_id["_id"] == user["_id"]
    assert by_email["_id"] == user["_id"]
    assert by_sub["_id"] == user["_id"]
    assert isinstance(by_id["created_at"], datetime)
    assert by_id["created_at"].tzinfo is not None


def test_local_duplicate_email_is_rejected(repo):
    email = f"{uuid.uuid4().hex}@example.test"

    async def run():
        await repo.create(make_user(email))
        await repo.create(make_user(email))

    with pytest.raises(DuplicateEmailError):
        asyncio.run(run())


def test_local_duplicate_cognito_sub_is_rejected_without_creating_second_user(repo):
    sub = f"sub-{uuid.uuid4().hex}"
    first = make_user(f"{uuid.uuid4().hex}@example.test", sub)
    second = make_user(f"{uuid.uuid4().hex}@example.test", sub)

    async def run():
        await repo.create(first)
        with pytest.raises(DuplicateCognitoSubError):
            await repo.create(second)

        return (
            await repo.get_by_cognito_sub(sub),
            await repo.get_by_email(second["email"]),
        )

    existing, second_email = asyncio.run(run())

    assert existing["_id"] == first["_id"]
    assert second_email is None


def test_local_nested_update_round_trip(repo):
    user = make_user(f"{uuid.uuid4().hex}@example.test")

    async def run():
        await repo.create(user)
        return await repo.update(
            user["_id"],
            {"preferences.difficulty_level": "advanced", "profile.rating": 4.5},
        )

    updated = asyncio.run(run())

    assert updated["preferences"]["difficulty_level"] == "advanced"
    assert updated["profile"]["rating"] == 4.5
