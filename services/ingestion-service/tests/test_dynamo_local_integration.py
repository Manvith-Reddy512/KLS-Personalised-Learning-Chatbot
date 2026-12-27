
"""DynamoJobRepository integration tests against DynamoDB Local.

Run with KLS_DYNAMODB_LOCAL_TESTS=1.
Uses a unique temporary table per test. Never targets AWS.
"""
import asyncio
import os
import time
import uuid
from datetime import datetime, timezone

import boto3
import pytest

from app.dynamo_repository import DynamoJobRepository
from shared.common.config import Settings
from shared.common.dynamo import DynamoTable
from shared.common.errors import AppError


pytestmark = pytest.mark.skipif(
    os.getenv("KLS_DYNAMODB_LOCAL_TESTS") != "1",
    reason="Set KLS_DYNAMODB_LOCAL_TESTS=1 to run DynamoDB Local integration tests",
)

ENDPOINT = os.environ.get("KLS_DYNAMODB_LOCAL_URL", "http://localhost:8010")
REGION = "ap-south-2"


def _job(document_id, owner_id="user-a", status="queued"):
    now = datetime.now(timezone.utc)
    return {
        "_id": str(uuid.uuid4()),
        "document_id": document_id,
        "owner_id": owner_id,
        "filename": "a.pdf",
        "storage_key": "k/1",
        "content_type": "application/pdf",
        "status": status,
        "attempts": 0,
        "error": None,
        "stats": None,
        "created_at": now,
        "updated_at": now,
        "started_at": None,
        "finished_at": None,
    }


@pytest.fixture
def repo():
    table_name = f"kls-ingestion-it-{uuid.uuid4().hex[:12]}"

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
    repository = DynamoJobRepository(table)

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


def test_find_active_returns_queued_or_processing_job(repo):
    job = _job("doc-1")

    async def run():
        await repo.create(job)
        queued = await repo.find_active("doc-1")
        await repo.claim(job["_id"])
        processing = await repo.find_active("doc-1")
        return queued, processing

    queued, processing = asyncio.run(run())

    assert queued is not None
    assert queued["_id"] == job["_id"]
    assert queued["status"] == "queued"
    assert processing is not None
    assert processing["status"] == "processing"


def test_find_active_returns_none_after_finish(repo):
    job = _job("doc-1")

    async def run():
        await repo.create(job)
        await repo.claim(job["_id"])
        await repo.finish(
            job["_id"], "completed", stats={"chunks": 3}
        )
        return await repo.find_active("doc-1")

    assert asyncio.run(run()) is None


def test_claim_can_only_be_won_once(repo):
    job = _job("doc-1")

    async def run():
        await repo.create(job)
        first = await repo.claim(job["_id"])
        second = await repo.claim(job["_id"])
        return first, second

    first, second = asyncio.run(run())

    assert first is not None
    assert first["status"] == "processing"
    assert first["attempts"] == 1
    assert second is None


def test_list_for_document_only_returns_matching_jobs(repo):
    first = _job("doc-1")
    second = _job("doc-2")

    async def run():
        await repo.create(first)
        await repo.create(second)
        return await repo.list_for_document("doc-1", limit=10)

    jobs = asyncio.run(run())

    assert len(jobs) == 1
    assert jobs[0]["_id"] == first["_id"]


def test_recover_requeues_processing_and_returns_active_jobs(repo):
    processing_job = _job("doc-1")
    queued_job = _job("doc-2")

    async def run():
        await repo.create(processing_job)
        await repo.claim(processing_job["_id"])
        await repo.create(queued_job)

        # by_active is a GSI and is eventually consistent.
        # Repeat recovery until both jobs become visible.
        expected = {processing_job["_id"], queued_job["_id"]}
        recovered = set()
        deadline = time.monotonic() + 10

        while time.monotonic() < deadline:
            recovered.update(await repo.recover())
            if expected.issubset(recovered):
                break
            await asyncio.sleep(0.2)

        after = await repo.get(processing_job["_id"])
        return recovered, after

    recovered, after = asyncio.run(run())

    assert {processing_job["_id"], queued_job["_id"]}.issubset(recovered)
    assert after["status"] == "queued"


def test_create_rejects_second_active_job_for_same_document(repo):
    first = _job("doc-1")
    second = _job("doc-1")

    async def run():
        await repo.create(first)
        await repo.create(second)

    with pytest.raises(AppError) as exc:
        asyncio.run(run())

    assert exc.value.status_code == 409
    assert exc.value.code == "job_already_active"


def test_create_allows_new_job_after_previous_job_finishes(repo):
    first = _job("doc-1")
    second = _job("doc-1")

    async def run():
        await repo.create(first)
        await repo.claim(first["_id"])
        await repo.finish(first["_id"], "completed", stats={"chunks": 1})
        await repo.create(second)
        return await repo.find_active("doc-1")

    active = asyncio.run(run())

    assert active is not None
    assert active["_id"] == second["_id"]


def test_create_takes_over_dangling_lock_after_crash(repo):
    stuck = _job("doc-1")

    async def run():
        await repo.create(stuck)
        await repo.claim(stuck["_id"])

        # Simulate a crash after terminal status update but before
        # the active lock can be deleted.
        await repo.table._run(
            repo.table.client.update_item,
            TableName=repo.table.table_name,
            Key={
                "pk": {"S": f"JOB#{stuck['_id']}"},
                "sk": {"S": "META"},
            },
            UpdateExpression="SET #status = :s REMOVE active_status",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":s": {"S": "failed"}},
        )

        new_job = _job("doc-1")
        await repo.create(new_job)
        return await repo.find_active("doc-1")

    active = asyncio.run(run())

    assert active is not None
    assert active["status"] == "queued"


def test_concurrent_create_only_allows_one_active_job_per_document(repo):
    jobs = [_job("doc-race") for _ in range(5)]

    async def run():
        return await asyncio.gather(
            *(repo.create(job) for job in jobs),
            return_exceptions=True,
        )

    results = asyncio.run(run())

    successes = [
        result for result in results
        if not isinstance(result, Exception)
    ]
    failures = [
        result for result in results
        if isinstance(result, Exception)
    ]

    assert len(successes) == 1
    assert len(failures) == 4
    assert all(
        isinstance(error, AppError)
        and error.code == "job_already_active"
        for error in failures
    )
