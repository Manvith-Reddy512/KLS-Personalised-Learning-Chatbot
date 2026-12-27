"""Pipeline (real extractors + chunker, fake I/O), worker loop, job API and repository."""
import asyncio

import pytest

from app.config import IngestionSettings
from app.pipeline import IngestionPipeline, Worker
from app.repository import MongoJobRepository, utcnow
from shared.common.errors import AppError
from tests.builders import make_docx, make_pdf
from tests.conftest import KEY
from tests.fakes import FakeCollection, FakeDocs, FakeEmbedding, FakeMongoClient, FakeQueue, FakeStorage

CFG = IngestionSettings(chunk_size=200, chunk_overlap=30, embed_batch_size=2, max_attempts=3, retry_delay_seconds=2.0)
KEY_NAME = "u1/d1/notes.txt"
TEXT = ("Cells are the basic unit of life. " * 12 + "\n\n" + "Mitochondria produce energy for the cell. " * 12).encode()


class Rig:
    def __init__(self, filename="notes.txt", data=TEXT, cfg=CFG):
        self.col = FakeCollection()
        self.repo = MongoJobRepository(self.col, FakeMongoClient())
        self.storage, self.docs, self.emb = FakeStorage(), FakeDocs(), FakeEmbedding()
        self.sleeps: list[float] = []
        self.storage.objects[KEY_NAME] = data
        self.filename = filename

        async def fake_sleep(s):
            self.sleeps.append(s)

        self.pipeline = IngestionPipeline(self.repo, self.storage, self.docs, self.emb, cfg, sleep=fake_sleep)

    async def submit(self, job_id="j1"):
        await self.repo.create({"_id": job_id, "document_id": "d1", "owner_id": "u1", "filename": self.filename,
                                "storage_key": KEY_NAME, "status": "queued", "attempts": 0, "error": None, "stats": None,
                                "created_at": utcnow(), "updated_at": utcnow(), "started_at": None, "finished_at": None})

    def job(self, job_id="j1"):
        return next(d for d in self.col.docs if d["_id"] == job_id)

    def run(self, job_id="j1"):
        async def go():
            await self.submit(job_id)
            await self.pipeline.process(job_id)
        asyncio.run(go())
        return self.job(job_id)


# ---------------- happy paths ----------------
def test_txt_job_completes_and_indexes_in_batches():
    rig = Rig()
    job = rig.run()
    assert job["status"] == "completed" and job["attempts"] == 1 and job["error"] is None
    chunks = [c for u in rig.emb.upserts for c in u["chunks"]]
    assert job["stats"] == {"pages": None, "chunks": len(chunks), "characters": job["stats"]["characters"]} and len(chunks) > 4
    assert all(len(u["chunks"]) <= 2 for u in rig.emb.upserts)                      # embed_batch_size
    assert [c["index"] for c in chunks] == list(range(len(chunks)))
    assert all(u["document_id"] == "d1" and u["owner_id"] == "u1" and u["filename"] == "notes.txt" for u in rig.emb.upserts)
    assert rig.emb.deletes == ["d1"]                                                 # old vectors cleared first
    assert rig.docs.statuses == ["processing", "ready"]
    assert rig.docs.calls[-1]["chunks"] == len(chunks)


def test_pdf_chunks_carry_page_numbers_and_page_count():
    rig = Rig("notes.pdf", make_pdf(["Alpha page text. " * 20, "Beta page text. " * 20]))
    job = rig.run()
    assert job["status"] == "completed" and job["stats"]["pages"] == 2
    pages = {c["page"] for u in rig.emb.upserts for c in u["chunks"]}
    assert pages == {1, 2}
    assert rig.docs.calls[-1]["pages"] == 2


def test_docx_job_completes():
    rig = Rig("notes.docx", make_docx(["Intro paragraph. " * 10, "Second paragraph. " * 10]))
    assert rig.run()["status"] == "completed"


# ---------------- permanent failures ----------------
@pytest.mark.parametrize("filename,data,code", [
    ("notes.pdf", make_pdf(["", ""]), "no_extractable_text"),
    ("notes.docx", b"not a zip", "corrupt_file"),
    ("notes.exe", b"x", "unsupported_file_type"),
])
def test_extraction_failures_mark_document_failed_without_retry(filename, data, code):
    rig = Rig(filename, data)
    job = rig.run()
    assert job["status"] == "failed" and job["error"]["code"] == code
    assert rig.docs.statuses == ["processing", "failed"] and rig.docs.calls[-1]["detail"]
    assert rig.emb.upserts == [] and rig.sleeps == []
    assert rig.emb.deletes == ["d1"]                                                 # cleanup is idempotent and safe


