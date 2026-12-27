"""In-memory stand-ins: the real repository code runs against FakeCollection, so queries and
conditional updates are exercised without MongoDB."""
import copy
from typing import Any

from shared.common.errors import AppError


def _match(doc: dict, flt: dict) -> bool:
    for key, cond in flt.items():
        value = doc.get(key)
        if isinstance(cond, dict):
            for op, arg in cond.items():
                if op == "$ne" and value == arg:
                    return False
                if op == "$in" and value not in arg:
                    return False
                if op == "$nin" and value in arg:
                    return False
                if op not in ("$ne", "$in", "$nin"):
                    raise NotImplementedError(op)
        elif value != cond:
            return False
    return True


class FakeCursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, key, direction=1):
        self.docs.sort(key=lambda d: d[key], reverse=direction < 0)
        return self

    def skip(self, n):
        self.docs = self.docs[n:]
        return self

    def limit(self, n):
        self.docs = self.docs[:n] if n else self.docs
        return self

    async def to_list(self, length=None):
        return [copy.deepcopy(d) for d in self.docs[:length]]


class FakeCollection:
    def __init__(self):
        self.docs: list[dict] = []
        self.indexes: list = []

    async def create_index(self, keys, name=None, **kw):
        self.indexes.append(name)
        return name

    async def insert_one(self, doc):
        self.docs.append(copy.deepcopy(doc))

    async def find_one(self, flt):
        return next((copy.deepcopy(d) for d in self.docs if _match(d, flt)), None)

    def find(self, flt):
        return FakeCursor(d for d in self.docs if _match(d, flt))

    async def count_documents(self, flt):
        return sum(1 for d in self.docs if _match(d, flt))

    async def find_one_and_update(self, flt, update, return_document=None):
        for d in self.docs:
            if _match(d, flt):
                d.update(copy.deepcopy(update["$set"]))
                return copy.deepcopy(d)
        return None

    async def delete_one(self, flt):
        for i, d in enumerate(self.docs):
            if _match(d, flt):
                del self.docs[i]
                return


class FakeMongoClient:
    def __init__(self):
        self.ok = True
        outer = self

        class _Admin:
            async def command(self, name):
                if not outer.ok:
                    raise RuntimeError("down")

        self.admin = _Admin()


class FakeStorage:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.fail_put = False
        self.ok = True

    async def put(self, key, data, content_type):
        if self.fail_put:
            raise AppError(502, "storage_unavailable", "Object storage is unavailable")
        self.objects[key] = (data, content_type)

    async def get(self, key):
        if key not in self.objects:
            raise AppError(404, "file_not_found", "Stored file not found")
        return self.objects[key][0]

    async def delete(self, key):
        self.objects.pop(key, None)

    async def ping(self):
        return self.ok


class FakeUsers:
    TOKENS = {"tokA": {"id": "user-a", "email": "a@x.com", "role": "student"},
              "tokB": {"id": "user-b", "email": "b@x.com", "role": "student"}}

    async def me(self, authorization):
        user = self.TOKENS.get(authorization.removeprefix("Bearer "))
        if user is None:
            raise AppError(401, "invalid_token", "Access token is invalid")
        return user


class FakeIngestion:
    def __init__(self):
        self.jobs: list[dict] = []
        self.fail = False

    async def create_job(self, doc):
        if self.fail:
            raise AppError(502, "upstream_unavailable", "ingestion-service unreachable")
        self.jobs.append({"document_id": doc["_id"], "owner_id": doc["owner_id"], "filename": doc["filename"],
                          "storage_key": doc["storage_key"], "content_type": doc["content_type"]})
        return {"job_id": "job-1", "status": "queued"}


class FakeEmbedding:
    def __init__(self):
        self.deleted: list[str] = []
        self.fail = False

    async def delete_vectors(self, document_id):
        if self.fail:
            raise AppError(502, "upstream_unavailable", "embedding-service unreachable")
        self.deleted.append(document_id)
        return {"deleted": True}
