"""Dependency-free readiness probes (no DB drivers needed in Phase 1)."""
import asyncio
from urllib.parse import urlparse

import httpx

_DEFAULT_PORTS = {"mongodb": 27017, "redis": 6379, "http": 80, "https": 443}


async def tcp_check(url: str, timeout: float = 2.0) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname
    port = parsed.port or _DEFAULT_PORTS.get(parsed.scheme, 80)
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        writer.close()
        await writer.wait_closed()
        return True
    except Exception:
        return False


async def http_check(url: str, timeout: float = 2.0) -> bool:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            return (await client.get(url)).status_code < 400
    except Exception:
        return False
