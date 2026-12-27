"""Conversations + messages in MongoDB. Every query is scoped by owner_id (user isolation)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
import inspect
from typing import Optional

from pymongo import ReturnDocument


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ChatRepository(ABC):
    @abstractmethod
    async def ensure_indexes(self) -> None: ...
    @abstractmethod
    async def get_conversation(self, conv_id: str, owner_id: str) -> Optional[dict]: ...
    @abstractmethod
    async def create_conversation(self, conv: dict) -> dict: ...
    @abstractmethod
    async def update_document_scope(self, conv_id: str, owner_id: str, document_ids: list[str]) -> Optional[dict]: ...
    @abstractmethod
    async def list_conversations(self, owner_id: str, limit: int, offset: int) -> tuple[list[dict], int]: ...
    @abstractmethod
    async def recent_messages(self, conv_id: str, owner_id: str, limit: int) -> list[dict]:
        """The last `limit` messages, oldest first."""
    @abstractmethod
    async def list_messages(self, conv_id: str, owner_id: str, limit: int, offset: int) -> list[dict]: ...
    @abstractmethod
    async def add_exchange(self, conv_id: str, owner_id: str, user_msg: dict, assistant_msg: dict) -> None:
        """Atomically update the conversation counter and persist both messages."""
    @abstractmethod
    async def delete_conversation(self, conv_id: str, owner_id: str) -> bool: ...
    @abstractmethod
    async def ping(self) -> bool: ...


class MongoChatRepository(ChatRepository):
    def __init__(self, conversations, messages, client=None):
        self.conversations, self.messages, self.client = conversations, messages, client
        self._indexed = False

        # Only invoke an explicitly defined test-double hook.
        register = getattr(type(client), "register_transaction_collections", None) if client else None
        if callable(register):
            register(client, conversations, messages)

    async def ensure_indexes(self) -> None:
        if not self._indexed:
            await self.conversations.create_index([("owner_id", 1), ("updated_at", -1)], name="owner_updated")
            await self.messages.create_index([("conversation_id", 1), ("seq", 1)], name="conv_seq")
            self._indexed = True

    async def get_conversation(self, conv_id, owner_id):
        return await self.conversations.find_one({"_id": conv_id, "owner_id": owner_id})

    async def create_conversation(self, conv):
        await self.ensure_indexes()  # retried here if Mongo was down at startup
        await self.conversations.insert_one(conv)
        return conv

    async def update_document_scope(self, conv_id, owner_id, document_ids):
        return await self.conversations.find_one_and_update(
            {"_id": conv_id, "owner_id": owner_id},
            {"$set": {"selected_document_ids": list(document_ids), "updated_at": utcnow()}},
            return_document=ReturnDocument.AFTER,
        )

    async def list_conversations(self, owner_id, limit, offset):
        flt = {"owner_id": owner_id}
        total = await self.conversations.count_documents(flt)
        items = await self.conversations.find(flt).sort("updated_at", -1).skip(offset).limit(limit).to_list(length=limit)
        return items, total

    async def recent_messages(self, conv_id, owner_id, limit):
        if limit <= 0:
            return []
        flt = {"conversation_id": conv_id, "owner_id": owner_id}
        docs = await self.messages.find(flt).sort("seq", -1).limit(limit).to_list(length=limit)
        return list(reversed(docs))

    async def list_messages(self, conv_id, owner_id, limit, offset):
        flt = {"conversation_id": conv_id, "owner_id": owner_id}
        return await self.messages.find(flt).sort("seq", 1).skip(offset).limit(limit).to_list(length=limit)

    async def add_exchange(self, conv_id, owner_id, user_msg, assistant_msg):
        """Persist the counter and both messages in one MongoDB transaction.

        MongoDB transactions require a replica set (including a single-node local replica set).
        The callback may be retried by PyMongo for transient transaction errors, so all message
        data and IDs are prepared by the caller before entering this method.
        """
        from shared.common.errors import AppError

        async def persist(session):
            conv = await self.conversations.find_one_and_update(
                {"_id": conv_id, "owner_id": owner_id},
                {"$inc": {"message_count": 2}, "$set": {"updated_at": utcnow()}},
                return_document=ReturnDocument.AFTER,
                session=session,
            )
            if conv is None:
                raise AppError(404, "conversation_not_found", "Conversation not found")
            start = int(conv["message_count"]) - 2
            await self.messages.insert_many(
                [{**user_msg, "seq": start}, {**assistant_msg, "seq": start + 1}],
                ordered=True,
                session=session,
            )

        if self.client is None:
            raise RuntimeError("MongoDB transactions require the MongoDB client")
        # PyMongo's AsyncMongoClient.start_session() is awaitable in current async APIs.
        # Accept a synchronous context-manager test double as well, without relying on it
        # in the production path.
        session_context = self.client.start_session()
        if inspect.isawaitable(session_context):
            session_context = await session_context
        async with session_context as session:
            await session.with_transaction(persist)

    async def delete_conversation(self, conv_id, owner_id):
        if await self.conversations.find_one({"_id": conv_id, "owner_id": owner_id}) is None:
            return False
        await self.messages.delete_many({"conversation_id": conv_id, "owner_id": owner_id})
        await self.conversations.delete_one({"_id": conv_id, "owner_id": owner_id})
        return True

    async def ping(self) -> bool:
        await self.client.admin.command("ping")
        return True
