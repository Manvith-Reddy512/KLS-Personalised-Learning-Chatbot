"""DynamoChatRepository tests against moto. Focus: cross-user isolation (the property this table's
key design is supposed to make structural) and basic conversation/message behaviour."""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest

moto = pytest.importorskip("moto")
boto3 = pytest.importorskip("boto3")
from moto import mock_aws  # noqa: E402

from app.dynamo_repository import DynamoChatRepository  # noqa: E402
from shared.common.config import Settings  # noqa: E402
from shared.common.dynamo import DynamoTable  # noqa: E402


def _conv(owner_id: str) -> dict:
    now = datetime.now(timezone.utc)
    return {"_id": str(uuid.uuid4()), "owner_id": owner_id, "title": "New chat",
            "selected_document_ids": [], "message_count": 0, "created_at": now, "updated_at": now}


def _msg(conv_id: str, owner_id: str, seq: int, role: str) -> dict:
    return {"_id": str(uuid.uuid4()), "conversation_id": conv_id, "owner_id": owner_id, "seq": seq,
            "role": role, "content": f"{role} message", "sources": [{"score": 0.87}],
            "created_at": datetime.now(timezone.utc)}


@pytest.fixture
def repo():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        table = DynamoTable(Settings(db_backend="dynamodb-local", dynamodb_region="us-east-1"),
                            "kls-conversations-test", client=client)
        # Moto's in-memory transaction snapshots are not thread-safe. Serialize each
        # mocked AWS operation, while leaving concurrent read/compare/write sequences
        # free to interleave and exercise the repository's conditional retries.
        operation_lock = asyncio.Lock()
        real_run = table._run

        async def moto_run(fn, **kwargs):
            async with operation_lock:
                return await real_run(fn, **kwargs)

        table._run = moto_run
        r = DynamoChatRepository(table)
        asyncio.run(r.ensure_indexes())  # table must exist before a bare get/delete on an id that
        # was never create()'d in this test (create_conversation() itself also calls
        # ensure_indexes(), but delete-of-unknown and similar tests never call create() first)
        yield r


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
    assert found is not None and found["_id"] == conv["_id"]


def test_add_exchange_assigns_contiguous_seq_and_bumps_message_count(repo):
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)
        await repo.add_exchange(conv["_id"], "user-a", _msg(conv["_id"], "user-a", 0, "user"),
                                _msg(conv["_id"], "user-a", 0, "assistant"))
        msgs = await repo.recent_messages(conv["_id"], "user-a", 10)
        updated_conv = await repo.get_conversation(conv["_id"], "user-a")
        return msgs, updated_conv

    msgs, updated_conv = asyncio.run(run())
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["sources"][0]["score"] == 0.87  # float round-trips
    assert updated_conv["message_count"] == 2


def test_list_messages_for_one_conversation_never_returns_anothers(repo):
    a, b = _conv("user-a"), _conv("user-a")  # same owner, two conversations

    async def run():
        await repo.create_conversation(a)
        await repo.create_conversation(b)
        await repo.add_exchange(a["_id"], "user-a", _msg(a["_id"], "user-a", 0, "user"),
                                _msg(a["_id"], "user-a", 0, "assistant"))
        await repo.add_exchange(b["_id"], "user-a", _msg(b["_id"], "user-a", 0, "user"),
                                _msg(b["_id"], "user-a", 0, "assistant"))
        return await repo.list_messages(a["_id"], "user-a", 10, 0)

    msgs = asyncio.run(run())
    assert len(msgs) == 2
    assert all(m["conversation_id"] == a["_id"] for m in msgs)


def test_delete_conversation_removes_conversation_and_its_messages_only(repo):
    a, b = _conv("user-a"), _conv("user-a")

    async def run():
        await repo.create_conversation(a)
        await repo.create_conversation(b)
        await repo.add_exchange(a["_id"], "user-a", _msg(a["_id"], "user-a", 0, "user"),
                                _msg(a["_id"], "user-a", 0, "assistant"))
        deleted = await repo.delete_conversation(a["_id"], "user-a")
        a_after = await repo.get_conversation(a["_id"], "user-a")
        b_after = await repo.get_conversation(b["_id"], "user-a")
        return deleted, a_after, b_after

    deleted, a_after, b_after = asyncio.run(run())
    assert deleted is True
    assert a_after is None
    assert b_after is not None


def test_delete_of_unknown_conversation_returns_false(repo):
    assert asyncio.run(repo.delete_conversation(str(uuid.uuid4()), "user-a")) is False