def test_missing_file_fails_with_file_not_found():
    rig = Rig()
    rig.storage.objects.clear()
    job = rig.run()
    assert job["status"] == "failed" and job["error"]["code"] == "file_not_found"


# ---------------- transient failures / retries ----------------
def test_transient_embedding_failure_is_retried_then_succeeds():
    rig = Rig()
    rig.emb.upsert_errors = [AppError(503, "llm_unavailable", "down"), AppError(504, "upstream_timeout", "slow")]
    job = rig.run()
    assert job["status"] == "completed" and rig.sleeps == [2.0, 4.0]                  # linear backoff
    assert len(rig.emb.deletes) == 3                                                  # every attempt restarts clean


def test_persistent_failure_gives_up_cleans_up_and_tells_user_how_to_retry():
    rig = Rig()
    rig.emb.upsert_errors = [AppError(503, "llm_unavailable", "Cannot reach Ollama")] * 10
    job = rig.run()
    assert job["status"] == "failed" and job["error"]["code"] == "llm_unavailable"
    assert rig.emb.upserts == [] and len(rig.sleeps) == 2                             # 3 attempts
    failed = rig.docs.calls[-1]
    assert failed["status"] == "failed" and "/ingest" in failed["detail"] and "Ollama" not in failed["detail"]


def test_non_transient_upstream_error_is_not_retried():
    rig = Rig()
    rig.emb.upsert_errors = [AppError(401, "invalid_internal_key", "bad key")]
    job = rig.run()
    assert job["status"] == "failed" and job["error"]["code"] == "invalid_internal_key" and rig.sleeps == []


def test_document_service_down_fails_job_gracefully():
    rig = Rig()
    rig.docs.script = {"processing": [AppError(502, "upstream_unavailable", "x")] * 5,
                       "failed": [AppError(502, "upstream_unavailable", "x")]}
    job = rig.run()
    assert job["status"] == "failed" and job["error"]["code"] == "upstream_unavailable"


def test_unexpected_exception_becomes_internal_error():
    rig = Rig()
    rig.emb.upsert_errors = [RuntimeError("boom")]
    job = rig.run()
    assert job["status"] == "failed" and job["error"]["code"] == "internal_error"


# ---------------- deleted while processing ----------------
def test_document_deleted_before_start_cancels_job_without_work():
    rig = Rig()
    rig.docs.script = {"processing": [False]}
    job = rig.run()
    assert job["status"] == "cancelled" and rig.emb.upserts == []


def test_document_deleted_during_processing_removes_new_vectors():
    rig = Rig()
    rig.docs.script = {"ready": [False]}
    job = rig.run()
    assert job["status"] == "cancelled" and job["error"]["code"] == "document_deleted"
    assert rig.emb.upserts and rig.emb.deletes[-1] == "d1"                            # vectors written, then removed
    assert rig.docs.statuses == ["processing", "ready"]


def test_duplicate_queue_entry_is_processed_once():
    rig = Rig()

    async def go():
        await rig.submit()
        await rig.pipeline.process("j1")
        n = len(rig.emb.upserts)
        await rig.pipeline.process("j1")          # same id popped twice
        await rig.pipeline.process("ghost")
        return n

    assert asyncio.run(go()) == len(rig.emb.upserts) and rig.job()["attempts"] == 1


# ---------------- worker + recovery ----------------
def test_worker_recovers_interrupted_jobs_and_processes_queue_in_order():
    rig = Rig()
    queue = FakeQueue()

    async def go():
        await rig.submit("crashed")
        await rig.col.find_one_and_update({"_id": "crashed"}, {"$set": {"status": "processing"}})   # worker died mid-job
        await rig.submit("fresh")
        worker = Worker(rig.repo, queue, rig.pipeline)
        with pytest.raises(asyncio.CancelledError):
            await worker.run()                     # FakeQueue raises CancelledError when empty

    asyncio.run(go())
    assert rig.job("crashed")["status"] == "completed" and rig.job("fresh")["status"] == "completed"
    assert rig.job("crashed")["attempts"] == 1


def test_worker_survives_a_crashing_job():
    rig = Rig()
    queue = FakeQueue()
    queue.items = ["j1", "j2"]
    original = rig.pipeline.process
    seen = []

    async def flaky(job_id):
        seen.append(job_id)
        if job_id == "j1":
            raise RuntimeError("unexpected")
        await original(job_id)

    rig.pipeline.process = flaky

    async def go():
        await rig.submit("j2")
        with pytest.raises(asyncio.CancelledError):
            await Worker(rig.repo, queue, rig.pipeline).run()

    asyncio.run(go())
    # recovery re-queues j2, so it is popped twice; the atomic claim makes the second pop a no-op
    assert seen[:2] == ["j1", "j2"] and rig.job("j2")["status"] == "completed" and rig.job("j2")["attempts"] == 1


