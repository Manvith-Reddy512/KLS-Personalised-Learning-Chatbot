"""DynamoDB implementation of UserRepository. Table: kls-users (see DESIGN.md).

Item shapes:
  User:         pk="USER#<id>"          sk="PROFILE"  (all user attributes)
  Email lookup: pk="EMAIL#<email>"      sk="LOOKUP"    {"user_id": <id>}  -- enforces email
                uniqueness (a GSI cannot do this; pk/sk alone are the only unique constraint
                DynamoDB offers), and keeps login's email->id lookup a single GetItem.

Both items are written in one TransactWriteItems call so "insert user" and "reserve the email"
either both happen or neither does.
"""
from __future__ import annotations

from typing import Any, Optional

from botocore.exceptions import ClientError

from app.repository import (
    DuplicateEmailError,
    DuplicateCognitoSubError,
    UserRepository,
    utcnow,
)
from shared.common.dynamo import (
    DynamoTable, dt_to_str, from_item, is_transaction_cancelled, map_dynamo_error, serialize_value, str_to_dt, to_item,
)

_DATETIME_FIELDS = ("created_at", "updated_at", "last_login_at")


def _encode_user(doc: dict) -> dict:
    out = dict(doc)
    out["pk"], out["sk"] = f"USER#{doc['_id']}", "PROFILE"
    for f in _DATETIME_FIELDS:
        if f in out:
            out[f] = dt_to_str(out[f])
    return out


def _decode_user(item: Optional[dict]) -> Optional[dict]:
    if item is None:
        return None
    doc = {k: v for k, v in item.items() if k not in ("pk", "sk")}
    for f in _DATETIME_FIELDS:
        if f in doc:
            doc[f] = str_to_dt(doc[f])
    return doc


class DynamoUserRepository(UserRepository):
    def __init__(self, table: DynamoTable):
        self.table = table

    async def ensure_indexes(self) -> None:
        await self.table.ensure_table(
            key_schema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            attribute_definitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
        )

    async def create(self, doc: dict) -> dict:
        await self.ensure_indexes()
        user_item = to_item(_encode_user(doc))
        email_item = to_item({"pk": f"EMAIL#{doc['email']}", "sk": "LOOKUP", "user_id": doc["_id"]})
        items = [
            {"Put": {"TableName": self.table.table_name, "Item": user_item,
                     "ConditionExpression": "attribute_not_exists(pk)"}},
            {"Put": {"TableName": self.table.table_name, "Item": email_item,
                     "ConditionExpression": "attribute_not_exists(pk)"}},
        ]
        if doc.get("cognito_sub"):
            # Just-in-time Cognito provisioning: reserve the sub the same way email is reserved,
            # so two concurrent first-requests for the same Cognito user can't create two records.
            sub_item = to_item({"pk": f"SUB#{doc['cognito_sub']}", "sk": "LOOKUP", "user_id": doc["_id"]})
            items.append({"Put": {"TableName": self.table.table_name, "Item": sub_item,
                                  "ConditionExpression": "attribute_not_exists(pk)"}})
        try:
            await self.table._run(
                self.table.client.transact_write_items,
                TransactItems=items,
            )
        except ClientError as exc:
            if is_transaction_cancelled(exc, "ConditionalCheckFailed", 1):
                raise DuplicateEmailError(doc["email"]) from exc

            if doc.get("cognito_sub") and is_transaction_cancelled(
                exc, "ConditionalCheckFailed", 2
            ):
                raise DuplicateCognitoSubError(doc["cognito_sub"]) from exc

            raise map_dynamo_error(exc)
        return doc

    async def get_by_email(self, email: str) -> Optional[dict]:
        return await self._get_by_lookup(f"EMAIL#{email}")

    async def get_by_cognito_sub(self, sub: str) -> Optional[dict]:
        return await self._get_by_lookup(f"SUB#{sub}")

    async def _get_by_lookup(self, pk: str) -> Optional[dict]:
        lookup = from_item((await self.table._run(
            self.table.client.get_item, TableName=self.table.table_name,
            Key=to_item({"pk": pk, "sk": "LOOKUP"}), ConsistentRead=True,
        )).get("Item"))
        if lookup is None:
            return None
        return await self.get_by_id(lookup["user_id"])

    async def get_by_id(self, user_id: str) -> Optional[dict]:
        resp = await self.table._run(
            self.table.client.get_item, TableName=self.table.table_name,
            Key=to_item({"pk": f"USER#{user_id}", "sk": "PROFILE"}), ConsistentRead=True,
        )
        return _decode_user(from_item(resp.get("Item")))

    async def update(self, user_id: str, fields: dict[str, Any]) -> Optional[dict]:
        now = utcnow()
        all_fields = {**fields, "updated_at": now}
        names, values, sets = {}, {}, []
        for i, (key, value) in enumerate(all_fields.items()):
            if key in _DATETIME_FIELDS:
                value = dt_to_str(value)
            path_parts = key.split(".")
            placeholders = []
            for part in path_parts:
                names[f"#f{i}_{part}"] = part
                placeholders.append(f"#f{i}_{part}")
            names_path = ".".join(placeholders)
            values[f":v{i}"] = value
            sets.append(f"{names_path} = :v{i}")
        try:
            resp = await self.table._run(
                self.table.client.update_item, TableName=self.table.table_name,
                Key=to_item({"pk": f"USER#{user_id}", "sk": "PROFILE"}),
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={k: serialize_value(v) for k, v in values.items()},
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise map_dynamo_error(exc)
        return _decode_user(from_item(resp.get("Attributes")))

    async def ping(self) -> bool:
        return await self.table.ping()
