import asyncio
import importlib.util
import sys
import types

import pytest

# Redis is a production dependency; this small exception shim keeps these queue-unit
# tests runnable in minimal validation environments that do not install redis-py.
if importlib.util.find_spec("redis") is None:
    redis_module = types.ModuleType("redis")
    exceptions_module = types.ModuleType("redis.exceptions")
    class RedisError(Exception):
        pass
    exceptions_module.RedisError = RedisError
    redis_module.exceptions = exceptions_module
    sys.modules["redis"] = redis_module
    sys.modules["redis.exceptions"] = exceptions_module
else:
    from redis.exceptions import RedisError

from app.queue import RedisJobQueue
from shared.common.errors import AppError


class FailingRedis:
    async def lpush(self, *args):
        raise RedisError("offline")
    async def brpop(self, *args, **kwargs):
        raise RedisError("offline")
    async def ping(self):
        raise RedisError("offline")
    async def aclose(self):
        return None


def test_queue_push_maps_redis_unavailability_to_service_error():
    queue = RedisJobQueue(FailingRedis(), "jobs")
    with pytest.raises(AppError) as exc:
        asyncio.run(queue.push("job-1"))
    assert (exc.value.status_code, exc.value.code) == (503, "queue_unavailable")


def test_queue_pop_propagates_redis_failure_for_worker_retry():
    queue = RedisJobQueue(FailingRedis(), "jobs")
    with pytest.raises(RedisError):
        asyncio.run(queue.pop(1))


def test_queue_ping_reports_unavailable():
    queue = RedisJobQueue(FailingRedis(), "jobs")
    assert asyncio.run(queue.ping()) is False
