"""Opt-in integration test against a REAL S3-compatible server (Silo/MinIO). Run:
    $env:KLS_INTEGRATION="1"; pytest services/document-service/tests/test_integration_s3.py
Defaults match docker compose: S3_ENDPOINT_URL=http://localhost:9000, minioadmin / minioadmin123."""
import asyncio
import os
import uuid

import pytest

from shared.common.config import Settings
from shared.common.errors import AppError
from shared.common.storage import S3ObjectStorage

pytestmark = pytest.mark.skipif(os.environ.get("KLS_INTEGRATION") != "1", reason="set KLS_INTEGRATION=1")


def make(bucket: str) -> S3ObjectStorage:
    return S3ObjectStorage(Settings(
        s3_endpoint_url=os.environ.get("S3_ENDPOINT_URL", "http://localhost:9000"),
        s3_access_key=os.environ.get("S3_ACCESS_KEY", "minioadmin"),
        s3_secret_key=os.environ.get("S3_SECRET_KEY", "minioadmin123"),
        s3_bucket=bucket))


def test_bucket_creation_and_object_roundtrip():
    storage = make(f"kls-it-{uuid.uuid4().hex[:10]}")
    key = "user-1/doc-1/ünïcode name.pdf"
    payload = os.urandom(300_000)

    async def go():
        assert await storage.ping() is False                      # bucket does not exist yet
        await storage.ensure_bucket()
        await storage.ensure_bucket()                             # idempotent
        assert await storage.ping() is True
        await storage.put(key, payload, "application/pdf")
        assert await storage.get(key) == payload
        await storage.delete(key)
        await storage.delete(key)                                 # idempotent
        with pytest.raises(AppError) as e:
            await storage.get(key)
        assert (e.value.status_code, e.value.code) == (404, "file_not_found")
        await asyncio.to_thread(storage.client.delete_bucket, Bucket=storage.bucket)

    asyncio.run(go())
