"""Redis-backed FIFO job queue (LPUSH + BRPOP). Jobs survive restarts thanks to Redis AOF persistence."""
from abc import ABC, abstractmethod
from typing import Optional

from redis.exceptions import RedisError

from shared.common.errors import AppError


class JobQueue(ABC):
    @abstractmethod
    async def push(self, job_id: str) -> None: ...
    @abstractmethod
    async def pop(self, timeout: int) -> Optional[str]: ...
    @abstractmethod
    async def ping(self) -> bool: ...
    async def aclose(self) -> None: ...


class RedisJobQueue(JobQueue):
    def __init__(self, redis_client, name: str):
        self.r = redis_client
        self.name = name

    async def push(self, job_id: str) -> None:
        try:
            await self.r.lpush(self.name, job_id)
        except RedisError:
            raise AppError(503, "queue_unavailable", "Job queue is unavailable")

    async def pop(self, timeout: int) -> Optional[str]:
        item = await self.r.brpop(self.name, timeout=timeout)
        return item[1] if item else None

    async def ping(self) -> bool:
        try:
            return bool(await self.r.ping())
        except RedisError:
            return False

    async def aclose(self) -> None:
        await self.r.aclose()
