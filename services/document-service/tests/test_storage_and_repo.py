"""S3 storage via botocore's Stubber (validates real request shapes) and repository edge cases."""
import asyncio
import io

import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from app.repository import MongoDocumentRepository
from shared.common.config import Settings
from shared.common.errors import AppError
from shared.common.storage import S3ObjectStorage
from tests.fakes import FakeCollection

BUCKET = "documents"


def make_storage():
    import boto3

    settings = Settings(s3_bucket=BUCKET, s3_region="ap-south-2")
    client = boto3.client(
        "s3",
        region_name=settings.s3_region,
        aws_access_key_id="k",
        aws_secret_access_key="s",
    )
    stub = Stubber(client)
    return S3ObjectStorage(settings, client=client), stub


def test_put_get_delete_roundtrip():
    storage, stub = make_storage()
    stub.add_response("put_object", {}, {"Bucket": BUCKET, "Key": "u/1/a.txt", "Body": b"hi", "ContentType": "text/plain"})
    stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(b"hi"), 2)}, {"Bucket": BUCKET, "Key": "u/1/a.txt"})
    stub.add_response("delete_object", {}, {"Bucket": BUCKET, "Key": "u/1/a.txt"})
    with stub:
        async def run():
            await storage.put("u/1/a.txt", b"hi", "text/plain")
            assert await storage.get("u/1/a.txt") == b"hi"
            await storage.delete("u/1/a.txt")
        asyncio.run(run())
        stub.assert_no_pending_responses()


def test_missing_key_maps_to_404_and_other_errors_to_502():
    storage, stub = make_storage()
    stub.add_client_error("get_object", service_error_code="NoSuchKey", http_status_code=404)
    stub.add_client_error("put_object", service_error_code="InternalError", http_status_code=500)
    with stub:
        with pytest.raises(AppError) as e1:
            asyncio.run(storage.get("k"))
        with pytest.raises(AppError) as e2:
            asyncio.run(storage.put("k", b"x", "text/plain"))
    assert (e1.value.status_code, e1.value.code) == (404, "file_not_found")
    assert (e2.value.status_code, e2.value.code) == (502, "storage_unavailable")


def test_ping_and_ensure_bucket():
    storage, stub = make_storage()
    stub.add_response("head_bucket", {}, {"Bucket": BUCKET})                                   # ping ok
    stub.add_client_error("head_bucket", service_error_code="404", http_status_code=404)       # ping fails
    stub.add_client_error("head_bucket", service_error_code="404", http_status_code=404)       # ensure: missing
    stub.add_response(
    "create_bucket",
    {},
    {
        "Bucket": BUCKET,
        "CreateBucketConfiguration": {"LocationConstraint": "ap-south-2"},
    },
)
    stub.add_response("head_bucket", {}, {"Bucket": BUCKET})                                   # ensure: exists -> no create
    with stub:
        assert asyncio.run(storage.ping()) is True
        assert asyncio.run(storage.ping()) is False
        asyncio.run(storage.ensure_bucket())
        asyncio.run(storage.ensure_bucket())
        stub.assert_no_pending_responses()


def test_repository_indexes_and_conditional_update():
    col = FakeCollection()
    repo = MongoDocumentRepository(col)
    doc = {"_id": "1", "owner_id": "u", "sha256": "h", "status": "uploaded", "created_at": 1, "updated_at": 1}

    async def run():
        await repo.create(doc)
        assert col.indexes == ["owner_created", "owner_sha256"]
        assert await repo.update_status("1", "queued", only_if_in=["ready"]) is None            # condition not met
        assert (await repo.update_status("1", "queued", only_if_in=["uploaded"]))["status"] == "queued"
        assert await repo.update_status("1", "ready", not_in=["queued"]) is None
        assert await repo.update_status("missing", "ready") is None
        ready = await repo.update_status("1", "ready", fields={"chunk_count": 3})
        assert ready["chunk_count"] == 3 and ready["ready_at"] is not None
        await repo.update_status("1", "deleting")
        assert await repo.get("1", "u") is None and await repo.get("1", "u", include_deleting=True)
        assert await repo.find_by_hash("u", "h") is None
        await repo.delete("1")
        assert await repo.get("1", include_deleting=True) is None

    asyncio.run(run())
