import logging
from contextlib import asynccontextmanager

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Request
from fastapi.responses import JSONResponse
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.clients import EmbeddingClient, IngestionClient, UserClient
from app.config import get_document_settings
from app.dynamo_repository import DynamoDocumentRepository
from app.repository import MongoDocumentRepository
from app.routers import documents, internal
from shared.common.app_factory import create_app
from shared.common.config import get_settings
from shared.common.dynamo import DynamoTable
from shared.common.storage import S3ObjectStorage
from shared.common.validation import install_validation_handler

logger = logging.getLogger("document")
settings = get_settings()
_mongo_client: AsyncMongoClient | None = None


async def _db_ready() -> bool:
    repo = getattr(app.state, "repo", None)
    try:
        return bool(repo) and await repo.ping()
    except Exception:
        return False


async def _storage_ready() -> bool:
    storage = getattr(app.state, "storage", None)
    return bool(storage) and await storage.ping()


@asynccontextmanager
async def lifespan(app_):
    global _mongo_client
    cfg = get_document_settings()
    if settings.db_backend == "mongo":
        _mongo_client = AsyncMongoClient(settings.mongo_uri, tz_aware=True, serverSelectionTimeoutMS=3000)
        app_.state.repo = MongoDocumentRepository(_mongo_client[settings.mongo_db]["documents"], _mongo_client)
    else:
        table = DynamoTable(settings, f"{settings.dynamodb_table_prefix}documents")
        app_.state.repo = DynamoDocumentRepository(table)
    app_.state.storage = S3ObjectStorage(settings)
    t = cfg.service_call_timeout
    app_.state.users = UserClient(settings.user_service_url, t)
    app_.state.ingestion = IngestionClient(settings.ingestion_service_url, t)
    app_.state.embedding = EmbeddingClient(settings.embedding_service_url, t)
    try:
        await app_.state.repo.ensure_indexes()
    except Exception:
        logger.warning("Could not create indexes/table at startup; will retry on first write")
    try:
        await app_.state.storage.ensure_bucket()
    except Exception:
        logger.warning("Object storage not ready at startup; /ready will report it")
    yield
    if _mongo_client is not None:
        await _mongo_client.close()


_db_check_name = "mongo" if settings.db_backend == "mongo" else "dynamodb"
app = create_app(
    settings,
    readiness_checks={_db_check_name: _db_ready, "object_storage": _storage_ready},
    lifespan=lifespan,
)
app.title = "KLS Document Service"
app.description = ("Upload, list, update, download and delete study documents. Files live in S3-compatible "
                   "storage (Silo), metadata in MongoDB. Authenticate with the bearer token from user-service.")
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


app.include_router(documents.router)
app.include_router(internal.router)
