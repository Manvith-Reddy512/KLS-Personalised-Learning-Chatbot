import logging
from contextlib import asynccontextmanager
from functools import partial

from app.api import router
from app.clients import QueryEmbedder
from app.config import get_retrieval_settings
from app.searcher import QdrantSearcher
from shared.common.app_factory import create_app
from shared.common.checks import http_check
from shared.common.config import get_settings
from shared.common.internal import internal_key
from shared.common.validation import install_validation_handler

logger = logging.getLogger("retrieval")
settings = get_settings()


@asynccontextmanager
async def lifespan(app_):
    cfg = get_retrieval_settings()
    internal_key()  # fail fast if production has no INTERNAL_API_KEY
    app_.state.searcher = QdrantSearcher(settings.qdrant_url, settings.qdrant_collection, cfg.qdrant_timeout)
    app_.state.embedder = QueryEmbedder(settings.embedding_service_url, cfg.embedding_timeout)
    yield
    await app_.state.searcher.aclose()


app = create_app(
    settings,
    readiness_checks={
        "qdrant": partial(http_check, f"{settings.qdrant_url}/healthz"),
        "embedding_service": partial(http_check, f"{settings.embedding_service_url}/health"),
    },
    lifespan=lifespan,
)
app.title = "KLS Retrieval Service"
app.description = ("Semantic search over document chunks stored in Qdrant, always scoped to one user. "
                   "Internal service: /api/v1 routes need X-Internal-Key.")
install_validation_handler(app)
app.include_router(router)
