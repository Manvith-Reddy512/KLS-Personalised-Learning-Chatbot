"""Tiny client for service-to-service calls with uniform error mapping."""
from typing import Any

import httpx

from shared.common.errors import AppError


class ServiceClient:
    def __init__(self, name: str, base_url: str, timeout: float = 30.0):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self.base_url}{path}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.request(method, url, **kwargs)
        except httpx.TimeoutException:
            raise AppError(504, "upstream_timeout", f"{self.name} timed out")
        except httpx.HTTPError as exc:
            raise AppError(502, "upstream_unavailable", f"{self.name} unreachable: {exc.__class__.__name__}")

        if resp.status_code >= 400:
            code, message = "upstream_error", f"{self.name} returned {resp.status_code}"
            try:
                err = resp.json().get("error", {})
                code, message = err.get("code", code), err.get("message", message)
            except Exception:
                pass
            raise AppError(resp.status_code if resp.status_code < 500 else 502, code, message)
        return resp.json()

    async def get(self, path: str, **kw: Any) -> Any:
        return await self.request("GET", path, **kw)

    async def post(self, path: str, **kw: Any) -> Any:
        return await self.request("POST", path, **kw)
