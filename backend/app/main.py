from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from time import monotonic
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.api import router
from backend.app.api.knowledge import router as knowledge_router
from backend.app.api.phases import router as phases_router
from backend.app.api.registry import router as registry_router
from backend.app.api.streaming import router as streaming_router
from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging, get_logger
from backend.app.core.observability import configure_observability, sanitize_error
from backend.app.database.session import engine

settings = get_settings()
configure_logging(settings.log_level)
configure_observability(settings.observability_mode)
logger = get_logger(component="api")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await engine.dispose()


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(router)
app.include_router(knowledge_router)
app.include_router(phases_router)
app.include_router(registry_router)
app.include_router(streaming_router)


@app.middleware("http")
async def correlation_id_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = request.headers.get("x-request-id", "")
    if (
        not request_id
        or len(request_id) > 128
        or not all(character.isalnum() or character in "._-" for character in request_id)
    ):
        request_id = uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    request.state.request_id = request_id
    started_at = monotonic()
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error(
            "request_failed",
            method=request.method,
            path=request.url.path,
            duration=max(0.0, monotonic() - started_at),
            error=sanitize_error(exc),
        )
        raise
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "request_completed",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        duration=max(0.0, monotonic() - started_at),
    )
    structlog.contextvars.clear_contextvars()
    return response


@app.get("/health")
async def health() -> JSONResponse:
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.error("health_check_failed", dependency="postgres")
        return JSONResponse(status_code=503, content={"status": "unhealthy"})
    return JSONResponse(content={"status": "healthy"})
