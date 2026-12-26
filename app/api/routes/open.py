"""POST /open route delegating to OpenService."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_open_service
from app.api.schemas import ErrorResponse, OpenRequest, OpenResponse
from app.services.open_service import OpenService

router = APIRouter(tags=["agent-search"])


@router.post(
    "/open",
    response_model=OpenResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid request payload."},
        403: {"model": ErrorResponse, "description": "Source blocked or restricted."},
        404: {"model": ErrorResponse, "description": "Requested slice ID not found."},
        500: {"model": ErrorResponse, "description": "Internal or size-limit error."},
        501: {"model": ErrorResponse, "description": "Not yet implemented (Phase 2 placeholder)."},
    },
    summary="Return the content of a requested slice (agent-search/1)",
    description=(
        "Validates an `agent-search/1` slice-retrieval request and delegates to `OpenService`. "
        "Returns only the requested slice content, date metadata, and warnings (max 256 KiB). "
        "Currently returns HTTP 501 `unsupported` until extraction is connected."
    ),
)
async def open_slice(
    payload: OpenRequest,
    service: OpenService = Depends(get_open_service),
) -> OpenResponse:
    """Delegate `/open` to the configured `OpenService`."""
    return await service.open_slice(payload)
