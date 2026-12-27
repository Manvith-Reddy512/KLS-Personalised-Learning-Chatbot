"""Opt-in integration test against a REAL Redis. Run:
    $env:KLS_INTEGRATION="1"; pytest services/ingestion-service/tests/test_integration_redis.py
Uses REDIS_URL (default redis://localhost:6379/0) and a throw-away queue name."""
import asyncio
import os
import uuid

import pytest
from redis.asyncio import Redis

from app.queue import RedisJobQueue

pytestmark = pytest.mark.skipif(os.environ.get("KLS_INTEGRATION") != "1", reason="set KLS_INTEGRATION=1")


def test_fifo_order_timeout_and_ping():
    client = Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True)
    queue = RedisJobQueue(client, f"kls-it-{uuid.uuid4().hex[:8]}")

    async def go():
        try:
            assert await queue.ping() is True
            for job_id in ("a", "b", "c"):
                await queue.push(job_id)
            assert [await queue.pop(1), await queue.pop(1), await queue.pop(1)] == ["a", "b", "c"]   # FIFO
            assert await queue.pop(1) is None                                                        # timeout -> None
        finally:
            await client.delete(queue.name)
            await queue.aclose()

    asyncio.run(go())
