"""POST /open route (Milestone 1 contract shell)."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api.schemas import ErrorDetail, ErrorResponse, OpenRequest, OpenResponse

router = APIRouter(tags=["agent-search"])
logger = logging.getLogger("flame.routes.open")


@router.post(
    "/open",
    response_model=OpenResponse,
    responses={
        400: {"model": ErrorResponse},
        501: {"model": ErrorResponse},
    },
    summary="Return the content of a requested slice (agent-search/1)",
)
async def open_slice(payload: OpenRequest) -> JSONResponse:
    """Validate an agent-search/1 `/open` request.

    Milestone 1 validates the contract and explicitly reports `unsupported`
    until slice extraction and evidence checks are implemented in Milestone 4.
    """
    logger.info(
        "POST /open validated | url=%s | slice_id=%s | has_account=%s",
        payload.url,
        payload.slice_id,
        payload.account is not None,
    )
    error = ErrorResponse(
        error=ErrorDetail(
            code="unsupported",
            message="/open is not implemented yet (Milestone 1 foundation).",
        )
    )
    return JSONResponse(status_code=501, content=error.model_dump())
