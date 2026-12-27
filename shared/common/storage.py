"""S3-compatible object storage (MinIO locally, Amazon S3 in AWS).

MinIO uses its configured endpoint and local credentials. AWS S3 deliberately omits
endpoint_url and static credentials so boto3 uses its default credential provider chain
(environment/credential file/instance profile/IRSA). Bucket creation is opt-in for S3.
"""
import asyncio
import logging
from typing import Optional

from botocore.exceptions import BotoCoreError, ClientError
from botocore.config import Config

from shared.common.config import Settings
from shared.common.errors import AppError

logger = logging.getLogger("storage")

_NOT_FOUND = {"NoSuchKey", "NoSuchBucket", "404", "NotFound", "Not Found"}


class S3ObjectStorage:
    def __init__(self, settings: Settings, client=None):
        self.bucket = settings.s3_bucket
        self.region = settings.s3_region
        self.backend = settings.storage_backend.strip().lower()
        if self.backend not in {"minio", "s3"}:
            raise ValueError("STORAGE_BACKEND must be 'minio' or 's3'")
        self.auto_create_bucket = self.backend == "minio" or settings.s3_auto_create_bucket

        if client is None:
            import boto3

            kwargs: dict = {
                "region_name": settings.s3_region,
                "config": Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    connect_timeout=5,
                    read_timeout=60,
                    retries={"max_attempts": 3, "mode": "standard"},
                ),
            }
            if self.backend == "minio":
                if not settings.s3_endpoint_url:
                    raise ValueError("S3_ENDPOINT_URL is required when STORAGE_BACKEND=minio")
                kwargs["endpoint_url"] = settings.s3_endpoint_url
                if not settings.s3_access_key or not settings.s3_secret_key:
                    raise ValueError("S3_ACCESS_KEY and S3_SECRET_KEY are required when STORAGE_BACKEND=minio")
                kwargs["aws_access_key_id"] = settings.s3_access_key
                kwargs["aws_secret_access_key"] = settings.s3_secret_key
            # For backend=s3, do not pass endpoint_url or static credentials. boto3's
            # default provider chain supplies credentials (including EKS IRSA).
            client = boto3.client("s3", **kwargs)
        self.client = client

    @staticmethod
    def _error_code(exc: Exception) -> str:
        if isinstance(exc, ClientError):
            return str(exc.response.get("Error", {}).get("Code", ""))
        return ""

    @classmethod
    def _map(cls, exc: Exception) -> AppError:
        if cls._error_code(exc) in _NOT_FOUND:
            return AppError(404, "file_not_found", "Stored file not found")
        logger.error("Object storage error: %s", exc.__class__.__name__)
        return AppError(502, "storage_unavailable", "Object storage is unavailable")

    async def _run(self, fn, **kwargs):
        try:
            return await asyncio.to_thread(fn, **kwargs)
        except (ClientError, BotoCoreError) as exc:
            raise self._map(exc) from exc

    async def put(self, key: str, data: bytes, content_type: str, metadata: Optional[dict[str, str]] = None) -> None:
        args = {"Bucket": self.bucket, "Key": key, "Body": data, "ContentType": content_type}
        if metadata:
            args["Metadata"] = metadata
        await self._run(self.client.put_object, **args)

    async def get(self, key: str) -> bytes:
        def _get() -> bytes:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

        try:
            return await asyncio.to_thread(_get)
        except (ClientError, BotoCoreError) as exc:
            raise self._map(exc) from exc

    async def delete(self, key: str) -> None:
        await self._run(self.client.delete_object, Bucket=self.bucket, Key=key)

    async def exists(self, key: str) -> bool:
        try:
            await asyncio.to_thread(self.client.head_object, Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if self._error_code(exc) in _NOT_FOUND:
                return False
            raise self._map(exc) from exc
        except BotoCoreError as exc:
            raise self._map(exc) from exc

    async def ping(self) -> bool:
        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)
            return True
        except Exception:
            return False

    async def ensure_bucket(self) -> None:
        """Check bucket readiness; create only for local MinIO or explicit S3 opt-in."""
        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)
            if self.backend == "s3":
                location = await asyncio.to_thread(self.client.get_bucket_location, Bucket=self.bucket)
                actual_region = location.get("LocationConstraint") or "us-east-1"
                if actual_region != self.region:
                    raise AppError(503, "bucket_region_mismatch", f"S3 bucket is in {actual_region}, but S3_REGION is {self.region}")
            return
        except AppError:
            raise
        except ClientError as exc:
            if self._error_code(exc) not in _NOT_FOUND:
                raise self._map(exc) from exc
            if not self.auto_create_bucket:
                raise AppError(503, "bucket_not_found", "Configured S3 bucket does not exist") from exc
        except BotoCoreError as exc:
            raise self._map(exc) from exc

        kwargs = {"Bucket": self.bucket}
        if self.region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": self.region}
        await self._run(self.client.create_bucket, **kwargs)
        logger.info("Created local/explicitly configured object-storage bucket %s", self.bucket)
