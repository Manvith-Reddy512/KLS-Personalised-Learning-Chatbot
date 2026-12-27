"""DynamoDB implementation of DocumentRepository. Table: kls-documents (see DESIGN.md).

Base key is the document id, NOT the owner: the internal ingestion status callback
(PATCH /internal/v1/documents/{id}/status) only knows the document id and must read with strong
consistency -- a stale 404 there would make ingestion believe the document was deleted and cancel
a job that is still legitimately running. Ownership is therefore enforced in code on every
user-facing call, exactly as the Mongo repository enforces it via the owner_id filter.

  Document:    pk="DOC#<doc_id>"            sk="META"   gsi1pk=owner_id  gsi1sk="<created_at>#<doc_id>"
  Hash lookup: pk="HASH#<owner>#<sha256>"   sk="LOOKUP"  {"doc_id": ...}

GSI "by_owner" (gsi1pk, gsi1sk) backs list() and is eventually consistent: a document can be
briefly absent from GET /documents right after upload (the upload response itself always returns
it). There is no dynamodb:Scan anywhere in this repository.
"""
from __future__ import annotations

from typing import Any, Optional

from botocore.exceptions import ClientError

from app.repository import DocumentRepository, utcnow
from shared.common.errors import AppError
from shared.common.dynamo import (
    DynamoTable, dt_to_str, from_item, is_transaction_cancelled, map_dynamo_error, serialize_value, str_to_dt, to_item,
)

_DT_FIELDS = ("created_at", "updated_at", "ready_at")


def _encode_doc(doc: dict) -> dict:
    out = dict(doc)
    out["pk"], out["sk"] = f"DOC#{doc['_id']}", "META"
    for f in _DT_FIELDS:
        if f in out and out[f] is not None:
            out[f] = dt_to_str(out[f])
    out["gsi1pk"] = doc["owner_id"]
    out["gsi1sk"] = f"{dt_to_str(doc['created_at'])}#{doc['_id']}"
    return out


def _decode_doc(item: Optional[dict]) -> Optional[dict]:
    if item is None:
        return None
    doc = {k: v for k, v in item.items() if k not in ("pk", "sk", "gsi1pk", "gsi1sk")}
    for f in _DT_FIELDS:
        if f in doc and doc[f] is not None:
            doc[f] = str_to_dt(doc[f])
    return doc


