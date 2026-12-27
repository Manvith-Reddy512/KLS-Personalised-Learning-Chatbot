"""DynamoDB implementation of JobRepository. Table: kls-ingestion-jobs (see DESIGN.md).

  Job:         pk="JOB#<job_id>"               sk="META"
               gsi1pk=document_id  gsi1sk="<created_at>#<job_id>"               (GSI by_document)
               active_status = "queued"|"processing", present ONLY while active (sparse GSI by_active)
  Active lock: pk="DOCACTIVE#<document_id>"    sk="LOCK"   {"job_id": ...}

The lock item makes find_active's "is a job already running for this document" check strongly
consistent (a GSI query cannot be ConsistentRead=True).
"""
from __future__ import annotations

from typing import Optional

from botocore.exceptions import ClientError

from app.repository import ACTIVE, JobRepository, utcnow
from shared.common.dynamo import (
    DynamoTable, dt_to_str, from_item, is_transaction_cancelled, map_dynamo_error, serialize_value, str_to_dt, to_item,
)
from shared.common.errors import AppError

_DT_FIELDS = ("created_at", "updated_at", "started_at", "finished_at")
# create() retries this many times if it loses a race to take over a stale lock (i.e. another
# concurrent create() also saw the same stale lock and got there first). Each retry re-reads the
# lock with a consistent GetItem, so this bounds "two callers fighting over one stale lock", not
# genuine contention over an actually-active job (that fails fast with 409, no retry).
_MAX_CREATE_LOCK_ATTEMPTS = 5


def _encode_job(job: dict) -> dict:
    out = dict(job)
    out["pk"], out["sk"] = f"JOB#{job['_id']}", "META"
    for f in _DT_FIELDS:
        if f in out and out[f] is not None:
            out[f] = dt_to_str(out[f])
    out["gsi1pk"], out["gsi1sk"] = job["document_id"], f"{dt_to_str(job['created_at'])}#{job['_id']}"
    if job.get("status") in ACTIVE:
        out["active_status"] = job["status"]
    return out


def _decode_job(item: Optional[dict]) -> Optional[dict]:
    if item is None:
        return None
    doc = {k: v for k, v in item.items() if k not in ("pk", "sk", "gsi1pk", "gsi1sk", "active_status")}
    for f in _DT_FIELDS:
        if f in doc and doc[f] is not None:
            doc[f] = str_to_dt(doc[f])
    return doc


