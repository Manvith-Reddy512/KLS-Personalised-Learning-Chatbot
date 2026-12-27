
"""DynamoChatRepository integration tests against DynamoDB Local.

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

from app.dynamo_repository import DynamoChatRepository
from shared.common.config import Settings
from shared.common.dynamo import DynamoTable
from shared.common.errors import AppError


pytestmark = pytest.mark.skipif(
    os.getenv("KLS_DYNAMODB_LOCAL_TESTS") != "1",
    reason="Set KLS_DYNAMODB_LOCAL_TESTS=1 to run DynamoDB Local integration tests",
)

ENDPOINT = os.environ.get("KLS_DYNAMODB_LOCAL_URL", "http://localhost:8010")
REGION = "ap-south-2"


def _conv(owner_id="user-a"):
    now = datetime.now(timezone.utc)
    return {
        "_id": str(uuid.uuid4()),
        "owner_id": owner_id,
        "title": "New chat",
        "selected_document_ids": [],
        "message_count": 0,
        "created_at": now,
        "updated_at": now,
    }


def _msg(conv_id, owner_id, seq, role):
    return {
        "_id": str(uuid.uuid4()),
        "conversation_id": conv_id,
        "owner_id": owner_id,
        "seq": seq,
        "role": role,
        "content": f"{role} message",
        "sources": [{"score": 0.87}],
        "created_at": datetime.now(timezone.utc),
    }


@pytest.fixture
def repo():
    table_name = f"kls-chat-it-{uuid.uuid4().hex[:12]}"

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
    repository = DynamoChatRepository(table)

    try:
        # Create the table before tests that read/delete unknown conversations.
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


def test_user_cannot_read_another_users_conversation(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)
        return await repo.get_conversation(conv["_id"], "user-b")

    assert asyncio.run(run()) is None


def test_owner_can_read_their_own_conversation(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)
        return await repo.get_conversation(conv["_id"], "user-a")

    found = asyncio.run(run())

    assert found is not None
    assert found["_id"] == conv["_id"]
    assert found["owner_id"] == "user-a"


def test_update_document_scope_updates_only_owned_conversation(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        wrong_owner = await repo.update_document_scope(
            conv["_id"], "user-b", ["doc-wrong"]
        )
        updated = await repo.update_document_scope(
            conv["_id"], "user-a", ["doc-1", "doc-2"]
        )
        return wrong_owner, updated

    wrong_owner, updated = asyncio.run(run())

    assert wrong_owner is None
    assert updated is not None
    assert updated["selected_document_ids"] == ["doc-1", "doc-2"]
    assert updated["owner_id"] == "user-a"


def test_add_exchange_assigns_contiguous_sequences_and_updates_count(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        await repo.add_exchange(
            conv["_id"],
            "user-a",
            _msg(conv["_id"], "user-a", 0, "user"),
            _msg(conv["_id"], "user-a", 0, "assistant"),
        )

        messages = await repo.recent_messages(conv["_id"], "user-a", 10)
        updated = await repo.get_conversation(conv["_id"], "user-a")
        return messages, updated

    messages, updated = asyncio.run(run())

    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert [m["seq"] for m in messages] == [0, 1]
    assert messages[0]["sources"][0]["score"] == 0.87
    assert updated["message_count"] == 2


def test_add_exchange_rejects_unknown_or_wrong_owner_conversation(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        with pytest.raises(AppError) as exc:
            await repo.add_exchange(
                conv["_id"],
                "user-b",
                _msg(conv["_id"], "user-b", 0, "user"),
                _msg(conv["_id"], "user-b", 0, "assistant"),
            )
        return exc.value

    error = asyncio.run(run())

    assert error.status_code == 404
    assert error.code == "conversation_not_found"


def test_messages_are_isolated_by_conversation(repo):
    first = _conv("user-a")
    second = _conv("user-a")

    async def run():
        await repo.create_conversation(first)
        await repo.create_conversation(second)

        await repo.add_exchange(
            first["_id"],
            "user-a",
            _msg(first["_id"], "user-a", 0, "user"),
            _msg(first["_id"], "user-a", 0, "assistant"),
        )
        await repo.add_exchange(
            second["_id"],
            "user-a",
            _msg(second["_id"], "user-a", 0, "user"),
            _msg(second["_id"], "user-a", 0, "assistant"),
        )

        return await repo.list_messages(first["_id"], "user-a", 10, 0)

    messages = asyncio.run(run())

    assert len(messages) == 2
    assert all(m["conversation_id"] == first["_id"] for m in messages)


def test_recent_messages_returns_last_messages_oldest_first(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        for _ in range(4):
            await repo.add_exchange(
                conv["_id"],
                "user-a",
                _msg(conv["_id"], "user-a", 0, "user"),
                _msg(conv["_id"], "user-a", 0, "assistant"),
            )

        recent = await repo.recent_messages(conv["_id"], "user-a", 3)
        empty = await repo.recent_messages(conv["_id"], "user-a", 0)
        return recent, empty

    recent, empty = asyncio.run(run())

    assert len(recent) == 3
    assert [m["seq"] for m in recent] == [5, 6, 7]
    assert empty == []


def test_list_messages_supports_limit_and_offset(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        for _ in range(4):
            await repo.add_exchange(
                conv["_id"],
                "user-a",
                _msg(conv["_id"], "user-a", 0, "user"),
                _msg(conv["_id"], "user-a", 0, "assistant"),
            )

        first_page = await repo.list_messages(conv["_id"], "user-a", 3, 0)
        second_page = await repo.list_messages(conv["_id"], "user-a", 3, 3)
        return first_page, second_page

    first_page, second_page = asyncio.run(run())

    assert [m["seq"] for m in first_page] == [0, 1, 2]
    assert [m["seq"] for m in second_page] == [3, 4, 5]


def test_list_conversations_returns_owner_scoped_total_and_pagination(repo):
    async def run():
        for _ in range(5):
            await repo.create_conversation(_conv("user-a"))

        await repo.create_conversation(_conv("user-b"))

        first_page = await repo.list_conversations("user-a", 2, 0)
        second_page = await repo.list_conversations("user-a", 2, 2)
        return first_page, second_page

    (first, total1), (second, total2) = asyncio.run(run())

    assert total1 == 5
    assert total2 == 5
    assert len(first) == 2
    assert len(second) == 2
    assert {c["owner_id"] for c in first + second} == {"user-a"}


def test_list_conversations_orders_updated_items_newest_first(repo):
    first = _conv("user-a")
    second = _conv("user-a")

    async def run():
        await repo.create_conversation(first)

        # Move the first conversation's updated_at forward.
        await repo.update_document_scope(
            first["_id"], "user-a", ["doc-1"]
        )

        await repo.create_conversation(second)

        # Update the second conversation so its sort timestamp is newest.
        await repo.update_document_scope(
            second["_id"], "user-a", ["doc-2"]
        )

        return await repo.list_conversations("user-a", 10, 0)

    page, total = asyncio.run(run())

    assert total == 2
    assert len(page) == 2
    assert page[0]["_id"] == second["_id"]


def test_delete_conversation_removes_only_target_conversation_and_messages(repo):
    first = _conv("user-a")
    second = _conv("user-a")

    async def run():
        await repo.create_conversation(first)
        await repo.create_conversation(second)

        await repo.add_exchange(
            first["_id"],
            "user-a",
            _msg(first["_id"], "user-a", 0, "user"),
            _msg(first["_id"], "user-a", 0, "assistant"),
        )
        await repo.add_exchange(
            second["_id"],
            "user-a",
            _msg(second["_id"], "user-a", 0, "user"),
            _msg(second["_id"], "user-a", 0, "assistant"),
        )

        deleted = await repo.delete_conversation(first["_id"], "user-a")
        first_after = await repo.get_conversation(first["_id"], "user-a")
        second_after = await repo.get_conversation(second["_id"], "user-a")
        remaining = await repo.list_messages(second["_id"], "user-a", 10, 0)
        removed_messages = await repo.list_messages(first["_id"], "user-a", 10, 0)

        return deleted, first_after, second_after, remaining, removed_messages

    deleted, first_after, second_after, remaining, removed_messages = asyncio.run(run())

    assert deleted is True
    assert first_after is None
    assert second_after is not None
    assert len(remaining) == 2
    assert removed_messages == []


def test_delete_unknown_or_other_users_conversation_returns_false(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        wrong_owner = await repo.delete_conversation(conv["_id"], "user-b")
        unknown = await repo.delete_conversation(str(uuid.uuid4()), "user-a")
        still_exists = await repo.get_conversation(conv["_id"], "user-a")

        return wrong_owner, unknown, still_exists

    wrong_owner, unknown, still_exists = asyncio.run(run())

    assert wrong_owner is False
    assert unknown is False
    assert still_exists is not None


def test_concurrent_exchanges_receive_unique_contiguous_sequences(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        async def one_exchange():
            await repo.add_exchange(
                conv["_id"],
                "user-a",
                _msg(conv["_id"], "user-a", 0, "user"),
                _msg(conv["_id"], "user-a", 0, "assistant"),
            )

        await asyncio.gather(*(one_exchange() for _ in range(8)))

        messages = await repo.list_messages(conv["_id"], "user-a", 100, 0)
        updated = await repo.get_conversation(conv["_id"], "user-a")
        return messages, updated

    messages, updated = asyncio.run(run())

    sequences = [m["seq"] for m in messages]

    assert len(sequences) == 16
    assert len(set(sequences)) == 16
    assert sequences == list(range(16))
    assert updated["message_count"] == 16



def test_failed_exchange_does_not_advance_counter_or_store_messages(repo, monkeypatch):
    from botocore.exceptions import ClientError

    conv = _conv("user-a")

    def fail_transaction(**kwargs):
        raise ClientError(
            {
                "Error": {
                    "Code": "InternalServerError",
                    "Message": "simulated failure",
                }
            },
            "TransactWriteItems",
        )

    async def run():
        await repo.create_conversation(conv)

        monkeypatch.setattr(
            repo.table.client,
            "transact_write_items",
            fail_transaction,
        )

        with pytest.raises(AppError) as exc:
            await repo.add_exchange(
                conv["_id"],
                "user-a",
                _msg(conv["_id"], "user-a", 0, "user"),
                _msg(conv["_id"], "user-a", 0, "assistant"),
            )

        updated = await repo.get_conversation(conv["_id"], "user-a")
        messages = await repo.list_messages(conv["_id"], "user-a", 10, 0)
        return exc.value, updated, messages

    error, updated, messages = asyncio.run(run())

    assert error.status_code == 503
    assert updated["message_count"] == 0
    assert messages == []


def test_delete_retries_unprocessed_batch_write_items(repo, monkeypatch):
    conv = _conv("user-a")
    calls = {"count": 0}
    real_batch_write = repo.table.client.batch_write_item

    async def run():
        await repo.create_conversation(conv)

        for _ in range(3):
            await repo.add_exchange(
                conv["_id"],
                "user-a",
                _msg(conv["_id"], "user-a", 0, "user"),
                _msg(conv["_id"], "user-a", 0, "assistant"),
            )

        def flaky_batch_write(**kwargs):
            calls["count"] += 1
            response = real_batch_write(**kwargs)

            if calls["count"] == 1:
                table_name = repo.table.table_name
                requests = kwargs["RequestItems"][table_name]

                # The real delete is performed, but one request is reported
                # as unprocessed to simulate a partial BatchWriteItem response.
                response = dict(response)
                response["UnprocessedItems"] = {
                    table_name: [requests[-1]]
                }

            return response

        monkeypatch.setattr(
            repo.table.client,
            "batch_write_item",
            flaky_batch_write,
        )

        deleted = await repo.delete_conversation(conv["_id"], "user-a")
        after = await repo.get_conversation(conv["_id"], "user-a")
        remaining = await repo.list_messages(conv["_id"], "user-a", 20, 0)

        return deleted, after, remaining

    deleted, after, remaining = asyncio.run(run())

    assert deleted is True
    assert after is None
    assert remaining == []
    assert calls["count"] >= 2
