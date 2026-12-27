"""FastAPI application factory, middleware, and error handling for Hack the Flame 2.0."""

from __future__ import annotations

import logging
import platform
import re
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api.dependencies import has_fallback_search_provider
from app.api.routes import find, inspect, open as open_route
from app.api.schemas import ErrorDetail, ErrorResponse, HealthResponse
from app.config import Settings, get_settings
from app.services.exceptions import ServiceError
from app.utils.evidence_tracer import reset_trace_context, set_trace_context
from app.utils.logging import configure_logging

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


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
    request_logger = logging.getLogger("flame.http")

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
        if cfg.app_env != "test":
            if not cfg.sec_user_agent_contact:
                logger.warning(
                    "SEC_USER_AGENT_CONTACT is not configured; sec.gov EDGAR requests may return HTTP 403."
                )
            if not cfg.playwright_enabled:
                logger.info(
                    "PLAYWRIGHT_ENABLED=false; client-side JavaScript pages will return static HTML warnings."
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

    @app.middleware("http")
    async def log_requests(request: Request, call_next) -> Response:  # type: ignore[no-untyped-def]
        incoming_id = request.headers.get("X-Request-ID", "")
        request_id = incoming_id if _SAFE_REQUEST_ID_RE.match(incoming_id) else uuid.uuid4().hex[:12]
        request.state.request_id = request_id
        trace_tokens = set_trace_context(request_id, enabled=cfg.enable_evidence_tracing)
        started = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000.0
            request_logger.error(
                "request_id=%s method=%s path=%s status=500 duration_ms=%.2f",
                request_id,
                request.method,
                request.url.path,
                duration_ms,
            )
            reset_trace_context(trace_tokens)
            raise

        reset_trace_context(trace_tokens)

        duration_ms = (time.perf_counter() - started) * 1000.0
        response.headers["X-Request-ID"] = request_id
        request_logger.info(
            "request_id=%s method=%s path=%s status=%d duration_ms=%.2f",
            request_id,
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

    @app.exception_handler(ServiceError)
    async def handle_service_error(_request: Request, exc: ServiceError) -> JSONResponse:
        body = ErrorResponse(error=ErrorDetail(code=exc.code, message=exc.message))
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Never echo raw request bodies back (they may contain optional `account` credentials).
        message = _format_validation_errors(exc)
        logger.warning("Request validation failed: %s", message)
        body = ErrorResponse(error=ErrorDetail(code="unsupported", message=message))
        return JSONResponse(status_code=400, content=body.model_dump())

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = (
            "not_found"
            if exc.status_code == 404
            else "unsupported"
            if exc.status_code in {400, 405, 501}
            else "internal"
        )
        detail = exc.detail if isinstance(exc.detail, str) else f"HTTP {exc.status_code}"
        body = ErrorResponse(error=ErrorDetail(code=code, message=detail))
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger("flame.errors").exception("Unhandled server error: %s", type(exc).__name__)
        body = ErrorResponse(error=ErrorDetail(code="internal", message="Internal server error."))
        return JSONResponse(status_code=500, content=body.model_dump())

    @app.get("/", tags=["system"])
    async def root() -> dict[str, object]:
        return {
            "project": "Hack the Flame 2.0 - AI Agent Search Engine",
            "status": "running",
            "message": "Search engine API is operational",
            "endpoints": {
                "health": "/health",
                "documentation": "/docs",
                "find": "POST /find",
                "inspect": "POST /inspect",
                "open": "POST /open",
            },
        }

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
                "/find": (
                    "ready_fallback_configured"
                    if has_fallback_search_provider(cfg)
                    else "ready_requires_source_or_provider"
                ),
                "/inspect": "ready",
                "/open": "ready",
            },
        )

    app.include_router(find.router)
    app.include_router(inspect.router)
    app.include_router(open_route.router)

    return app


app = create_app()
