import copy

from shared.common.errors import AppError


def _match(doc, flt):
    for key, cond in flt.items():
        value = doc.get(key)
        if isinstance(cond, dict):
            for op, arg in cond.items():
                if op == "$in" and value not in arg:
                    return False
                if op == "$ne" and value == arg:
                    return False
                if op not in ("$in", "$ne"):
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

    def limit(self, n):
        self.docs = self.docs[:n] if n else self.docs
        return self

    async def to_list(self, length=None):
        return [copy.deepcopy(d) for d in (self.docs if length is None else self.docs[:length])]


class FakeCollection:
    def __init__(self):
        self.docs, self.indexes = [], []

    async def create_index(self, keys, name=None, **kw):
        self.indexes.append(name)

    async def insert_one(self, doc):
        self.docs.append(copy.deepcopy(doc))

    async def find_one(self, flt):
        return next((copy.deepcopy(d) for d in self.docs if _match(d, flt)), None)

    def find(self, flt):
        return FakeCursor(d for d in self.docs if _match(d, flt))

    @staticmethod
    def _apply(d, update):
        d.update(copy.deepcopy(update.get("$set", {})))
        for k, v in update.get("$inc", {}).items():
            d[k] = d.get(k, 0) + v

    async def find_one_and_update(self, flt, update, return_document=None):
        for d in self.docs:
            if _match(d, flt):
                self._apply(d, update)
                return copy.deepcopy(d)
        return None

    async def update_many(self, flt, update):
        for d in self.docs:
            if _match(d, flt):
                self._apply(d, update)


class FakeMongoClient:
    def __init__(self):
        self.ok = True
        outer = self

        class _Admin:
            async def command(self, name):
                if not outer.ok:
                    raise RuntimeError("down")

        self.admin = _Admin()


class FakeQueue:
    def __init__(self):
        self.items, self.fail = [], False
        self.ok = True

    async def push(self, job_id):
        if self.fail:
            raise AppError(503, "queue_unavailable", "Job queue is unavailable")
        self.items.append(job_id)

    async def pop(self, timeout):
        import asyncio
        if not self.items:
            raise asyncio.CancelledError  # lets a Worker.run() test terminate
        return self.items.pop(0)

    async def ping(self):
        return self.ok


class FakeStorage:
    def __init__(self):
        self.objects = {}
        self.ok = True

    async def get(self, key):
        if key not in self.objects:
            raise AppError(404, "file_not_found", "Stored file not found")
        return self.objects[key]

    async def ping(self):
        return self.ok


class FakeDocs:
    """Records status callbacks. `script` maps a status to a list of outcomes consumed in order:
    True / False (document gone) / an Exception to raise."""

    def __init__(self):
        self.calls, self.script = [], {}

    async def set_status(self, document_id, status, detail=None, chunk_count=None, page_count=None):
        self.calls.append({"id": document_id, "status": status, "detail": detail, "chunks": chunk_count, "pages": page_count})
        outcomes = self.script.get(status, [])
        outcome = outcomes.pop(0) if outcomes else True
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    @property
    def statuses(self):
        return [c["status"] for c in self.calls]


class FakeEmbedding:
    def __init__(self):
        self.deletes, self.upserts = [], []
        self.upsert_errors: list = []   # consumed one per upsert call; None = succeed

    async def delete_vectors(self, document_id):
        self.deletes.append(document_id)

    async def upsert(self, document_id, owner_id, filename, chunks):
        err = self.upsert_errors.pop(0) if self.upsert_errors else None
        if err:
            raise err
        self.upserts.append({"document_id": document_id, "owner_id": owner_id, "filename": filename, "chunks": chunks})
