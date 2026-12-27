import logging
from contextlib import asynccontextmanager

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.config import get_user_settings
from app.dynamo_repository import DynamoUserRepository
from app.repository import MongoUserRepository
from app.routers import auth, users
from shared.common.app_factory import create_app
from shared.common.config import get_settings
from shared.common.dynamo import DynamoTable

logger = logging.getLogger("user")
settings = get_settings()
_mongo_client: AsyncMongoClient | None = None


async def _db_ready() -> bool:
    repo = getattr(app.state, "repo", None)
    if repo is None:
        return False
    try:
        return await repo.ping()
    except Exception:
        return False


@asynccontextmanager
async def lifespan(app_):
    global _mongo_client
    cfg = get_user_settings()
    if cfg.auth_provider == "local":
        cfg.signing_key  # fail fast if production has no JWT_SECRET
    else:
        if not cfg.cognito_user_pool_id or not cfg.cognito_app_client_id:
            raise RuntimeError("COGNITO_USER_POOL_ID and COGNITO_APP_CLIENT_ID must be set when AUTH_PROVIDER=cognito")
    if settings.db_backend == "mongo":
        _mongo_client = AsyncMongoClient(settings.mongo_uri, tz_aware=True, serverSelectionTimeoutMS=3000)
        app_.state.repo = MongoUserRepository(_mongo_client[settings.mongo_db]["users"], _mongo_client)
    else:
        table = DynamoTable(settings, f"{settings.dynamodb_table_prefix}users")
        app_.state.repo = DynamoUserRepository(table)
    try:
        await app_.state.repo.ensure_indexes()
    except Exception:
        logger.warning("Could not create indexes/table at startup; will retry on first write")
    yield
    if _mongo_client is not None:
        await _mongo_client.close()


_db_check_name = "mongo" if settings.db_backend == "mongo" else "dynamodb"
app = create_app(settings, readiness_checks={_db_check_name: _db_ready}, lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError):
    """Same {"error": {...}} envelope as every other error; never echoes submitted values."""
    details = [
        {"field": ".".join(str(p) for p in e["loc"][1:]) or None, "message": e["msg"].removeprefix("Value error, ")}
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "validation_error", "message": "Request validation failed", "details": details}},
    )


@app.exception_handler(PyMongoError)
async def mongo_error_handler(_: Request, exc: PyMongoError):
    logger.error("Database error: %s", exc.__class__.__name__)
    return JSONResponse(
        status_code=503,
        content={"error": {"code": "database_unavailable", "message": "Database is temporarily unavailable"}},
    )


@app.exception_handler(ClientError)
@app.exception_handler(BotoCoreError)
async def dynamo_error_handler(_: Request, exc: Exception):
    logger.error("DynamoDB error: %s", exc.__class__.__name__)
    return JSONResponse(
        status_code=503,
        content={"error": {"code": "database_unavailable", "message": "Database is temporarily unavailable"}},
    )


app.include_router(auth.router)
app.include_router(users.router)