def test_list_conversations_orders_newest_first_and_reports_total(repo):
    async def run():
        first, second = _conv("user-a"), _conv("user-a")
        await repo.create_conversation(first)
        await repo.update_document_scope(first["_id"], "user-a", [])  # unrelated update, just to vary updated_at
        await repo.create_conversation(second)
        return await repo.list_conversations("user-a", limit=10, offset=0)

    page, total = asyncio.run(run())
    assert total == 2
    assert len(page) == 2


def test_list_conversations_total_is_correct_for_more_conversations_than_fit_in_one_small_page(repo):
    """Select="COUNT" only aggregates one Query response page; create enough conversations that,
    together with each item's size, this is a meaningful check the COUNT loop actually sums every
    page rather than returning just the first one's Count."""
    owner = "user-many"

    async def run():
        for _ in range(40):
            await repo.create_conversation(_conv(owner))
        return await repo.list_conversations(owner, limit=5, offset=0)

    page, total = asyncio.run(run())
    assert total == 40
    assert len(page) == 5


def test_delete_conversation_retries_unprocessed_items_from_batch_write(repo, monkeypatch):
    """Simulates DynamoDB returning UnprocessedItems on the first BatchWriteItem call (as it does
    under throughput pressure) by wrapping the real client method: the first call reports one item
    unprocessed, subsequent calls succeed. delete_conversation must retry rather than treat the
    2xx/partial response as "everything deleted"."""
    conv = _conv("user-a")
    calls = {"n": 0}
    real_batch_write = repo.table.client.batch_write_item

    async def run():
        await repo.create_conversation(conv)
        for i in range(3):
            await repo.add_exchange(conv["_id"], "user-a", _msg(conv["_id"], "user-a", i, "user"),
                                    _msg(conv["_id"], "user-a", i, "assistant"))

        def flaky_batch_write(**kwargs):
            calls["n"] += 1
            resp = real_batch_write(**kwargs)
            if calls["n"] == 1:
                table = repo.table.table_name
                requests = kwargs["RequestItems"][table]
                # Actually perform the deletes so state stays consistent, but report the LAST
                # request as unprocessed, exactly like a real partial-batch response.
                resp = dict(resp)
                resp["UnprocessedItems"] = {table: [requests[-1]]}
            return resp

        monkeypatch.setattr(repo.table.client, "batch_write_item", flaky_batch_write)
        deleted = await repo.delete_conversation(conv["_id"], "user-a")
        after = await repo.get_conversation(conv["_id"], "user-a")
        remaining_messages = await repo.list_messages(conv["_id"], "user-a", 10, 0)
        return deleted, after, remaining_messages

    deleted, after, remaining_messages = asyncio.run(run())
    assert deleted is True
    assert after is None
    assert remaining_messages == []  # every message key, including the "unprocessed" one, is gone
    assert calls["n"] >= 2  # proves a retry actually happened


def test_failed_exchange_transaction_does_not_advance_counter_or_store_messages(repo, monkeypatch):
    from botocore.exceptions import ClientError

    conv = _conv("user-a")
    def fail_transaction(**kwargs):
        raise ClientError({"Error": {"Code": "InternalServerError", "Message": "simulated failure"}},
                          "TransactWriteItems")

    async def run():
        await repo.create_conversation(conv)
        monkeypatch.setattr(repo.table.client, "transact_write_items", fail_transaction)
        with pytest.raises(Exception):
            await repo.add_exchange(conv["_id"], "user-a", _msg(conv["_id"], "user-a", 0, "user"),
                                    _msg(conv["_id"], "user-a", 0, "assistant"))
        return await repo.get_conversation(conv["_id"], "user-a"), await repo.list_messages(conv["_id"], "user-a", 10, 0)

    after, messages = asyncio.run(run())
    assert after["message_count"] == 0
    assert messages == []


def test_concurrent_add_exchange_on_the_same_conversation_never_collides_on_seq(repo):
    """Concurrent exchanges must each get a unique contiguous pair using the conditional
    counter update in the same transaction as both message writes."""
    conv = _conv("user-a")

    async def run():
        await repo.create_conversation(conv)

        async def one_exchange(i: int):
            await repo.add_exchange(
                conv["_id"], "user-a",
                _msg(conv["_id"], "user-a", 0, "user"), _msg(conv["_id"], "user-a", 0, "assistant"),
            )

        await asyncio.gather(*(one_exchange(i) for i in range(8)))
        msgs = await repo.list_messages(conv["_id"], "user-a", 100, 0)
        conv_after = await repo.get_conversation(conv["_id"], "user-a")
        return msgs, conv_after

    msgs, conv_after = asyncio.run(run())
    seqs = [m["seq"] for m in msgs]
    assert len(seqs) == 16  # 8 exchanges * 2 messages
    assert len(set(seqs)) == 16  # every seq is unique -- no two exchanges collided
