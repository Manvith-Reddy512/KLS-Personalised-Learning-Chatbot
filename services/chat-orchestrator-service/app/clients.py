"""Clients for the services the orchestrator coordinates."""
import json
import logging
from typing import Any, AsyncIterator, Optional

import httpx

from shared.common.errors import AppError
from shared.common.http import ServiceClient
from shared.common.internal import internal_headers

logger = logging.getLogger("chat.clients")


class UserClient:
    """Authenticates callers by asking user-service who owns the bearer token (also returns preferences)."""

    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("user-service", base_url, timeout)

    async def me(self, authorization: str) -> dict:
        return await self._c.get("/api/v1/users/me", headers={"Authorization": authorization})


class DocumentClient:
    """Validates that every conversation-scoped document belongs to the authenticated owner."""

    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("document-service", base_url, timeout)

    async def validate_scope(self, owner_id: str, document_ids: list[str]) -> list[str]:
        if not document_ids:
            return []
        result = await self._c.post("/internal/v1/documents/validate-scope",
                                    json={"owner_id": owner_id, "document_ids": document_ids},
                                    headers=internal_headers())
        return result.get("document_ids", [])


class RetrievalClient:
    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("retrieval-service", base_url, timeout)

    async def search(self, query: str, owner_id: str, top_k: int, min_score: float,
                     document_ids: Optional[list[str]]) -> list[dict]:
        body: dict[str, Any] = {"query": query, "owner_id": owner_id, "top_k": top_k, "min_score": min_score}
        # An empty list means no document access; it must never broaden to all user documents.
        body["document_ids"] = list(document_ids or [])
        return (await self._c.post("/api/v1/search", json=body, headers=internal_headers())).get("results", [])


class ContextClient:
    def __init__(self, base_url: str, timeout: float):
        self._c = ServiceClient("context-builder-service", base_url, timeout)

    async def build(self, payload: dict) -> dict:
        return await self._c.post("/api/v1/context/build", json=payload, headers=internal_headers())


def _upstream_error(status: int, raw: bytes) -> AppError:
    code, message = "upstream_error", f"llm-service returned {status}"
    try:
        err = json.loads(raw).get("error", {})
        code, message = err.get("code", code), err.get("message", message)
    except Exception:
        pass
    return AppError(status if status < 500 else 502, code, message)


class LLMClient:
    def __init__(self, base_url: str, timeout: float):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._c = ServiceClient("llm-service", base_url, timeout)

    @staticmethod
    def _body(messages: list[dict], temperature: float, max_tokens: int) -> dict:
        return {"messages": messages, "temperature": temperature, "max_tokens": max_tokens}

    async def generate(self, messages: list[dict], temperature: float, max_tokens: int) -> dict:
        return await self._c.post("/v1/generate", json=self._body(messages, temperature, max_tokens))

    async def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncIterator[str]:
        """Yields text chunks from llm-service's SSE endpoint. HTTP errors are raised before the first chunk."""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=5.0)) as client:
                async with client.stream("POST", f"{self.base_url}/v1/generate/stream",
                                         json=self._body(messages, temperature, max_tokens)) as r:
                    if r.status_code >= 400:
                        raise _upstream_error(r.status_code, await r.aread())
                    async for line in r.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        payload = line[6:]
                        if payload == "[DONE]":
                            return
                        event = json.loads(payload)
                        if "error" in event:
                            err = event["error"]
                            raise AppError(502, err.get("code", "llm_error"), err.get("message", "Streaming failed"))
                        yield event["token"]
        except httpx.TimeoutException:
            raise AppError(504, "upstream_timeout", "llm-service timed out")
        except httpx.HTTPError as exc:
            raise AppError(502, "upstream_unavailable", f"llm-service unreachable: {exc.__class__.__name__}")
