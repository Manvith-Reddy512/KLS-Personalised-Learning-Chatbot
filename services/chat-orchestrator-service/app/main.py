import logging
from contextlib import asynccontextmanager
from functools import partial

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Request
from fastapi.responses import JSONResponse
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.clients import ContextClient, DocumentClient, LLMClient, RetrievalClient, UserClient
from app.config import get_chat_settings
from app.dynamo_repository import DynamoChatRepository
from app.rag import RagPipeline
from app.repository import MongoChatRepository
from app.routers import chat, conversations, system
from shared.common.app_factory import create_app
from shared.common.checks import http_check
from shared.common.config import get_settings
from shared.common.dynamo import DynamoTable
from shared.common.internal import internal_key
from shared.common.validation import install_validation_handler

logger = logging.getLogger("chat")
settings = get_settings()
_mongo_client: AsyncMongoClient | None = None


async def _db_ready() -> bool:
    repo = getattr(app.state, "repo", None)
    try:
        return bool(repo) and await repo.ping()
    except Exception:
        return False


@asynccontextmanager
async def lifespan(app_):
    global _mongo_client
    cfg = get_chat_settings()
    internal_key()  # fail fast if production has no INTERNAL_API_KEY
    if settings.db_backend == "mongo":
        _mongo_client = AsyncMongoClient(settings.mongo_uri, tz_aware=True, serverSelectionTimeoutMS=3000)
        app_.state.repo = MongoChatRepository(_mongo_client[settings.mongo_db]["conversations"],
                                              _mongo_client[settings.mongo_db]["messages"], _mongo_client)
    else:
        table = DynamoTable(settings, f"{settings.dynamodb_table_prefix}conversations")
        app_.state.repo = DynamoChatRepository(table)
    app_.state.users = UserClient(settings.user_service_url, cfg.service_call_timeout)
    app_.state.documents = DocumentClient(settings.document_service_url, cfg.service_call_timeout)
    app_.state.llm = LLMClient(settings.llm_service_url, settings.llm_timeout_seconds)
    app_.state.rag = RagPipeline(
        RetrievalClient(settings.retrieval_service_url, cfg.retrieval_timeout),
        ContextClient(settings.context_builder_service_url, cfg.service_call_timeout),
        app_.state.llm, cfg)
    try:
        await app_.state.repo.ensure_indexes()
    except Exception:
        logger.warning("Could not create indexes/table at startup; will retry on first write")
    yield
    if _mongo_client is not None:
        await _mongo_client.close()


_db_check_name = "mongo" if settings.db_backend == "mongo" else "dynamodb"
app = create_app(
    settings,
    readiness_checks={
        _db_check_name: _db_ready,
        "llm_service": partial(http_check, f"{settings.llm_service_url}/health"),
        "retrieval_service": partial(http_check, f"{settings.retrieval_service_url}/health"),
        "context_builder_service": partial(http_check, f"{settings.context_builder_service_url}/health"),
    },
    lifespan=lifespan,
)
app.title = "KLS Chat Orchestrator"
app.description = ("Routes general educational questions directly to the LLM and document-specific questions through "
                   "retrieval → context building → LLM, with source citations for RAG answers and stored conversation "
                   "history. Authenticate with the bearer token from user-service.")
install_validation_handler(app)


@app.exception_handler(PyMongoError)
async def mongo_error_handler(_: Request, exc: PyMongoError):
    logger.error("Database error: %s", exc.__class__.__name__)
    return JSONResponse(status_code=503, content={"error": {"code": "database_unavailable",
                                                            "message": "Database is temporarily unavailable"}})


@app.exception_handler(ClientError)
@app.exception_handler(BotoCoreError)
async def dynamo_error_handler(_: Request, exc: Exception):
    logger.error("DynamoDB error: %s", exc.__class__.__name__)
    return JSONResponse(status_code=503, content={"error": {"code": "database_unavailable",
                                                            "message": "Database is temporarily unavailable"}})


app.include_router(system.router)
app.include_router(chat.router)
app.include_router(conversations.router)