# ---------------- repository ----------------
def test_repository_claim_is_atomic_and_recover_orders_jobs():
    rig = Rig()

    async def go():
        await rig.submit("a")
        first, second = await rig.repo.claim("a"), await rig.repo.claim("a")
        assert first["status"] == "processing" and first["attempts"] == 1 and second is None
        assert await rig.repo.claim("ghost") is None
        await rig.submit("b")
        assert await rig.repo.recover() == ["a", "b"]
        assert (await rig.repo.get("a"))["status"] == "queued"
        assert (await rig.repo.find_active("d1"))["_id"] in ("a", "b")
        await rig.repo.finish("a", "failed", error={"code": "x", "message": "y"})
        await rig.repo.finish("b", "completed", stats={"chunks": 1, "characters": 1, "pages": None})
        assert await rig.repo.find_active("d1") is None
        assert rig.col.indexes == ["doc_created", "status"]

    asyncio.run(go())


# ---------------- HTTP API ----------------
BODY = {"document_id": "d1", "owner_id": "u1", "filename": "a.pdf", "storage_key": "u1/d1/a.pdf", "content_type": "application/pdf"}


def test_api_requires_internal_key(env):
    assert env.client.post("/api/v1/jobs", json=BODY).status_code == 401
    assert env.client.post("/api/v1/jobs", json=BODY, headers={"X-Internal-Key": "nope"}).status_code == 401
    assert env.client.get("/api/v1/jobs/x").status_code == 401
    assert env.client.get("/health").status_code == 200


def test_api_create_job_queues_and_is_idempotent(env):
    r = env.client.post("/api/v1/jobs", json=BODY, headers=KEY)
    j = r.json()
    assert r.status_code == 202 and j["status"] == "queued" and j["document_id"] == "d1" and env.queue.items == [j["id"]]
    again = env.client.post("/api/v1/jobs", json=BODY, headers=KEY)
    assert again.json()["id"] == j["id"] and env.queue.items == [j["id"]]            # no duplicate job
    env.col.docs[0]["status"] = "completed"
    assert env.client.post("/api/v1/jobs", json=BODY, headers=KEY).json()["id"] != j["id"]   # re-index allowed
    assert len(env.queue.items) == 2


def test_api_queue_outage_marks_job_failed_and_returns_503(env):
    env.queue.fail = True
    r = env.client.post("/api/v1/jobs", json=BODY, headers=KEY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "queue_unavailable"
    assert env.col.docs[0]["status"] == "failed"
    env.queue.fail = False
    assert env.client.post("/api/v1/jobs", json=BODY, headers=KEY).status_code == 202   # not blocked by the failed job


@pytest.mark.parametrize("patch", [{"document_id": ""}, {"filename": ""}, {"storage_key": "k" * 1025}, {"owner_id": None}])
def test_api_validation(env, patch):
    r = env.client.post("/api/v1/jobs", json={**BODY, **patch}, headers=KEY)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_api_get_and_list_jobs(env):
    j = env.client.post("/api/v1/jobs", json=BODY, headers=KEY).json()
    got = env.client.get(f"/api/v1/jobs/{j['id']}", headers=KEY)
    assert got.status_code == 200 and got.json()["id"] == j["id"] and "owner_id" not in got.json()
    assert env.client.get("/api/v1/jobs/ghost", headers=KEY).json()["error"]["code"] == "job_not_found"
    assert [x["id"] for x in env.client.get("/api/v1/jobs?document_id=d1", headers=KEY).json()] == [j["id"]]
    assert env.client.get("/api/v1/jobs?document_id=other", headers=KEY).json() == []
    assert env.client.get("/api/v1/jobs", headers=KEY).status_code == 422


def test_health_ready_metrics_docs(env):
    class Done:
        def done(self):
            return False

    from app.main import app
    app.state.worker_task = Done()
    app.state.storage = FakeStorage()
    r = env.client.get("/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"mongo": True, "redis": True, "object_storage": True, "worker": True}
    env.queue.ok = False
    env.mongo.ok = False
    app.state.worker_task = None
    checks = env.client.get("/ready").json()["checks"]
    assert checks == {"mongo": False, "redis": False, "object_storage": True, "worker": False}
    assert env.client.get("/metrics").status_code == 200
    assert env.client.get("/openapi.json").json()["info"]["title"] == "KLS Ingestion Service"
