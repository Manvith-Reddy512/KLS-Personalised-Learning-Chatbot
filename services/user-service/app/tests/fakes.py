"""In-memory stand-ins so tests need no MongoDB."""
import copy
from typing import Any, Optional

from pymongo.errors import DuplicateKeyError

from app.repository import (
    DuplicateEmailError,
    DuplicateCognitoSubError,
    UserRepository,
    utcnow,
)


class InMemoryUserRepository(UserRepository):
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.ping_ok = True

    async def ensure_indexes(self) -> None: ...

    async def create(self, doc: dict) -> dict:
        if any(d["email"] == doc["email"] for d in self.docs.values()):
            raise DuplicateEmailError(doc["email"])

        sub = doc.get("cognito_sub")
        if sub and any(
            d.get("cognito_sub") == sub for d in self.docs.values()
        ):
            raise DuplicateCognitoSubError(sub)

        self.docs[doc["_id"]] = copy.deepcopy(doc)
        return copy.deepcopy(doc)

    async def get_by_email(self, email: str) -> Optional[dict]:
        return next((copy.deepcopy(d) for d in self.docs.values() if d["email"] == email), None)

    async def get_by_cognito_sub(self, sub: str) -> Optional[dict]:
        return next(
            (
                copy.deepcopy(d)
                for d in self.docs.values()
                if d.get("cognito_sub") == sub
            ),
            None,
        )

    async def get_by_id(self, user_id: str) -> Optional[dict]:
        d = self.docs.get(user_id)
        return copy.deepcopy(d) if d else None

    async def update(self, user_id: str, fields: dict[str, Any]) -> Optional[dict]:
        d = self.docs.get(user_id)
        if d is None:
            return None
        for key, value in {**fields, "updated_at": utcnow()}.items():
            _set_dotted(d, key, value)
        return copy.deepcopy(d)

    async def ping(self) -> bool:
        return self.ping_ok


def _set_dotted(doc: dict, key: str, value: Any) -> None:
    *parents, last = key.split(".")
    for p in parents:
        doc = doc.setdefault(p, {})
    doc[last] = copy.deepcopy(value)


class FakeCollection:
    """Minimal async stand-in for a pymongo collection (just what MongoUserRepository uses)."""

    def __init__(self):
        self.docs: list[dict] = []
        self.indexes: list[tuple] = []

    async def create_index(self, key, unique=False, sparse=False, name=None):
        self.indexes.append((key, unique, sparse, name))
        return name

    async def insert_one(self, doc):
        if any(d["email"] == doc["email"] for d in self.docs):
            raise DuplicateKeyError(
                "E11000 duplicate key",
                details={"keyPattern": {"email": 1}},
            )

        sub = doc.get("cognito_sub")
        if sub and any(d.get("cognito_sub") == sub for d in self.docs):
            raise DuplicateKeyError(
                "E11000 duplicate key",
                details={"keyPattern": {"cognito_sub": 1}},
            )

        self.docs.append(copy.deepcopy(doc))

    async def find_one(self, flt):
        return next((copy.deepcopy(d) for d in self.docs if all(d.get(k) == v for k, v in flt.items())), None)

    async def find_one_and_update(self, flt, update, return_document=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in flt.items()):
                for key, value in update["$set"].items():
                    _set_dotted(d, key, value)
                return copy.deepcopy(d)
        return None
