import asyncio
import io

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from shared.common.config import Settings
from shared.common.errors import AppError
from shared.common.storage import S3ObjectStorage


def _client():
    return boto3.client(
        "s3", region_name="ap-south-2",
        aws_access_key_id="test", aws_secret_access_key="test-secret",
    )


def test_minio_client_uses_endpoint_and_configured_credentials(monkeypatch):
    captured = {}
    monkeypatch.setattr(boto3, "client", lambda service, **kwargs: captured.update(service=service, **kwargs) or object())
    storage = S3ObjectStorage(Settings(
        storage_backend="minio", s3_endpoint_url="http://minio:9000",
        s3_access_key="local-user", s3_secret_key="local-secret",
    ))
    assert storage.backend == "minio"
    assert captured["endpoint_url"] == "http://minio:9000"
    assert captured["aws_access_key_id"] == "local-user"
    assert captured["aws_secret_access_key"] == "local-secret"


def test_s3_client_ignores_minio_endpoint_and_static_credentials(monkeypatch):
    captured = {}
    monkeypatch.setattr(boto3, "client", lambda service, **kwargs: captured.update(service=service, **kwargs) or object())
    storage = S3ObjectStorage(Settings(
        storage_backend="s3", s3_endpoint_url="http://minio:9000",
        s3_access_key="stale-local-user", s3_secret_key="stale-local-secret",
    ))
    assert storage.backend == "s3"
    assert "endpoint_url" not in captured
    assert "aws_access_key_id" not in captured
    assert "aws_secret_access_key" not in captured


def test_invalid_storage_backend_rejected():
    with pytest.raises(ValueError, match="STORAGE_BACKEND"):
        S3ObjectStorage(Settings(storage_backend="other"), client=_client())


def test_upload_download_delete_metadata_and_exists():
    client = _client()
    storage = S3ObjectStorage(Settings(s3_bucket="documents"), client=client)
    stub = Stubber(client)
    stub.add_response("put_object", {}, {
        "Bucket": "documents", "Key": "users/u1/a.pdf", "Body": b"pdf",
        "ContentType": "application/pdf", "Metadata": {"owner": "u1"},
    })
    stub.add_response("head_object", {"ContentLength": 3}, {"Bucket": "documents", "Key": "users/u1/a.pdf"})
    stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(b"pdf"), 3)}, {
        "Bucket": "documents", "Key": "users/u1/a.pdf",
    })
    stub.add_response("delete_object", {}, {"Bucket": "documents", "Key": "users/u1/a.pdf"})
    with stub:
        async def run():
            await storage.put("users/u1/a.pdf", b"pdf", "application/pdf", {"owner": "u1"})
            assert await storage.exists("users/u1/a.pdf") is True
            assert await storage.get("users/u1/a.pdf") == b"pdf"
            await storage.delete("users/u1/a.pdf")
        asyncio.run(run())
        stub.assert_no_pending_responses()


def test_exists_returns_false_for_missing_object():
    client = _client()
    storage = S3ObjectStorage(Settings(s3_bucket="documents"), client=client)
    stub = Stubber(client)
    stub.add_client_error("head_object", service_error_code="404", http_status_code=404,
                          expected_params={"Bucket": "documents", "Key": "missing"})
    with stub:
        assert asyncio.run(storage.exists("missing")) is False


def test_s3_bucket_is_not_created_without_explicit_opt_in():
    client = _client()
    storage = S3ObjectStorage(Settings(storage_backend="s3", s3_bucket="documents"), client=client)
    stub = Stubber(client)
    stub.add_client_error("head_bucket", service_error_code="404", http_status_code=404,
                          expected_params={"Bucket": "documents"})
    with stub, pytest.raises(AppError) as exc:
        asyncio.run(storage.ensure_bucket())
    assert exc.value.code == "bucket_not_found"
    stub.assert_no_pending_responses()


def test_minio_bucket_creation_remains_enabled_for_local_development():
    client = _client()
    storage = S3ObjectStorage(Settings(
        storage_backend="minio", s3_bucket="documents", s3_region="ap-south-2"
    ), client=client)
    stub = Stubber(client)
    stub.add_client_error("head_bucket", service_error_code="404", http_status_code=404,
                          expected_params={"Bucket": "documents"})
    stub.add_response("create_bucket", {}, {
        "Bucket": "documents", "CreateBucketConfiguration": {"LocationConstraint": "ap-south-2"},
    })
    with stub:
        asyncio.run(storage.ensure_bucket())
        stub.assert_no_pending_responses()


def test_s3_bucket_creation_requires_explicit_opt_in():
    client = _client()
    storage = S3ObjectStorage(Settings(
        storage_backend="s3", s3_bucket="documents", s3_region="ap-south-2",
        s3_auto_create_bucket=True,
    ), client=client)
    stub = Stubber(client)
    stub.add_client_error("head_bucket", service_error_code="404", http_status_code=404,
                          expected_params={"Bucket": "documents"})
    stub.add_response("create_bucket", {}, {
        "Bucket": "documents", "CreateBucketConfiguration": {"LocationConstraint": "ap-south-2"},
    })
    with stub:
        asyncio.run(storage.ensure_bucket())
        stub.assert_no_pending_responses()
