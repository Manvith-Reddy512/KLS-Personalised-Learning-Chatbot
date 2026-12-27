import copy
import itertools

from shared.common.errors import AppError


def _match(doc, flt):
    return all(doc.get(k) == v for k, v in flt.items())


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
        return [copy.deepcopy(d) for d in (self.docs if length is None else self.docs[:length])]


class FakeCollection:
    def __init__(self):
        self.docs, self.indexes = [], []
        self.insert_many_error = None

    async def create_index(self, keys, name=None, **kw):
        self.indexes.append(name)

    async def insert_one(self, doc):
        self.docs.append(copy.deepcopy(doc))

    async def insert_many(self, docs, ordered=True, session=None):
        if self.insert_many_error is not None:
            raise self.insert_many_error
        self.docs.extend(copy.deepcopy(list(docs)))

    async def find_one(self, flt):
        return next((copy.deepcopy(d) for d in self.docs if _match(d, flt)), None)

    def find(self, flt):
        return FakeCursor(d for d in self.docs if _match(d, flt))

    async def count_documents(self, flt):
        return sum(1 for d in self.docs if _match(d, flt))

    async def find_one_and_update(self, flt, update, return_document=None, session=None):
        for d in self.docs:
            if _match(d, flt):
                d.update(copy.deepcopy(update.get("$set", {})))
                for k, v in update.get("$inc", {}).items():
                    d[k] = d.get(k, 0) + v
                return copy.deepcopy(d)
        return None

    async def delete_one(self, flt):
        for i, d in enumerate(self.docs):
            if _match(d, flt):
                del self.docs[i]
                return

    async def delete_many(self, flt):
        self.docs = [d for d in self.docs if not _match(d, flt)]


class FakeMongoClient:
    def __init__(self):
        self.ok = True
        self._transaction_collections = []
        outer = self

        class _Admin:
            async def command(self, name):
                if not outer.ok:
                    raise RuntimeError("down")

        self.admin = _Admin()

    def register_transaction_collections(self, *collections):
        self._transaction_collections = list(collections)

    def start_session(self):
        outer = self

        class _Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def with_transaction(self, callback):
                snapshots = [copy.deepcopy(collection.docs) for collection in outer._transaction_collections]
                try:
                    return await callback(self)
                except Exception:
                    for collection, snapshot in zip(outer._transaction_collections, snapshots):
                        collection.docs = snapshot
                    raise

        return _Session()


USERS = {"tokA": {"id": "user-a", "email": "a@x.com", "role": "student",
                  "preferences": {"difficulty_level": "beginner", "preferred_language": "en", "learning_styles": []}},
         "tokB": {"id": "user-b", "email": "b@x.com", "role": "student", "preferences": {}}}


class FakeUsers:
    async def me(self, authorization):
        user = USERS.get(authorization.removeprefix("Bearer "))
        if user is None:
            raise AppError(401, "invalid_token", "Access token is invalid")
        return user


class FakeDocuments:
    def __init__(self):
        self.calls = []
        self.fail = None

    async def validate_scope(self, owner_id, document_ids):
        self.calls.append({"owner_id": owner_id, "document_ids": list(document_ids)})
        if self.fail:
            raise self.fail
        return list(dict.fromkeys(document_ids))


class FakeRetrieval:
    def __init__(self):
        self.calls, self.hits, self.fail = [], [], None

    async def search(self, query, owner_id, top_k, min_score, document_ids):
        if self.fail:
            raise self.fail
        self.calls.append({"query": query, "owner_id": owner_id, "top_k": top_k, "min_score": min_score,
                           "document_ids": document_ids})
        return self.hits if document_ids else []


class FakeContext:
    """Mimics context-builder: numbers the hits, returns messages (or not grounded when there are none)."""

    def __init__(self):
        self.calls = []

    async def build(self, payload):
        self.calls.append(payload)
        chunks = payload["chunks"]
        sources = [{"id": i, "document_id": c["document_id"], "filename": c["filename"], "title": None, "page": c.get("page"),
                    "chunk_index": c.get("chunk_index"), "score": c.get("score"), "snippet": c["text"][:200]}
                   for i, c in enumerate(chunks, start=1)]
        if not chunks:
            return {"messages": [], "sources": [], "grounded": False, "stats": {}}
        msgs = [{"role": "system", "content": "SYSTEM"}, *payload["history"],
                {"role": "user", "content": "CTX " + "|".join(c["text"] for c in chunks) + " Q: " + payload["question"]}]
        return {"messages": msgs, "sources": sources, "grounded": True, "stats": {"chunks_included": len(chunks)}}


class FakeLLM:
    def __init__(self):
        self.calls, self.answer = [], "Mitochondria produce ATP [1]. See also [2] and [9]."
        self.rewrite_result = "what are the three laws of motion"
        self.fail, self.rewrite_fail = None, False
        self.stream_tokens, self.stream_fail_after, self.stream_start_error = ["Mito", "chondria [1]"], None, None

    async def generate(self, messages, temperature, max_tokens):
        self.calls.append({"messages": messages, "temperature": temperature, "max_tokens": max_tokens})
        if "standalone search query" in messages[0]["content"]:
            if self.rewrite_fail:
                raise AppError(503, "llm_unavailable", "down")
            return {"content": self.rewrite_result}
        if self.fail:
            raise self.fail
        return {"content": self.answer, "model": "qwen3:8b", "provider": "ollama",
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}}

    async def stream(self, messages, temperature, max_tokens):
        self.calls.append({"messages": messages, "stream": True})
        if self.stream_start_error:
            raise self.stream_start_error
        for i, tok in enumerate(self.stream_tokens):
            if self.stream_fail_after is not None and i == self.stream_fail_after:
                raise AppError(502, "llm_error", "out of memory")
            yield tok
