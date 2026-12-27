"""DynamoDB access shared by every repository. boto3 is synchronous, so every call runs in a
worker thread (same pattern as shared/common/storage.py for S3).

Credential wiring is gated on settings.db_backend, not on whether keys happen to be set:
  - "dynamodb-local": explicit (dummy) access/secret keys + dynamodb_endpoint_url.
  - "dynamodb": no endpoint_url, no explicit keys ever passed (even if dynamodb_access_key /
    dynamodb_secret_key are non-empty) -- boto3's default credential provider chain supplies
    IAM role / IRSA credentials. A leftover local credential can never reach real AWS by accident.

Also provides the item codec every repository needs because DynamoDB has no native datetime type
and rejects Python float:
  - datetime <-> fixed-format UTC ISO-8601 string (sortable as a string, matches Mongo's
    tz_aware=True documents)
  - float <-> Decimal
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from botocore.exceptions import BotoCoreError, ClientError

from shared.common.config import Settings
from shared.common.errors import AppError

logger = logging.getLogger("dynamo")

_TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%f+00:00"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def dt_to_str(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime(_TS_FORMAT)


def str_to_dt(value: Optional[str]) -> Optional[datetime]:
    if value is None:
        return None
    return datetime.strptime(value, _TS_FORMAT).replace(tzinfo=timezone.utc)


def encode(value: Any) -> Any:
    """Python value -> DynamoDB-safe value, recursively. datetimes are left alone here: each
    repository converts its own named datetime fields with dt_to_str so callers can keep plain
    dict shapes identical to the Mongo repositories."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [encode(v) for v in value]
    return value


