"""POST /find route (Milestone 1 contract shell)."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api.schemas import ErrorDetail, ErrorResponse, FindRequest, FindResponse

router = APIRouter(tags=["agent-search"])
logger = logging.getLogger("flame.routes.find")


@router.post(
    "/find",
    response_model=FindResponse,
    responses={
        400: {"model": ErrorResponse},
        501: {"model": ErrorResponse},
    },
    summary="Discover and rank relevant web sources (agent-search/1)",
)
async def find_sources(payload: FindRequest) -> JSONResponse:
    """Validate an agent-search/1 `/find` request.

    Milestone 1 validates the contract and explicitly reports `unsupported`
    until the discovery and ranking pipeline is implemented in Milestone 2.
    """
    logger.info(
        "POST /find validated | query_len=%d | has_role=%s | has_freshness=%s | has_source=%s | has_account=%s",
        len(payload.query),
        payload.role is not None,
        payload.freshness is not None,
        payload.source is not None,
        payload.account is not None,
    )
    error = ErrorResponse(
        error=ErrorDetail(
            code="unsupported",
            message="/find is not implemented yet (Milestone 1 foundation).",
        )
    )
    return JSONResponse(status_code=501, content=error.model_dump())
