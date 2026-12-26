"""FastAPI application factory and error handling for Hack the Flame 2.0."""

from __future__ import annotations

import logging
import platform
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api.routes import find, inspect, open as open_route
from app.api.schemas import ErrorDetail, ErrorResponse, HealthResponse
from app.config import Settings, get_settings
from app.utils.logging import configure_logging


def _format_validation_errors(exc: RequestValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(item) for item in err.get("loc", ()) if item != "body")
        msg = err.get("msg", "Invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "Invalid request payload."


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or get_settings()
    logger = configure_logging(log_level=cfg.log_level, log_dir=cfg.resolved_log_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        cfg.ensure_directories()
        logger.info(
            "Starting %s v%s | contract=%s | env=%s | bind=%s:%d",
            cfg.app_name,
            __version__,
            cfg.contract_version,
            cfg.app_env,
            cfg.host,
            cfg.port,
        )
        yield
        logger.info("Shutting down %s", cfg.app_name)

    app = FastAPI(
        title=cfg.app_name,
        version=__version__,
        description="Cross-platform AI-agent search engine implementing the agent-search/1 contract.",
        redirect_slashes=False,  # Benchmark rejects any 3xx redirect
        lifespan=lifespan,
    )
    app.state.settings = cfg

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Never echo raw request bodies back (they may contain optional `account` credentials).
        message = _format_validation_errors(exc)
        logger.warning("Request validation failed: %s", message)
        body = ErrorResponse(error=ErrorDetail(code="unsupported", message=message))
        return JSONResponse(status_code=400, content=body.model_dump())

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "unsupported" if exc.status_code in {400, 405, 501} else "internal"
        detail = exc.detail if isinstance(exc.detail, str) else f"HTTP {exc.status_code}"
        body = ErrorResponse(error=ErrorDetail(code=code, message=detail))
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger("flame.errors").exception("Unhandled server error: %s", type(exc).__name__)
        body = ErrorResponse(error=ErrorDetail(code="internal", message="Internal server error."))
        return JSONResponse(status_code=500, content=body.model_dump())

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    async def health_check() -> HealthResponse:
        return HealthResponse(
            status="ok",
            app_name=cfg.app_name,
            version=__version__,
            contract=cfg.contract_version,
            environment=cfg.app_env,
            platform=f"{platform.system()} {platform.release()} ({platform.machine()})",
            python_version=sys.version.split()[0],
            timestamp=datetime.now(timezone.utc).isoformat(),
            endpoints={
                "/health": "ready",
                "/find": "not_implemented_milestone_1",
                "/inspect": "not_implemented_milestone_1",
                "/open": "not_implemented_milestone_1",
            },
        )

    app.include_router(find.router)
    app.include_router(inspect.router)
    app.include_router(open_route.router)

    return app


app = create_app()
