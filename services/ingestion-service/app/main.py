import asyncio
import logging
from contextlib import asynccontextmanager

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Request
from fastapi.responses import JSONResponse
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError
from redis.asyncio import Redis

from app.api import router
from app.clients import DocumentClient, EmbeddingClient
from app.config import get_ingestion_settings
from app.dynamo_repository import DynamoJobRepository
from app.pipeline import IngestionPipeline, Worker
from app.queue import RedisJobQueue
from app.repository import MongoJobRepository
from shared.common.app_factory import create_app
from shared.common.config import get_settings
from shared.common.dynamo import DynamoTable
from shared.common.internal import internal_key
from shared.common.storage import S3ObjectStorage
from shared.common.validation import install_validation_handler

logger = logging.getLogger("ingestion")
settings = get_settings()
_mongo_client: AsyncMongoClient | None = None


async def _db_ready() -> bool:
    repo = getattr(app.state, "repo", None)
    try:
        return bool(repo) and await repo.ping()
    except Exception:
        return False


async def _redis_ready() -> bool:
    queue = getattr(app.state, "queue", None)
    return bool(queue) and await queue.ping()


async def _storage_ready() -> bool:
    storage = getattr(app.state, "storage", None)
    return bool(storage) and await storage.ping()


async def _worker_ready() -> bool:
    task = getattr(app.state, "worker_task", None)
    return task is not None and not task.done()


@asynccontextmanager
async def lifespan(app_):
    global _mongo_client
    cfg = get_ingestion_settings()
    internal_key()  # fail fast if production has no INTERNAL_API_KEY
    redis = Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=3)
    if settings.db_backend == "mongo":
        _mongo_client = AsyncMongoClient(settings.mongo_uri, tz_aware=True, serverSelectionTimeoutMS=3000)
        app_.state.repo = MongoJobRepository(_mongo_client[settings.mongo_db]["ingestion_jobs"], _mongo_client)
    else:
        table = DynamoTable(settings, f"{settings.dynamodb_table_prefix}ingestion-jobs")
        app_.state.repo = DynamoJobRepository(table)
    app_.state.queue = RedisJobQueue(redis, cfg.queue_name)
    app_.state.storage = S3ObjectStorage(settings)
    pipeline = IngestionPipeline(
        app_.state.repo, app_.state.storage,
        DocumentClient(settings.document_service_url, cfg.service_call_timeout),
        EmbeddingClient(settings.embedding_service_url, cfg.embedding_timeout), cfg)
    try:
        await app_.state.repo.ensure_indexes()
    except Exception:
        logger.warning("Could not create indexes/table at startup; will retry on first write")
    app_.state.worker_task = asyncio.create_task(Worker(app_.state.repo, app_.state.queue, pipeline).run())
    yield
    app_.state.worker_task.cancel()
    await asyncio.gather(app_.state.worker_task, return_exceptions=True)
    await app_.state.queue.aclose()
    if _mongo_client is not None:
        await _mongo_client.close()


_db_check_name = "mongo" if settings.db_backend == "mongo" else "dynamodb"
app = create_app(
    settings,
    readiness_checks={_db_check_name: _db_ready, "redis": _redis_ready, "object_storage": _storage_ready,
                      "worker": _worker_ready},
    lifespan=lifespan,
)
app.title = "KLS Ingestion Service"
app.description = ("Extracts text (PDF, DOCX, PPTX, TXT) and OCRs PNG/JPEG images, then splits it into overlapping chunks, has embedding-service "
                   "vectorise them, and reports progress to document-service. Internal service: all /api/v1 routes "
                   "need X-Internal-Key.")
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


app.include_router(router)