class DynamoJobRepository(JobRepository):
    def __init__(self, table: DynamoTable):
        self.table = table

    async def ensure_indexes(self) -> None:
        await self.table.ensure_table(
            key_schema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            attribute_definitions=[
                {"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"},
                {"AttributeName": "gsi1pk", "AttributeType": "S"}, {"AttributeName": "gsi1sk", "AttributeType": "S"},
                {"AttributeName": "active_status", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            global_secondary_indexes=[
                {"IndexName": "by_document",
                 "KeySchema": [{"AttributeName": "gsi1pk", "KeyType": "HASH"}, {"AttributeName": "gsi1sk", "KeyType": "RANGE"}],
                 "Projection": {"ProjectionType": "ALL"}},
                {"IndexName": "by_active",  # sparse: only items with active_status set appear here
                 "KeySchema": [{"AttributeName": "active_status", "KeyType": "HASH"}, {"AttributeName": "created_at", "KeyType": "RANGE"}],
                 "Projection": {"ProjectionType": "ALL"}},
            ],
        )

    async def create(self, job: dict) -> dict:
        """Creates the job row and atomically claims the per-document active-lock in the SAME
        transaction, so "a job row exists" and "the lock is held" can never diverge (previously
        the lock Put had no ConditionExpression at all, so two concurrent create() calls for the
        same document could both succeed, each believing it alone was active for that document).

        A pre-existing lock is handled safely rather than treated as an unconditional block:
          - if it points at a job that is still active (queued/processing), creation is refused
            with a 409 -- there really is an active job for this document.
          - if it points at a job that is finished/failed/missing (a "stale" lock -- e.g. finish()
            updated the job to a terminal status but crashed before releasing the lock), the lock
            is safely taken over: the Put that overwrites it is conditioned on the lock still
            pointing at that exact stale job_id, so a concurrent caller that wins the race first
            (replacing the lock with ITS new job) makes our overwrite fail its condition instead
            of silently clobbering a legitimately active lock. On that race we re-read and retry.
        """
        await self.ensure_indexes()
        job_item = to_item(_encode_job(job))
        lock_pk = f"DOCACTIVE#{job['document_id']}"

        for _ in range(_MAX_CREATE_LOCK_ATTEMPTS):
            lock_resp = await self.table._run(
                self.table.client.get_item, TableName=self.table.table_name,
                Key=to_item({"pk": lock_pk, "sk": "LOCK"}), ConsistentRead=True,
            )
            lock = from_item(lock_resp.get("Item"))
            lock_item = to_item({"pk": lock_pk, "sk": "LOCK", "job_id": job["_id"]})
            if lock is None:
                lock_condition, lock_values = "attribute_not_exists(pk)", None
            else:
                existing = await self.get(lock["job_id"])
                if existing is not None and existing.get("status") in ACTIVE:
                    raise AppError(
                        409, "job_already_active",
                        f"A job is already active for document {job['document_id']}",
                    )
                # Stale lock (its job is missing or terminal): safe to take over, but only if it
                # still points at the exact stale job_id we just inspected.
                lock_condition = "attribute_exists(pk) AND job_id = :old_job"
                lock_values = {":old_job": serialize_value(lock["job_id"])}
            lock_put: dict = {"TableName": self.table.table_name, "Item": lock_item, "ConditionExpression": lock_condition}
            if lock_values:
                lock_put["ExpressionAttributeValues"] = lock_values
            try:
                await self.table._run(
                    self.table.client.transact_write_items,
                    TransactItems=[
                        {"Put": {"TableName": self.table.table_name, "Item": job_item,
                                 "ConditionExpression": "attribute_not_exists(pk)"}},
                        {"Put": lock_put},
                    ],
                )
                return job
            except ClientError as exc:
                if is_transaction_cancelled(exc, "ConditionalCheckFailed", 1):
                    continue  # lock changed under us since the read above -- re-read and retry
                raise map_dynamo_error(exc)
        raise AppError(
            409, "job_already_active",
            f"Could not acquire the active-job lock for document {job['document_id']} after "
            f"{_MAX_CREATE_LOCK_ATTEMPTS} attempts; another job is likely active",
        )

    async def get(self, job_id: str) -> Optional[dict]:
        resp = await self.table._run(
            self.table.client.get_item, TableName=self.table.table_name,
            Key=to_item({"pk": f"JOB#{job_id}", "sk": "META"}), ConsistentRead=True,
        )
        return _decode_job(from_item(resp.get("Item")))

    async def find_active(self, document_id: str) -> Optional[dict]:
        resp = await self.table._run(
            self.table.client.get_item, TableName=self.table.table_name,
            Key=to_item({"pk": f"DOCACTIVE#{document_id}", "sk": "LOCK"}), ConsistentRead=True,
        )
        lock = from_item(resp.get("Item"))
        if lock is None:
            return None
        job = await self.get(lock["job_id"])
        return job if job and job.get("status") in ACTIVE else None

    async def list_for_document(self, document_id: str, limit: int) -> list[dict]:
        resp = await self.table._run(
            self.table.client.query, TableName=self.table.table_name, IndexName="by_document",
            KeyConditionExpression="gsi1pk = :d", ExpressionAttributeValues={":d": serialize_value(document_id)},
            ScanIndexForward=False, Limit=limit,
        )
        return [_decode_job(from_item(i)) for i in resp.get("Items", [])]

    async def claim(self, job_id: str) -> Optional[dict]:
        now = utcnow()
        try:
            resp = await self.table._run(
                self.table.client.update_item, TableName=self.table.table_name,
                Key=to_item({"pk": f"JOB#{job_id}", "sk": "META"}),
                UpdateExpression="SET #status = :processing, active_status = :processing, "
                                 "started_at = :now, updated_at = :now ADD attempts :one",
                ConditionExpression="#status = :queued",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":processing": serialize_value("processing"), ":queued": serialize_value("queued"),
                    ":now": serialize_value(dt_to_str(now)), ":one": serialize_value(1),
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise map_dynamo_error(exc)
        return _decode_job(from_item(resp.get("Attributes")))

    async def finish(self, job_id: str, status: str, error: Optional[dict] = None, stats: Optional[dict] = None) -> None:
        now = utcnow()
        try:
            await self.table._run(
                self.table.client.update_item, TableName=self.table.table_name,
                Key=to_item({"pk": f"JOB#{job_id}", "sk": "META"}),
                UpdateExpression="SET #status = :status, #error = :error, #stats = :stats, "
                                 "finished_at = :now, updated_at = :now REMOVE active_status",
                ExpressionAttributeNames={"#status": "status", "#error": "error", "#stats": "stats"},
                ExpressionAttributeValues={
                    ":status": serialize_value(status), ":error": serialize_value(error),
                    ":stats": serialize_value(stats), ":now": serialize_value(dt_to_str(now)),
                },
            )
        except ClientError as exc:
            raise map_dynamo_error(exc)
        # Best-effort: release the per-document lock if it still points at this job. A terminal
        # status always came from either claim() succeeding first or create() just above, so the
        # lock exists; a race where a newer job already replaced it is left alone on purpose.
        job = await self.get(job_id)
        if job:
            try:
                await self.table._run(
                    self.table.client.delete_item, TableName=self.table.table_name,
                    Key=to_item({"pk": f"DOCACTIVE#{job['document_id']}", "sk": "LOCK"}),
                    ConditionExpression="job_id = :j", ExpressionAttributeValues={":j": serialize_value(job_id)},
                )
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                    # An unrelated AWS error (throttling, a transient 500, ...) is NOT "someone
                    # else now holds the lock" -- it means we don't actually know the lock's
                    # state, and silently treating that as success would leave a stuck lock that
                    # create() might (incorrectly, since the job IS terminal) refuse to take over
                    # if the lock lookup race goes the wrong way. Surface it.
                    raise map_dynamo_error(exc)
                # ConditionalCheckFailedException: a different job now holds the lock (expected
                # when a newer job for the same document already replaced it); nothing to clean up.

    async def recover(self) -> list[str]:
        """Re-queues jobs stuck "processing" (the worker that claimed them died) and reports every
        job still active (processing or queued) so the caller can re-enqueue/re-check them.

        RECOVERY GUARANTEE AND LIMITATIONS (read before relying on this for correctness):
        This reads the sparse `by_active` GSI, which -- like every GSI -- is only EVENTUALLY
        consistent; `ConsistentRead=True` is not an option for a GSI query. That means a job whose
        `active_status` was written (by create() or claim()) a moment ago can be briefly absent
        from this query's results even though the base table item already exists. A single call to
        recover() therefore cannot guarantee it will see every currently-active job -- it can
        silently omit one that was just created/claimed and hasn't replicated to the index yet.

        This is only safe to rely on for its intended purpose (finding jobs orphaned by a crashed
        worker) if recover() is invoked REPEATEDLY/PERIODICALLY (e.g. on a schedule, or on every
        worker-pool startup), not as a single one-shot pass at process start: GSI replication lag
        is normally well under a second, so a job missed on one pass is essentially certain to be
        seen (and, if stuck processing, still be stuck processing) on the next pass moments later.
        A caller that only ever runs this once at startup, and then never again for the lifetime of
        the process, has a real -- if narrow -- window in which a job that crashed immediately
        after being claimed, right before shutdown, is never recovered until the service restarts.
        """
        recovered: list[str] = []
        for status in ("processing", "queued"):
            last_key = None
            while True:
                kwargs = {"TableName": self.table.table_name, "IndexName": "by_active",
                         "KeyConditionExpression": "active_status = :s",
                         "ExpressionAttributeValues": {":s": serialize_value(status)},
                         "ScanIndexForward": True}
                if last_key:
                    kwargs["ExclusiveStartKey"] = last_key
                resp = await self.table._run(self.table.client.query, **kwargs)
                for item in resp.get("Items", []):
                    job = _decode_job(from_item(item))
                    if status == "processing":
                        now = dt_to_str(utcnow())
                        try:
                            await self.table._run(
                                self.table.client.update_item, TableName=self.table.table_name,
                                Key=to_item({"pk": f"JOB#{job['_id']}", "sk": "META"}),
                                UpdateExpression="SET #status = :queued, active_status = :queued, updated_at = :now",
                                ConditionExpression="#status = :processing",
                                ExpressionAttributeNames={"#status": "status"},
                                ExpressionAttributeValues={
                                    ":queued": serialize_value("queued"), ":processing": serialize_value("processing"),
                                    ":now": serialize_value(now),
                                },
                            )
                        except ClientError as exc:
                            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                                raise map_dynamo_error(exc)
                            continue  # already moved on by someone else; don't double-recover
                    recovered.append(job["_id"])
                last_key = resp.get("LastEvaluatedKey")
                if not last_key:
                    break
        return recovered

    async def ping(self) -> bool:
        return await self.table.ping()
