"""One factory so all 8 services share logging, errors, health, readiness, metrics."""
import asyncio
import logging
import uuid
from typing import Awaitable, Callable, Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator

from shared.common.config import Settings
from shared.common.errors import AppError

Check = Callable[[], Awaitable[bool]]
logger = logging.getLogger("app")


def create_app(
    settings: Settings,
    readiness_checks: Optional[dict[str, Check]] = None,
    lifespan=None,
) -> FastAPI:
    logging.basicConfig(
        level=settings.log_level.upper(),
        format=f"%(asctime)s %(levelname)s [{settings.service_name}] %(message)s",
    )
    app = FastAPI(title=settings.service_name, version=settings.version, lifespan=lifespan)
    checks = readiness_checks or {}

    # Dev CORS; restrict origins in Kubernetes/production.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("x-request-id", str(uuid.uuid4()))
        response = await call_next(request)
        response.headers["x-request-id"] = rid
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code, "message": exc.message}})

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"error": {"code": "internal_error", "message": "Internal server error"}})

    @app.get("/health", tags=["ops"])
    async def health():
        """Liveness: process is up. Never checks dependencies."""
        return {"status": "ok", "service": settings.service_name, "version": settings.version}

    @app.get("/ready", tags=["ops"])
    async def ready():
        """Readiness: dependencies reachable. 503 if any check fails."""
        names = list(checks)
        results = await asyncio.gather(*(checks[n]() for n in names)) if names else []
        detail = dict(zip(names, results))
        ok = all(detail.values())
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"status": "ready" if ok else "degraded", "service": settings.service_name, "checks": detail},
        )

    Instrumentator(excluded_handlers=["/metrics", "/health", "/ready"]).instrument(app).expose(
        app, include_in_schema=False
    )
    return app
