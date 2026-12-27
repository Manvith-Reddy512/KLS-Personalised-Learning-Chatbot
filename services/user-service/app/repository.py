"""Persistence layer. Routers depend on UserRepository only, so tests use an in-memory fake
and a different database could be swapped in later."""
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Optional

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError


class DuplicateEmailError(Exception):
    """An email address is already reserved."""
    pass


class DuplicateCognitoSubError(Exception):
    """A Cognito subject is already associated with another record."""
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UserRepository(ABC):
    @abstractmethod
    async def ensure_indexes(self) -> None: ...

    @abstractmethod
    async def create(self, doc: dict) -> dict:
        """Insert; raises DuplicateEmailError if the email exists."""

    @abstractmethod
    async def get_by_email(self, email: str) -> Optional[dict]: ...

    @abstractmethod
    async def get_by_cognito_sub(self, sub: str) -> Optional[dict]:
        """Looks up a user by their Amazon Cognito `sub` claim (used for AUTH_PROVIDER=cognito;
        never used to link accounts by email -- see app/dependencies.py)."""

    @abstractmethod
    async def get_by_id(self, user_id: str) -> Optional[dict]: ...

    @abstractmethod
    async def update(self, user_id: str, fields: dict[str, Any]) -> Optional[dict]:
        """$set `fields` (dotted keys allowed, e.g. "preferences.difficulty_level"); returns the new doc."""

    @abstractmethod
    async def ping(self) -> bool: ...



class MongoUserRepository(UserRepository):
    def __init__(self, collection, client=None):
        self.col = collection
        self.client = client
        self._indexed = False

    async def ensure_indexes(self) -> None:
        if not self._indexed:
            await self.col.create_index(
                "email", unique=True, name="uniq_email"
            )
            await self.col.create_index(
                "cognito_sub",
                unique=True,
                sparse=True,
                name="uniq_cognito_sub",
            )
            self._indexed = True

    async def create(self, doc: dict) -> dict:
        await self.ensure_indexes()
        try:
            await self.col.insert_one(doc)
        except DuplicateKeyError as exc:
            details = exc.details or {}
            key_pattern = details.get("keyPattern") or {}
            error_text = details.get("errmsg", str(exc))

            if "cognito_sub" in key_pattern or "uniq_cognito_sub" in error_text:
                raise DuplicateCognitoSubError(doc.get("cognito_sub")) from exc

            if "email" in key_pattern or "uniq_email" in error_text:
                raise DuplicateEmailError(doc["email"]) from exc

            raise

        return doc

    async def get_by_email(self, email: str) -> Optional[dict]:
        return await self.col.find_one({"email": email})

    async def get_by_cognito_sub(self, sub: str) -> Optional[dict]:
        return await self.col.find_one({"cognito_sub": sub})

    async def get_by_id(self, user_id: str) -> Optional[dict]:
        return await self.col.find_one({"_id": user_id})

    async def update(self, user_id: str, fields: dict[str, Any]) -> Optional[dict]:
        return await self.col.find_one_and_update(
            {"_id": user_id},
            {"$set": {**fields, "updated_at": utcnow()}},
            return_document=ReturnDocument.AFTER,
        )

    async def ping(self) -> bool:
        await self.client.admin.command("ping")
        return True
