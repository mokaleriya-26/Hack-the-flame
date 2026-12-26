"""POST /inspect route (Milestone 1 contract shell)."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api.schemas import ErrorDetail, ErrorResponse, InspectRequest, InspectResponse

router = APIRouter(tags=["agent-search"])
logger = logging.getLogger("flame.routes.inspect")


@router.post(
    "/inspect",
    response_model=InspectResponse,
    responses={
        400: {"model": ErrorResponse},
        501: {"model": ErrorResponse},
    },
    summary="List addressable sections, tables, or charts from a page (agent-search/1)",
)
async def inspect_page(payload: InspectRequest) -> JSONResponse:
    """Validate an agent-search/1 `/inspect` request.

    Milestone 1 validates the contract and explicitly reports `unsupported`
    until webpage fetching and slicing are implemented in Milestone 3.
    """
    logger.info(
        "POST /inspect validated | url=%s | query_len=%d | has_account=%s",
        payload.url,
        len(payload.query),
        payload.account is not None,
    )
    error = ErrorResponse(
        error=ErrorDetail(
            code="unsupported",
            message="/inspect is not implemented yet (Milestone 1 foundation).",
        )
    )
    return JSONResponse(status_code=501, content=error.model_dump())