def decode(value: Any) -> Any:
    """DynamoDB value -> plain Python value, recursively. Decimal with a zero exponent (every
    integer field in this schema: counts, sizes, seq numbers) becomes int; anything else float."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


_serializer = None
_deserializer = None


def _codec():
    global _serializer, _deserializer
    if _serializer is None:
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

        _serializer, _deserializer = TypeSerializer(), TypeDeserializer()
    return _serializer, _deserializer


def to_item(doc: dict) -> dict:
    """Plain dict (floats, datetimes already stringified by the caller) -> low-level DynamoDB
    item (the {"S": ..., "N": ...} wire format used by the boto3 'dynamodb' client).

    An explicit None value is preserved as the DynamoDB NULL type ({"NULL": True}), never dropped.
    Several repositories store fields that are legitimately None (e.g. a document's
    status_detail, a job's error/stats before it fails, a user's password_hash for an
    SSO-provisioned account) and rely on that key existing on GetItem/round-trip so `from_item`
    yields a dict with the same keys the caller wrote -- silently omitting the key would make the
    key vanish from the item instead of reading back as None, which is a different (and for some
    callers incorrect) shape than what Mongo returns for the same document."""
    serializer, _ = _codec()
    return {k: serializer.serialize(v) for k, v in encode(doc).items()}


def serialize_value(value: Any) -> dict:
    """Single value -> low-level DynamoDB AttributeValue, for ExpressionAttributeValues. Unlike
    to_item(), this does NOT drop None (None is a legitimate value to SET, e.g. clearing
    status_detail) -- it serializes to the DynamoDB NULL type."""
    serializer, _ = _codec()
    return serializer.serialize(encode(value))


def from_item(item: Optional[dict]) -> Optional[dict]:
    """Low-level DynamoDB item -> plain dict with Decimal already converted to int/float."""
    if item is None:
        return None
    _, deserializer = _codec()
    return decode({k: deserializer.deserialize(v) for k, v in item.items()})


def map_dynamo_error(exc: Exception) -> AppError:
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code")
        if code == "ConditionalCheckFailedException":
            # Repositories check for this via is_conditional_failure() BEFORE calling this
            # mapper, because a failed condition is a normal "not found" / "already claimed"
            # outcome (None/False), not a 503. If it reaches here it means a caller did not
            # catch it, so surface it as a generic 409 rather than a scary 503.
            return AppError(409, "condition_failed", "The record changed before this update could apply")
    logger.error("DynamoDB error: %s", exc.__class__.__name__)
    return AppError(503, "database_unavailable", "Database is temporarily unavailable")


def is_conditional_failure(exc: Exception) -> bool:
    return isinstance(exc, ClientError) and exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def is_transaction_cancelled(exc: Exception, reason_code: str, index: int) -> bool:
    """True if a TransactWriteItems call failed because the item at `index` hit `reason_code`
    (e.g. "ConditionalCheckFailed" for the email/hash-lookup item in a create())."""
    if not (isinstance(exc, ClientError) and exc.response.get("Error", {}).get("Code") == "TransactionCanceledException"):
        return False
    reasons = exc.response.get("CancellationReasons", [])
    if index >= len(reasons):
        return False
    reason = reasons[index]
    return isinstance(reason, dict) and reason.get("Code") == reason_code


class DynamoTable:
    """Thin async wrapper around one boto3 DynamoDB client, shared by a service's repository.
    Table name and schema are the repository's concern; this class only owns the connection,
    the thread offload, and encode/decode of item dicts."""

    def __init__(self, settings: Settings, table_name: str, client=None):
        self.table_name = table_name
        self.backend = settings.db_backend
        if client is None:
            import boto3
            from botocore.config import Config

            if self.backend not in ("dynamodb-local", "dynamodb"):
                raise RuntimeError(f"Unknown DB_BACKEND '{self.backend}' for DynamoTable (use 'dynamodb-local' or 'dynamodb')")
            kwargs: dict = {
                "region_name": settings.dynamodb_region,
                "config": Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 3}),
            }
            if self.backend == "dynamodb-local":
                kwargs["endpoint_url"] = settings.dynamodb_endpoint_url
                kwargs["aws_access_key_id"] = settings.dynamodb_access_key
                kwargs["aws_secret_access_key"] = settings.dynamodb_secret_key
            # backend == "dynamodb": no endpoint_url, no static keys -- default credential chain only.
            client = boto3.client("dynamodb", **kwargs)
        self.client = client

    async def _run(self, fn, **kwargs):
        return await asyncio.to_thread(fn, **kwargs)

    async def ensure_table(self, key_schema: list[dict], attribute_definitions: list[dict],
                           global_secondary_indexes: Optional[list[dict]] = None,
                           local_secondary_indexes: Optional[list[dict]] = None) -> None:
        """Creates the table when running against DynamoDB Local. Against real AWS this only
        confirms the table exists (DescribeTable) -- production IAM should not include
        CreateTable; tables are provisioned by infrastructure-as-code, not application code."""
        try:
            response = await self._run(self.client.describe_table, TableName=self.table_name)
            if self.backend == "dynamodb":
                actual = response.get("Table", {})
                def normalized_keys(keys):
                    return sorted((x.get("AttributeName"), x.get("KeyType")) for x in keys or [])
                expected_primary = normalized_keys(key_schema)
                actual_primary = normalized_keys(actual.get("KeySchema"))
                if actual_primary != expected_primary:
                    raise RuntimeError(f"DynamoDB schema mismatch for {self.table_name}: primary key expected {expected_primary}, found {actual_primary}")
                expected_gsis = {x["IndexName"]: normalized_keys(x.get("KeySchema")) for x in (global_secondary_indexes or [])}
                expected_lsis = {x["IndexName"]: normalized_keys(x.get("KeySchema")) for x in (local_secondary_indexes or [])}
                actual_gsis = {x["IndexName"]: normalized_keys(x.get("KeySchema")) for x in actual.get("GlobalSecondaryIndexes", [])}
                actual_lsis = {x["IndexName"]: normalized_keys(x.get("KeySchema")) for x in actual.get("LocalSecondaryIndexes", [])}
                for kind, expected, found in (("GSI", expected_gsis, actual_gsis), ("LSI", expected_lsis, actual_lsis)):
                    for name, keys in expected.items():
                        if found.get(name) != keys:
                            raise RuntimeError(f"DynamoDB schema mismatch for {self.table_name}: required {kind} {name} with keys {keys}; found {found.get(name)}")
                if actual.get("TableStatus") != "ACTIVE":
                    raise RuntimeError(f"DynamoDB table {self.table_name} is not ACTIVE (status={actual.get('TableStatus')})")
            return
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise map_dynamo_error(exc)
        if self.backend != "dynamodb-local":
            raise RuntimeError(f"Table {self.table_name} does not exist and DB_BACKEND={self.backend} "
                               "does not auto-create tables; provision it via infrastructure-as-code")
        kwargs: dict = {
            "TableName": self.table_name,
            "KeySchema": key_schema,
            "AttributeDefinitions": attribute_definitions,
            "BillingMode": "PAY_PER_REQUEST",
        }
        if global_secondary_indexes:
            kwargs["GlobalSecondaryIndexes"] = global_secondary_indexes
        if local_secondary_indexes:
            kwargs["LocalSecondaryIndexes"] = local_secondary_indexes
        try:
            await self._run(self.client.create_table, **kwargs)
        except ClientError as exc:
            # Two coroutines/processes can both see ResourceNotFoundException from the
            # describe_table above and both call create_table concurrently (this repository is
            # called from request-handling code, not just a single startup script, and
            # create()/create_conversation() etc. all call ensure_indexes() defensively on every
            # write). Whoever loses that race gets ResourceInUseException, not a real failure --
            # the table is being created either way, so just wait for it like the winner does.
            if exc.response.get("Error", {}).get("Code") != "ResourceInUseException":
                raise map_dynamo_error(exc)
        waiter = self.client.get_waiter("table_exists")
        await self._run(waiter.wait, TableName=self.table_name)

    async def ping(self) -> bool:
        try:
            await self._run(self.client.describe_table, TableName=self.table_name)
            return True
        except Exception:
            return False
