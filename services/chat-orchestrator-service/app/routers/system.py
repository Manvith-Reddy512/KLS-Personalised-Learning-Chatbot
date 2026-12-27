"""Endpoints that existed before the RAG flow. Paths and behaviour are unchanged."""
import asyncio

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, Field

from shared.common.config import get_settings
from shared.common.http import ServiceClient

settings = get_settings()
router = APIRouter(prefix="/api/v1", tags=["orchestrator"])
llm = ServiceClient("llm-service", settings.llm_service_url, timeout=settings.llm_timeout_seconds)

SERVICES = {
    "user": settings.user_service_url,
    "document": settings.document_service_url,
    "ingestion": settings.ingestion_service_url,
    "embedding": settings.embedding_service_url,
    "retrieval": settings.retrieval_service_url,
    "context-builder": settings.context_builder_service_url,
    "llm": settings.llm_service_url,
}


async def _probe(name: str, url: str) -> tuple[str, dict]:
    try:
        async with httpx.AsyncClient(timeout=3.0) as c:
            r = await c.get(f"{url}/ready")
        return name, {**r.json(), "status": "up" if r.status_code == 200 else "degraded"}
    except Exception:
        return name, {"status": "down"}


@router.get("/system/status")
async def system_status():
    """Aggregated health of all services (feeds the admin dashboard in a later phase)."""
    results = dict(await asyncio.gather(*(_probe(n, u) for n, u in SERVICES.items())))
    overall = "up" if all(v["status"] == "up" for v in results.values()) else "degraded"
    return {"status": overall, "services": results}


class LLMTestRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


@router.post("/dev/llm-test")
async def llm_test(body: LLMTestRequest):
    """Smoke test: orchestrator -> llm-service -> Ollama (no documents involved)."""
    return await llm.post(
        "/v1/generate",
        json={
            "messages": [
                {"role": "system", "content": "You are a concise study assistant."},
                {"role": "user", "content": body.message},
            ]
        },
    )
