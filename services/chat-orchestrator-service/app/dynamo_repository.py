"""DynamoDB implementation of ChatRepository. Table: kls-conversations (see DESIGN.md).

Every item's partition key is the owning user: pk="USER#<owner_id>". This makes cross-user
isolation structural rather than a filter that has to be remembered on every query -- another
user's conversation id simply cannot be found under a different pk.

  Conversation: pk="USER#<owner>"  sk="CONV#<conv_id>"                  gsi1pk="USER#<owner>" gsi1sk="<updated_at>#<conv_id>"
  Message:      pk="USER#<owner>"  sk="CONV#<conv_id>#MSG#<seq:010d>"

The sparse GSI/LSI "by_updated" is only populated on conversation items (messages have no
gsi1pk), so `list_conversations` never has to filter messages out.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from botocore.exceptions import ClientError

from app.repository import ChatRepository, utcnow
from shared.common.dynamo import (DynamoTable, dt_to_str, from_item, is_transaction_cancelled,
                                  map_dynamo_error, serialize_value, str_to_dt, to_item)

_CONV_DT_FIELDS = ("created_at", "updated_at")
_MSG_DT_FIELDS = ("created_at",)


def _seq_sk(conv_id: str, seq: int) -> str:
    return f"CONV#{conv_id}#MSG#{seq:010d}"


def _encode_conv(doc: dict, owner_id: str) -> dict:
    out = {k: v for k, v in doc.items() if k != "owner_id"}
    out["pk"], out["sk"], out["owner_id"] = f"USER#{owner_id}", f"CONV#{doc['_id']}", owner_id
    for f in _CONV_DT_FIELDS:
        if f in out:
            out[f] = dt_to_str(out[f])
    out["gsi1pk"] = out["pk"]
    out["gsi1sk"] = f"{out.get('updated_at', '')}#{doc['_id']}"
    return out


def _decode_conv(item: Optional[dict]) -> Optional[dict]:
    if item is None:
        return None
    doc = {k: v for k, v in item.items() if k not in ("pk", "sk", "gsi1pk", "gsi1sk")}
    for f in _CONV_DT_FIELDS:
        if f in doc:
            doc[f] = str_to_dt(doc[f])
    return doc


def _encode_msg(doc: dict, owner_id: str) -> dict:
    out = {k: v for k, v in doc.items() if k != "owner_id"}
    out["pk"], out["sk"], out["owner_id"] = f"USER#{owner_id}", _seq_sk(doc["conversation_id"], doc["seq"]), owner_id
    for f in _MSG_DT_FIELDS:
        if f in out:
            out[f] = dt_to_str(out[f])
    return out


def _decode_msg(item: Optional[dict]) -> Optional[dict]:
    if item is None:
        return None
    doc = {k: v for k, v in item.items() if k not in ("pk", "sk", "gsi1pk", "gsi1sk")}
    for f in _MSG_DT_FIELDS:
        if f in doc:
            doc[f] = str_to_dt(doc[f])
    return doc


class DynamoChatRepository(ChatRepository):
    def __init__(self, table: DynamoTable):
        self.table = table

    async def ensure_indexes(self) -> None:
        await self.table.ensure_table(
            key_schema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            # NOTE: gsi1pk is NOT listed here even though it's written on every conversation item
            # (see _encode_conv). DynamoDB's CreateTable rejects any AttributeDefinitions entry
            # that isn't referenced by the table's own KeySchema or by a GSI/LSI KeySchema, and
            # this table only has an LSI ("by_updated"), whose key is (pk, gsi1sk) -- pk is
            # already the table's hash key, so only gsi1sk needs a definition here. gsi1pk is
            # kept as a plain (non-indexed) attribute on the item itself; it is not needed for
            # by_updated (LSIs always share the base table's partition key) and is harmless to
            # keep around, but MUST NOT appear in AttributeDefinitions or DynamoDB Local (and
            # real DynamoDB) refuses to create the table with
            # "ValidationException: Some AttributeDefinitions are not used".
            attribute_definitions=[
                {"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"},
                {"AttributeName": "gsi1sk", "AttributeType": "S"},
            ],
            local_secondary_indexes=[{
                "IndexName": "by_updated", "KeySchema": [
                    {"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "gsi1sk", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"},
            }],
        )

    async def get_conversation(self, conv_id: str, owner_id: str) -> Optional[dict]:
        resp = await self.table._run(
            self.table.client.get_item, TableName=self.table.table_name,
            Key=to_item({"pk": f"USER#{owner_id}", "sk": f"CONV#{conv_id}"}), ConsistentRead=True,
        )
        return _decode_conv(from_item(resp.get("Item")))

    async def create_conversation(self, conv: dict) -> dict:
        await self.ensure_indexes()
        try:
            await self.table._run(
                self.table.client.put_item, TableName=self.table.table_name,
                Item=to_item(_encode_conv(conv, conv["owner_id"])), ConditionExpression="attribute_not_exists(pk)",
            )
        except ClientError as exc:
            raise map_dynamo_error(exc)
        return conv

    async def update_document_scope(self, conv_id: str, owner_id: str, document_ids: list[str]) -> Optional[dict]:
        now = utcnow()
        try:
            resp = await self.table._run(
                self.table.client.update_item, TableName=self.table.table_name,
                Key=to_item({"pk": f"USER#{owner_id}", "sk": f"CONV#{conv_id}"}),
                UpdateExpression="SET selected_document_ids = :ids, updated_at = :now, gsi1sk = :g",
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeValues={
                    ":ids": serialize_value(list(document_ids)),
                    ":now": serialize_value(dt_to_str(now)),
                    ":g": serialize_value(f"{dt_to_str(now)}#{conv_id}"),
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise map_dynamo_error(exc)
        return _decode_conv(from_item(resp.get("Attributes")))

    async def list_conversations(self, owner_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
        pk = serialize_value(f"USER#{owner_id}")
        # A Select="COUNT" Query is itself subject to the same ~1MB-per-response page limit as a
        # normal Query -- it returns the Count for ONE page plus a LastEvaluatedKey if more data
        # remains, it does not pre-aggregate the whole result set server-side. A single
        # unpaginated call therefore silently undercounts any user with enough conversations to
        # span more than one page. Loop until LastEvaluatedKey is absent and sum every page.
        total = 0
        last_key = None
        while True:
            kwargs = {"TableName": self.table.table_name, "IndexName": "by_updated",
                     "KeyConditionExpression": "pk = :pk", "ExpressionAttributeValues": {":pk": pk}, "Select": "COUNT"}
            if last_key:
                kwargs["ExclusiveStartKey"] = last_key
            count_resp = await self.table._run(self.table.client.query, **kwargs)
            total += count_resp.get("Count", 0)
            last_key = count_resp.get("LastEvaluatedKey")
            if not last_key:
                break
        items: list[dict] = []
        last_key = None
        fetched = 0
        want = offset + limit
        while fetched < want:
            kwargs = {"TableName": self.table.table_name, "IndexName": "by_updated",
                     "KeyConditionExpression": "pk = :pk", "ExpressionAttributeValues": {":pk": pk},
                     "ScanIndexForward": False, "Limit": want - fetched}
            if last_key:
                kwargs["ExclusiveStartKey"] = last_key
            resp = await self.table._run(self.table.client.query, **kwargs)
            page = resp.get("Items", [])
            items.extend(page)
            fetched += len(page)
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
        page = [_decode_conv(from_item(i)) for i in items[offset:offset + limit]]
        return page, total

    async def recent_messages(self, conv_id: str, owner_id: str, limit: int) -> list[dict]:
        if limit <= 0:
            return []
        resp = await self.table._run(
            self.table.client.query, TableName=self.table.table_name,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={
                ":pk": serialize_value(f"USER#{owner_id}"),
                ":prefix": serialize_value(f"CONV#{conv_id}#MSG#"),
            },
            ScanIndexForward=False, Limit=limit,
        )
        return list(reversed([_decode_msg(from_item(i)) for i in resp.get("Items", [])]))

    async def list_messages(self, conv_id: str, owner_id: str, limit: int, offset: int) -> list[dict]:
        items: list[dict] = []
        last_key = None
        fetched = 0
        want = offset + limit
        while fetched < want:
            kwargs = {"TableName": self.table.table_name,
                     "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
                     "ExpressionAttributeValues": {
                         ":pk": serialize_value(f"USER#{owner_id}"),
                         ":prefix": serialize_value(f"CONV#{conv_id}#MSG#")},
                     "ScanIndexForward": True, "Limit": want - fetched}
            if last_key:
                kwargs["ExclusiveStartKey"] = last_key
            resp = await self.table._run(self.table.client.query, **kwargs)
            page = resp.get("Items", [])
            items.extend(page)
            fetched += len(page)
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
        return [_decode_msg(from_item(i)) for i in items[offset:offset + limit]]

    async def add_exchange(self, conv_id: str, owner_id: str, user_msg: dict, assistant_msg: dict) -> None:
        """Atomically advance the conversation counter and write both messages.

        The strongly-consistent read chooses a candidate sequence pair. The transaction's
        conditional counter update is a compare-and-swap: concurrent writers that read the same
        count cannot both commit. A losing writer rereads and retries. No counter increment can
        survive a failed message write because all three actions are in one transaction.
        """
        from shared.common.errors import AppError

        key = to_item({"pk": f"USER#{owner_id}", "sk": f"CONV#{conv_id}"})
        for _ in range(10):
            current = await self.table._run(
                self.table.client.get_item, TableName=self.table.table_name,
                Key=key, ConsistentRead=True,
            )
            conversation = _decode_conv(from_item(current.get("Item")))
            if conversation is None:
                raise AppError(404, "conversation_not_found", "Conversation not found")
            start = int(conversation.get("message_count", 0))
            next_count = start + 2
            now = utcnow()
            now_text = dt_to_str(now)
            user_item = to_item(_encode_msg({**user_msg, "seq": start}, owner_id))
            assistant_item = to_item(_encode_msg({**assistant_msg, "seq": start + 1}, owner_id))
            try:
                await self.table._run(
                    self.table.client.transact_write_items,
                    TransactItems=[
                        {"Update": {
                            "TableName": self.table.table_name,
                            "Key": key,
                            "UpdateExpression": "SET message_count = :next, updated_at = :now, gsi1sk = :g",
                            "ConditionExpression": "attribute_exists(pk) AND (attribute_not_exists(message_count) OR message_count = :expected)",
                            "ExpressionAttributeValues": {
                                ":next": serialize_value(next_count),
                                ":expected": serialize_value(start),
                                ":now": serialize_value(now_text),
                                ":g": serialize_value(f"{now_text}#{conv_id}"),
                            },
                        }},
                        {"Put": {
                            "TableName": self.table.table_name, "Item": user_item,
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }},
                        {"Put": {
                            "TableName": self.table.table_name, "Item": assistant_item,
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }},
                    ],
                )
                return
            except ClientError as exc:
                # A stale read can make the conversation counter condition and both message-key
                # conditions fail in the same transaction. Some DynamoDB-compatible engines
                # omit cancellation-reason entries for actions that were not evaluated, so do
                # not rely on reason[0] alone: re-read the counter strongly and retry only when
                # another writer actually advanced it. A stable counter means this was a real
                # write failure (for example a duplicate key or validation error).
                if is_transaction_cancelled(exc, "ConditionalCheckFailed", 0):
                    continue
                if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                    latest = await self.table._run(
                        self.table.client.get_item, TableName=self.table.table_name,
                        Key=key, ConsistentRead=True,
                    )
                    latest_conversation = _decode_conv(from_item(latest.get("Item")))
                    if latest_conversation is not None and int(latest_conversation.get("message_count", 0)) != start:
                        continue
                raise map_dynamo_error(exc)
        raise AppError(409, "conversation_write_conflict",
                       "The conversation changed repeatedly; please retry the message")

    async def delete_conversation(self, conv_id: str, owner_id: str) -> bool:
        if await self.get_conversation(conv_id, owner_id) is None:
            return False
        # Prefix is "CONV#<id>#MSG#" (not just "CONV#<id>"): two different uuid4 conversation ids
        # could otherwise collide as string prefixes of one another, which would delete another
        # conversation's messages too. The conversation item itself is deleted explicitly below.
        keys: list[dict] = [to_item({"pk": f"USER#{owner_id}", "sk": f"CONV#{conv_id}"})]
        last_key = None
        while True:
            kwargs = {"TableName": self.table.table_name,
                     "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
                     "ExpressionAttributeValues": {
                         ":pk": serialize_value(f"USER#{owner_id}"),
                         ":prefix": serialize_value(f"CONV#{conv_id}#MSG#")},
                     "ProjectionExpression": "pk, sk"}
            if last_key:
                kwargs["ExclusiveStartKey"] = last_key
            resp = await self.table._run(self.table.client.query, **kwargs)
            keys.extend(resp.get("Items", []))
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
        for i in range(0, len(keys), 25):
            batch = keys[i:i + 25]
            request_items = {self.table.table_name: [{"DeleteRequest": {"Key": k}} for k in batch]}
            # BatchWriteItem can partially fail under throughput pressure: it returns 2xx with the
            # keys it could NOT process in UnprocessedItems instead of raising, so a caller that
            # doesn't check that field will believe every item in the batch was deleted when some
            # were silently left behind. Retry just the unprocessed subset with a capped,
            # exponential backoff (AWS's own documented pattern for BatchWriteItem/BatchGetItem).
            backoff = 0.05
            for _ in range(6):
                resp = await self.table._run(self.table.client.batch_write_item, RequestItems=request_items)
                request_items = resp.get("UnprocessedItems") or {}
                if not request_items:
                    break
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 2.0)
            else:
                if request_items:
                    raise map_dynamo_error(ClientError(
                        {"Error": {"Code": "UnprocessedItemsExceeded",
                                   "Message": "BatchWriteItem left items unprocessed after repeated retries"}},
                        "BatchWriteItem",
                    ))
        return True

    async def ping(self) -> bool:
        return await self.table.ping()