class DynamoDocumentRepository(DocumentRepository):
    def __init__(self, table: DynamoTable):
        self.table = table

    async def ensure_indexes(self) -> None:
        await self.table.ensure_table(
            key_schema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            attribute_definitions=[
                {"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"},
                {"AttributeName": "gsi1pk", "AttributeType": "S"}, {"AttributeName": "gsi1sk", "AttributeType": "S"},
            ],
            global_secondary_indexes=[{
                "IndexName": "by_owner",
                "KeySchema": [{"AttributeName": "gsi1pk", "KeyType": "HASH"}, {"AttributeName": "gsi1sk", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"},
            }],
        )

    async def create(self, doc: dict) -> dict:
        await self.ensure_indexes()
        doc_item = to_item(_encode_doc(doc))
        hash_item = to_item({"pk": f"HASH#{doc['owner_id']}#{doc['sha256']}", "sk": "LOOKUP", "doc_id": doc["_id"]})
        try:
            await self.table._run(
                self.table.client.transact_write_items,
                TransactItems=[
                    {"Put": {"TableName": self.table.table_name, "Item": doc_item,
                             "ConditionExpression": "attribute_not_exists(pk)"}},
                    {"Put": {"TableName": self.table.table_name, "Item": hash_item,
                             "ConditionExpression": "attribute_not_exists(pk)"}}
                ],
            )
        except ClientError as exc:
            if is_transaction_cancelled(exc, "ConditionalCheckFailed", 1):
                raise AppError(409, "duplicate_document", "A document with identical content already exists") from exc
            raise map_dynamo_error(exc)
        return doc

    async def get(self, doc_id: str, owner_id: Optional[str] = None, include_deleting: bool = False) -> Optional[dict]:
        resp = await self.table._run(
            self.table.client.get_item, TableName=self.table.table_name,
            Key=to_item({"pk": f"DOC#{doc_id}", "sk": "META"}), ConsistentRead=True,
        )
        doc = _decode_doc(from_item(resp.get("Item")))
        if doc is None:
            return None
        if owner_id is not None and doc.get("owner_id") != owner_id:
            return None
        if not include_deleting and doc.get("status") == "deleting":
            return None
        return doc

    async def find_by_hash(self, owner_id: str, sha256: str) -> Optional[dict]:
        resp = await self.table._run(
            self.table.client.get_item, TableName=self.table.table_name,
            Key=to_item({"pk": f"HASH#{owner_id}#{sha256}", "sk": "LOOKUP"}), ConsistentRead=True,
        )
        lookup = from_item(resp.get("Item"))
        if lookup is None:
            return None
        doc = await self.get(lookup["doc_id"], owner_id=owner_id, include_deleting=False)
        return doc

    async def list(self, owner_id: str, status: Optional[str], limit: int, offset: int) -> tuple[list[dict], int]:
        filter_expr, values = None, {":pk": serialize_value(owner_id)}
        if status:
            filter_expr, values[":status"] = "#status = :status", serialize_value(status)
        else:
            filter_expr, values[":status"] = "#status <> :status", serialize_value("deleting")
        names = {"#status": "status"}

        # A Select="COUNT" Query only aggregates ONE response page (~1MB / up to 1MB of evaluated
        # items before any FilterExpression is applied) and returns a LastEvaluatedKey like any
        # other Query if more data remains -- it is not a server-side full-count. A FilterExpression
        # makes this worse, not better: DynamoDB still pages on the pre-filter item count, so an
        # owner with many documents (especially many in another status) can have its true total
        # split across several pages. Loop until LastEvaluatedKey is absent and sum every page.
        total = 0
        last_count_key = None
        while True:
            count_kwargs = {"TableName": self.table.table_name, "IndexName": "by_owner",
                            "KeyConditionExpression": "gsi1pk = :pk", "FilterExpression": filter_expr,
                            "ExpressionAttributeNames": names, "ExpressionAttributeValues": values, "Select": "COUNT"}
            if last_count_key:
                count_kwargs["ExclusiveStartKey"] = last_count_key
            count_resp = await self.table._run(self.table.client.query, **count_kwargs)
            total += count_resp.get("Count", 0)
            last_count_key = count_resp.get("LastEvaluatedKey")
            if not last_count_key:
                break

        items: list[dict] = []
        last_key = None
        want = offset + limit
        while len(items) < want:
            kwargs = {"TableName": self.table.table_name, "IndexName": "by_owner",
                     "KeyConditionExpression": "gsi1pk = :pk", "FilterExpression": filter_expr,
                     "ExpressionAttributeNames": names, "ExpressionAttributeValues": values,
                     "ScanIndexForward": False}
            if last_key:
                kwargs["ExclusiveStartKey"] = last_key
            resp = await self.table._run(self.table.client.query, **kwargs)
            items.extend(resp.get("Items", []))
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
        page = [_decode_doc(from_item(i)) for i in items[offset:offset + limit]]
        return page, total

    async def update_fields(self, doc_id: str, owner_id: str, fields: dict[str, Any]) -> Optional[dict]:
        all_fields = {**fields, "updated_at": utcnow()}
        names, values, sets = {}, {}, []
        for i, (key, value) in enumerate(all_fields.items()):
            if key in _DT_FIELDS:
                value = dt_to_str(value)
            names[f"#f{i}"] = key
            values[f":v{i}"] = serialize_value(value)
            sets.append(f"#f{i} = :v{i}")
        try:
            resp = await self.table._run(
                self.table.client.update_item, TableName=self.table.table_name,
                Key=to_item({"pk": f"DOC#{doc_id}", "sk": "META"}),
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression="attribute_exists(pk) AND owner_id = :owner AND #status <> :deleting",
                ExpressionAttributeNames={**names, "#status": "status"},
                ExpressionAttributeValues={**values, ":owner": serialize_value(owner_id), ":deleting": serialize_value("deleting")},
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise map_dynamo_error(exc)
        return _decode_doc(from_item(resp.get("Attributes")))

    async def update_status(
        self, doc_id: str, status: str, detail: Optional[str] = None, fields: Optional[dict] = None,
        only_if_in: Optional[list[str]] = None, not_in: Optional[list[str]] = None,
    ) -> Optional[dict]:
        now = utcnow()
        changes = {"status": status, "status_detail": detail, "updated_at": now, **(fields or {})}
        if status == "ready":
            changes["ready_at"] = now
        names, values, sets = {"#status": "status"}, {}, []
        for i, (key, value) in enumerate(changes.items()):
            if key in _DT_FIELDS:
                value = dt_to_str(value)
            alias = "#status" if key == "status" else f"#f{i}"
            if key != "status":
                names[alias] = key
            values[f":v{i}"] = serialize_value(value)
            sets.append(f"{alias} = :v{i}")
        cond = ["attribute_exists(pk)"]
        if only_if_in:
            names["#status"] = "status"
            placeholders = []
            for j, s in enumerate(only_if_in):
                values[f":oi{j}"] = serialize_value(s)
                placeholders.append(f":oi{j}")
            cond.append(f"#status IN ({', '.join(placeholders)})")
        if not_in:
            placeholders = []
            for j, s in enumerate(not_in):
                values[f":ni{j}"] = serialize_value(s)
                placeholders.append(f":ni{j}")
            cond.append(f"NOT (#status IN ({', '.join(placeholders)}))")
        try:
            resp = await self.table._run(
                self.table.client.update_item, TableName=self.table.table_name,
                Key=to_item({"pk": f"DOC#{doc_id}", "sk": "META"}),
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression=" AND ".join(cond),
                ExpressionAttributeNames=names, ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise map_dynamo_error(exc)
        return _decode_doc(from_item(resp.get("Attributes")))

    async def delete(self, doc_id: str) -> None:
        # Unlike Mongo -- where sha256 is just a field on the single document record, so deleting
        # the record removes the hash association for free -- Dynamo stores the hash lookup as a
        # SEPARATE item (pk="HASH#<owner>#<sha256>"). Deleting only the document item here would
        # leave that lookup item behind permanently: not a functional bug today (find_by_hash's
        # owner_id-scoped get() already filters out the now-missing document), but an unbounded,
        # silent storage leak, and a real correctness risk for any future code path that reads the
        # hash-lookup item directly instead of going through find_by_hash(). Read the document
        # first (strongly consistent) so we know its owner_id/sha256, then delete both items
        # together with TransactWriteItems so a crash between the two deletes cannot happen.
        doc = await self.get(doc_id, include_deleting=True)
        if doc is None:
            return
        keys = [{"Delete": {"TableName": self.table.table_name, "Key": to_item({"pk": f"DOC#{doc_id}", "sk": "META"})}}]
        if doc.get("sha256") and doc.get("owner_id"):
            # Conditioned on the lookup still pointing at THIS doc_id: if a concurrent upload
            # already repointed the owner+sha256 lookup at a newer document, that lookup belongs
            # to the new document now and must not be deleted as a side effect of deleting this
            # (older) one. A condition failure on this item alone is not a reason to fail the
            # whole delete -- it only means there's nothing of ours left to clean up here -- but
            # TransactWriteItems cannot express "this item is best-effort"; running it as a
            # separate, non-transactional delete after the document delete keeps the primary
            # delete unconditional while still being safe about the lookup.
            keys.append({"Delete": {"TableName": self.table.table_name,
                                     "Key": to_item({"pk": f"HASH#{doc['owner_id']}#{doc['sha256']}", "sk": "LOOKUP"}),
                                     "ConditionExpression": "attribute_not_exists(pk) OR doc_id = :id",
                                     "ExpressionAttributeValues": {":id": serialize_value(doc_id)}}})
        try:
            await self.table._run(self.table.client.transact_write_items, TransactItems=keys)
        except ClientError as exc:
            if is_transaction_cancelled(exc, "ConditionalCheckFailed", 1):
                # The hash lookup was already repointed at a different (newer) document; just
                # delete the document item on its own and leave that lookup alone.
                await self.table._run(
                    self.table.client.delete_item, TableName=self.table.table_name,
                    Key=to_item({"pk": f"DOC#{doc_id}", "sk": "META"}),
                )
                return
            raise map_dynamo_error(exc)

    async def ping(self) -> bool:
        return await self.table.ping()
