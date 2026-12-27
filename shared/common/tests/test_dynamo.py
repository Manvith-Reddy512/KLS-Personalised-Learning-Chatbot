"""Tests for shared/common/dynamo.py that need no AWS/DynamoDB at all: the datetime<->string and
float<->Decimal codec, and the error-classification helpers. Requires botocore (for ClientError)
but not moto or a running DynamoDB."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

botocore = pytest.importorskip("botocore")
from botocore.exceptions import ClientError  # noqa: E402

from shared.common.dynamo import (  # noqa: E402
    decode, dt_to_str, encode, from_item, is_conditional_failure, is_transaction_cancelled, map_dynamo_error,
    str_to_dt, to_item,
)
from shared.common.errors import AppError  # noqa: E402


def test_datetime_roundtrip_is_sortable_as_a_string():
    a = datetime(2026, 1, 1, 0, 0, 0, 0, tzinfo=timezone.utc)
    b = datetime(2026, 1, 1, 0, 0, 0, 1, tzinfo=timezone.utc)  # 1 microsecond later
    sa, sb = dt_to_str(a), dt_to_str(b)
    assert sa < sb  # string order must match time order
    assert str_to_dt(sa) == a
    assert str_to_dt(sb) == b


def test_dt_to_str_normalizes_naive_datetime_to_utc():
    naive = datetime(2026, 6, 1, 12, 0, 0)
    assert dt_to_str(naive) == dt_to_str(naive.replace(tzinfo=timezone.utc))


def test_dt_to_str_and_str_to_dt_handle_none():
    assert dt_to_str(None) is None
    assert str_to_dt(None) is None


def test_encode_converts_float_to_decimal_recursively():
    out = encode({"score": 0.87, "nested": {"x": [1.5, 2]}, "name": "doc"})
    assert out["score"] == Decimal("0.87")
    assert out["nested"]["x"][0] == Decimal("1.5")
    assert out["nested"]["x"][1] == 2  # untouched int


def test_decode_converts_integral_decimal_to_int_and_other_to_float():
    out = decode({"count": Decimal("3"), "score": Decimal("0.5"), "items": [Decimal("1"), Decimal("1.25")]})
    assert out["count"] == 3 and isinstance(out["count"], int)
    assert out["score"] == 0.5 and isinstance(out["score"], float)
    assert out["items"] == [1, 1.25]


def test_map_dynamo_error_returns_503_database_unavailable_for_generic_failures():
    exc = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "x"}}, "PutItem")
    mapped = map_dynamo_error(exc)
    assert isinstance(mapped, AppError)
    assert mapped.status_code == 503 and mapped.code == "database_unavailable"


def test_is_conditional_failure_detects_the_specific_code():
    cond = ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "x"}}, "UpdateItem")
    other = ClientError({"Error": {"Code": "ValidationException", "Message": "x"}}, "UpdateItem")
    assert is_conditional_failure(cond) is True
    assert is_conditional_failure(other) is False
    assert is_conditional_failure(RuntimeError("not even a ClientError")) is False


def test_to_item_preserves_a_top_level_none_as_dynamodb_null_rather_than_dropping_the_key():
    item = to_item({"status_detail": None, "name": "doc"})
    assert item["status_detail"] == {"NULL": True}  # key present, not silently omitted
    assert "status_detail" in item


def test_to_item_and_from_item_round_trip_a_top_level_none():
    doc = {"error": None, "status": "queued"}
    round_tripped = from_item(to_item(doc))
    assert round_tripped == doc
    assert "error" in round_tripped and round_tripped["error"] is None


def test_to_item_and_from_item_round_trip_a_nested_none():
    doc = {"stats": {"chunks": 3, "warning": None}, "outer_null": None, "items": [None, 1, "x"]}
    round_tripped = from_item(to_item(doc))
    assert round_tripped == doc
    assert round_tripped["stats"]["warning"] is None
    assert round_tripped["outer_null"] is None
    assert round_tripped["items"][0] is None


def test_is_transaction_cancelled_checks_the_reason_at_the_given_index():
    exc = ClientError(
        {"Error": {"Code": "TransactionCanceledException", "Message": "x"},
         "CancellationReasons": [{"Code": "None"}, {"Code": "ConditionalCheckFailed"}]},
        "TransactWriteItems",
    )
    assert is_transaction_cancelled(exc, "ConditionalCheckFailed", 1) is True
    assert is_transaction_cancelled(exc, "ConditionalCheckFailed", 0) is False
    assert is_transaction_cancelled(RuntimeError("nope"), "ConditionalCheckFailed", 0) is False
