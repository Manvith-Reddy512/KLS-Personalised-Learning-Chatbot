"""DynamoJobRepository tests against moto. Focus: find_active()'s strongly-consistent lock,
claim() race safety, and recover()."""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest

moto = pytest.importorskip("moto")
boto3 = pytest.importorskip("boto3")
from moto import mock_aws  # noqa: E402

from app.dynamo_repository import DynamoJobRepository  # noqa: E402
from shared.common.config import Settings  # noqa: E402
from shared.common.dynamo import DynamoTable  # noqa: E402
from shared.common.errors import AppError  # noqa: E402


def _job(document_id: str, owner_id: str = "user-a", status: str = "queued") -> dict:
    now = datetime.now(timezone.utc)
    return {"_id": str(uuid.uuid4()), "document_id": document_id, "owner_id": owner_id, "filename": "a.pdf",
            "storage_key": "k/1", "content_type": "application/pdf", "status": status, "attempts": 0,
            "error": None, "stats": None, "created_at": now, "updated_at": now, "started_at": None,
            "finished_at": None}


@pytest.fixture
def repo():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        table = DynamoTable(Settings(db_backend="dynamodb-local", dynamodb_region="us-east-1"),
                            "kls-ingestion-jobs-test", client=client)
        # Moto transactions mutate shared dictionaries without thread safety.
        # Serialize individual mocked operations, preserving interleaved repository calls.
        operation_lock = asyncio.Lock()
        real_run = table._run

        async def moto_run(fn, **kwargs):
            async with operation_lock:
                return await real_run(fn, **kwargs)

        table._run = moto_run
        yield DynamoJobRepository(table)


def test_find_active_returns_the_job_while_queued_or_processing(repo):
    job = _job("doc-1")

    async def run():
        await repo.create(job)
        return await repo.find_active("doc-1")

    found = asyncio.run(run())
    assert found is not None and found["_id"] == job["_id"]


def test_find_active_returns_none_once_the_job_is_finished(repo):
    job = _job("doc-1")

    async def run():
        await repo.create(job)
        await repo.claim(job["_id"])
        await repo.finish(job["_id"], "completed", stats={"chunks": 3})
        return await repo.find_active("doc-1")

    assert asyncio.run(run()) is None


def test_claim_is_only_ever_won_once(repo):
    job = _job("doc-1")

    async def run():
        await repo.create(job)
        first = await repo.claim(job["_id"])
        second = await repo.claim(job["_id"])  # already processing now
        return first, second

    first, second = asyncio.run(run())
    assert first is not None and first["status"] == "processing" and first["attempts"] == 1
    assert second is None


def test_list_for_document_only_returns_that_documents_jobs(repo):
    j1, j2 = _job("doc-1"), _job("doc-2")

    async def run():
        await repo.create(j1)
        await repo.create(j2)
        return await repo.list_for_document("doc-1", limit=10)

    jobs = asyncio.run(run())
    assert len(jobs) == 1 and jobs[0]["_id"] == j1["_id"]


def test_recover_requeues_processing_jobs_and_includes_queued_ones(repo):
    processing_job, queued_job = _job("doc-1"), _job("doc-2")

    async def run():
        await repo.create(processing_job)
        await repo.claim(processing_job["_id"])  # -> processing
        await repo.create(queued_job)  # stays queued
        ids = await repo.recover()
        after = await repo.get(processing_job["_id"])
        return ids, after

    ids, after = asyncio.run(run())
    assert set(ids) == {processing_job["_id"], queued_job["_id"]}
    assert after["status"] == "queued"  # recovered back to queued, ready to be claimed again


def test_create_refuses_a_second_job_while_one_is_already_active_for_the_document(repo):
    first, second = _job("doc-1"), _job("doc-1")

    async def run():
        await repo.create(first)
        await repo.create(second)

    with pytest.raises(AppError) as exc:
        asyncio.run(run())
    assert exc.value.status_code == 409 and exc.value.code == "job_already_active"


def test_create_safely_takes_over_a_stale_lock_left_by_a_finished_job(repo):
    """A job that reached a terminal status releases its lock in finish(); create() must still be
    able to start a fresh job for the same document afterward (the lock is "stale", not active)."""
    first, second = _job("doc-1"), _job("doc-1")

    async def run():
        await repo.create(first)
        await repo.claim(first["_id"])
        await repo.finish(first["_id"], "completed", stats={"chunks": 1})
        await repo.create(second)  # must succeed: first's lock was released
        return await repo.find_active("doc-1")

    active = asyncio.run(run())
    assert active is not None and active["_id"] == second["_id"]


def test_create_takes_over_a_lock_left_dangling_by_a_crash_between_finish_and_lock_release(repo):
    """Simulates finish() updating the job to a terminal status but crashing before it could
    delete the per-document lock (the lock item is left pointing at a now-terminal job_id --
    a "stale lock" that must not permanently block new jobs for that document)."""
    stuck = _job("doc-1")

    async def run():
        await repo.create(stuck)
        await repo.claim(stuck["_id"])
        # Move the job straight to a terminal status without going through finish(), so the lock
        # is left dangling exactly as it would be after a mid-finish() crash.
        await repo.table._run(
            repo.table.client.update_item, TableName=repo.table.table_name,
            Key={"pk": {"S": f"JOB#{stuck['_id']}"}, "sk": {"S": "META"}},
            UpdateExpression="SET #status = :s REMOVE active_status",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":s": {"S": "failed"}},
        )
        new_job = _job("doc-1")
        await repo.create(new_job)  # must not raise 409: the existing lock is stale
        return new_job

    created = asyncio.run(run())
    assert created is not None


def test_concurrent_create_for_the_same_document_only_lets_one_job_become_active(repo):
    """Several callers racing to create the first job for the same (never-seen-before) document:
    exactly one must win the lock; every other caller must see job_already_active, never a
    silently-accepted second active job (the bug attribute_not_exists(pk) on the job Put alone,
    with no condition on the lock Put, allowed)."""
    jobs = [_job("doc-race") for _ in range(5)]

    async def run():
        results = await asyncio.gather(
            *(repo.create(j) for j in jobs), return_exceptions=True,
        )
        return results

    results = asyncio.run(run())
    successes = [r for r in results if not isinstance(r, Exception)]
    failures = [r for r in results if isinstance(r, Exception)]
    assert len(successes) == 1
    assert len(failures) == 4
    assert all(isinstance(f, AppError) and f.code == "job_already_active" for f in failures)
