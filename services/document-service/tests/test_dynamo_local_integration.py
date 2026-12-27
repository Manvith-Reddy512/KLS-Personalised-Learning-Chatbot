
"""DynamoDocumentRepository integration tests against DynamoDB Local.

Run with KLS_DYNAMODB_LOCAL_TESTS=1.
Uses a unique temporary table per test. Never targets AWS.
"""
import asyncio
import os
import uuid
from datetime import datetime, timezone

import boto3
import pytest

from app.dynamo_repository import DynamoDocumentRepository
from shared.common.config import Settings
from shared.common.dynamo import DynamoTable


pytestmark = pytest.mark.skipif(
    os.getenv("KLS_DYNAMODB_LOCAL_TESTS") != "1",
    reason="Set KLS_DYNAMODB_LOCAL_TESTS=1 to run DynamoDB Local integration tests",
)

ENDPOINT = os.environ.get("KLS_DYNAMODB_LOCAL_URL", "http://localhost:8010")
REGION = "ap-south-2"


def _doc(owner_id: str, sha256: str = "deadbeef") -> dict:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(uuid.uuid4()),
        "owner_id": owner_id,
        "title": "Notes.pdf",
        "filename": "Notes.pdf",
        "content_type": "application/pdf",
        "size_bytes": 1024,
        "sha256": sha256,
        "storage_key": "k/1",
        "description": None,
        "tags": [],
        "status": "uploaded",
        "status_detail": None,
        "chunk_count": 0,
        "page_count": 0,
        "created_at": now,
        "updated_at": now,
        "ready_at": None,
    }


@pytest.fixture
def repo():
    table_name = f"kls-documents-it-{uuid.uuid4().hex[:12]}"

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
    repository = DynamoDocumentRepository(table)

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


def test_get_with_wrong_owner_returns_none_not_the_document(repo):
    doc = _doc("user-a")

    async def run():
        await repo.create(doc)
        return await repo.get(doc["_id"], owner_id="user-b")

    assert asyncio.run(run()) is None


def test_internal_get_without_owner_still_works_for_the_ingestion_callback(repo):
    doc = _doc("user-a")

    async def run():
        await repo.create(doc)
        return await repo.get(doc["_id"])

    found = asyncio.run(run())
    assert found is not None and found["_id"] == doc["_id"]


def test_find_by_hash_is_scoped_to_the_owner(repo):
    doc = _doc("user-a", sha256="same-hash")

    async def run():
        await repo.create(doc)
        same_owner = await repo.find_by_hash("user-a", "same-hash")
        other_owner = await repo.find_by_hash("user-b", "same-hash")
        return same_owner, other_owner

    same_owner, other_owner = asyncio.run(run())
    assert same_owner is not None and same_owner["_id"] == doc["_id"]
    assert other_owner is None


def test_update_status_only_if_in_blocks_an_out_of_order_transition(repo):
    doc = _doc("user-a")
    doc["status"] = "processing"

    async def run():
        await repo.create(doc)
        await repo.update_status(
            doc["_id"], "failed", only_if_in=["processing"]
        )
        return await repo.update_status(
            doc["_id"], "ready", only_if_in=["processing"]
        )

    result = asyncio.run(run())
    assert result is None


def test_update_status_sets_ready_at_when_becoming_ready(repo):
    doc = _doc("user-a")
    doc["status"] = "processing"

    async def run():
        await repo.create(doc)
        return await repo.update_status(
            doc["_id"], "ready", only_if_in=["processing"]
        )

    updated = asyncio.run(run())
    assert updated["status"] == "ready"
    assert isinstance(updated["ready_at"], datetime)


def test_list_excludes_deleting_documents_by_default(repo):
    a = _doc("user-a")
    b = _doc("user-a", sha256="other-hash")
    b["status"] = "deleting"

    async def run():
        await repo.create(a)
        await repo.create(b)
        return await repo.list("user-a", status=None, limit=10, offset=0)

    page, total = asyncio.run(run())
    ids = {d["_id"] for d in page}

    assert a["_id"] in ids
    assert b["_id"] not in ids
    assert total == 1


def test_update_fields_is_rejected_for_a_document_being_deleted(repo):
    doc = _doc("user-a")
    doc["status"] = "deleting"

    async def run():
        await repo.create(doc)
        return await repo.update_fields(
            doc["_id"], "user-a", {"title": "renamed"}
        )

    assert asyncio.run(run()) is None


def test_delete_removes_both_the_document_and_its_hash_lookup(repo):
    doc = _doc("user-a", sha256="to-be-deleted-hash")

    async def run():
        await repo.create(doc)
        await repo.delete(doc["_id"])

        still_there = await repo.get(
            doc["_id"], include_deleting=True
        )

        lookup_item = await repo.table._run(
            repo.table.client.get_item,
            TableName=repo.table.table_name,
            Key={
                "pk": {"S": "HASH#user-a#to-be-deleted-hash"},
                "sk": {"S": "LOOKUP"},
            },
            ConsistentRead=True,
        )

        return still_there, lookup_item.get("Item")

    still_there, lookup_item = asyncio.run(run())

    assert still_there is None
    assert lookup_item is None


def test_delete_lets_the_same_content_be_reuploaded_afterward(repo):
    doc = _doc("user-a", sha256="reupload-hash")

    async def run():
        await repo.create(doc)
        await repo.delete(doc["_id"])

        new_doc = _doc("user-a", sha256="reupload-hash")
        await repo.create(new_doc)

        return await repo.find_by_hash("user-a", "reupload-hash")

    found = asyncio.run(run())
    assert found is not None


def test_delete_of_unknown_document_is_a_safe_no_op(repo):
    assert asyncio.run(repo.delete(str(uuid.uuid4()))) is None


def test_delete_does_not_remove_a_hash_lookup_already_repointed_to_a_newer_document(repo, monkeypatch):
    original = _doc("user-a", sha256="race-hash")
    newer = _doc("user-a", sha256="race-hash")

    async def run():
        await repo.create(original)
        snapshot = await repo.get(original["_id"], include_deleting=True)
        await repo.delete(original["_id"])
        await repo.create(newer)
        real_get = repo.get

        async def delayed_get(doc_id, *args, **kwargs):
            if doc_id == original["_id"]:
                return snapshot
            return await real_get(doc_id, *args, **kwargs)

        monkeypatch.setattr(repo, "get", delayed_get)
        await repo.delete(original["_id"])
        return await repo.find_by_hash("user-a", "race-hash")

    found = asyncio.run(run())
    assert found is not None
    assert found["_id"] == newer["_id"]


def test_list_count_is_correct_across_more_than_one_query_page(repo):
    owner = "user-count"
    docs = [
        _doc(owner, sha256=f"hash-{i}")
        for i in range(30)
    ]

    async def run():
        for doc in docs:
            await repo.create(doc)

        return await repo.list(
            owner, status=None, limit=5, offset=0
        )

    page, total = asyncio.run(run())

    assert total == 30
    assert len(page) == 5
