import json
import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from prometheus_client import Counter

from app.providers.base import LLMProvider
from app.providers.factory import close_provider, get_provider
from app.schemas import EmbedRequest, EmbedResponse, GenerateRequest, GenerateResponse
from shared.common.app_factory import create_app
from shared.common.config import get_settings
from shared.common.errors import AppError

logger = logging.getLogger("llm")
settings = get_settings()

LLM_TOKENS = Counter("llm_tokens_total", "Tokens processed by the LLM service", ["provider", "type"])
LLM_EMBEDDINGS = Counter("llm_embedded_texts_total", "Texts embedded by the LLM service", ["provider"])


async def _provider_ready() -> bool:
    try:
        return await get_provider().health()
    except Exception:  # e.g. bad LLM_PROVIDER config or missing boto3
        logger.exception("Provider readiness check failed")
        return False


@asynccontextmanager
async def lifespan(_):
    yield
    await close_provider()


app = create_app(settings, readiness_checks={"llm_provider": _provider_ready}, lifespan=lifespan)
router = APIRouter(prefix="/v1", tags=["llm"])


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.get("/info")
async def info(provider: LLMProvider = Depends(get_provider)):
    return provider.info()


@router.get("/status")
async def status(provider: LLMProvider = Depends(get_provider)):
    """Detailed provider health (always HTTP 200). /ready is the pass/fail probe."""
    return await provider.details()


@router.post("/generate", response_model=GenerateResponse)
async def generate(req: GenerateRequest, provider: LLMProvider = Depends(get_provider)):
    result = await provider.generate(req)
    LLM_TOKENS.labels(provider.name, "prompt").inc(result.usage.prompt_tokens)
    LLM_TOKENS.labels(provider.name, "completion").inc(result.usage.completion_tokens)
    return result


@router.post("/generate/stream")
async def generate_stream(req: GenerateRequest, provider: LLMProvider = Depends(get_provider)):
    """Server-Sent Events: `data: {"token": "..."}` per chunk, then `data: [DONE]`.
    The first chunk is awaited before responding so connection/model errors return a
    proper HTTP error status instead of a broken 200 stream."""
    it = provider.stream(req).__aiter__()
    try:
        first = await it.__anext__()
    except StopAsyncIteration:
        first = None
    except BaseException:
        await it.aclose()
        raise

    async def events():
        try:
            if first is not None:
                yield _sse({"token": first})
            async for piece in it:
                yield _sse({"token": piece})
        except AppError as exc:  # error after the stream started: report in-band
            yield _sse({"error": {"code": exc.code, "message": exc.message}})
        except Exception:
            logger.exception("Streaming failed")
            yield _sse({"error": {"code": "internal_error", "message": "Streaming failed"}})
        finally:
            await it.aclose()
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/embed", response_model=EmbedResponse)
async def embed(req: EmbedRequest, provider: LLMProvider = Depends(get_provider)):
    result = await provider.embed(req.texts, req.input_type)
    LLM_EMBEDDINGS.labels(provider.name).inc(len(req.texts))
    return result


app.include_router(router)
