import logging
from contextlib import asynccontextmanager
from functools import partial

from app.api import router
from app.config import get_embedding_settings
from app.embedder import Embedder
from app.vector_store import QdrantVectorStore
from shared.common.app_factory import create_app
from shared.common.checks import http_check
from shared.common.config import get_settings
from shared.common.http import ServiceClient
from shared.common.internal import internal_key
from shared.common.validation import install_validation_handler

logger = logging.getLogger("embedding")
settings = get_settings()


class _LLMClient:
    """llm-service is internal-only here: plain ServiceClient (no auth header needed today)."""

    def __init__(self, timeout: float):
        self._c = ServiceClient("llm-service", settings.llm_service_url, timeout)

    async def post(self, path, **kwargs):
        return await self._c.post(path, **kwargs)


@asynccontextmanager
async def lifespan(app_):
    cfg = get_embedding_settings()
    internal_key()  # fail fast if production has no INTERNAL_API_KEY
    store = QdrantVectorStore(settings.qdrant_url, settings.qdrant_collection, cfg.embedding_dimensions, cfg.qdrant_timeout)
    app_.state.store = store
    app_.state.embedder = Embedder(_LLMClient(cfg.llm_timeout), cfg.embedding_dimensions, cfg.embed_batch_size)
    try:
        await store.ensure_collection()
    except Exception as exc:
        logger.warning("Collection not prepared at startup (%s); will retry on first write", getattr(exc, "message", exc))
    yield
    await store.aclose()


app = create_app(
    settings,
    readiness_checks={
        "qdrant": partial(http_check, f"{settings.qdrant_url}/healthz"),
        "llm_service": partial(http_check, f"{settings.llm_service_url}/health"),
    },
    lifespan=lifespan,
)
app.title = "KLS Embedding Service"
app.description = ("Generates configured-dimension embeddings through llm-service and stores/deletes "
                   "document chunk vectors in Qdrant. Internal service: all /api/v1 routes need X-Internal-Key.")
install_validation_handler(app)
app.include_router(router)
