"""POST /inspect route delegating to InspectService."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_inspect_service
from app.api.schemas import ErrorResponse, InspectRequest, InspectResponse
from app.services.inspect_service import InspectService

router = APIRouter(tags=["agent-search"])


@router.post(
    "/inspect",
    response_model=InspectResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid request payload."},
        403: {"model": ErrorResponse, "description": "Source blocked or restricted."},
        500: {"model": ErrorResponse, "description": "Internal or size-limit error."},
        501: {"model": ErrorResponse, "description": "Not yet implemented (Phase 2 placeholder)."},
    },
    summary="List addressable sections, tables, or charts from a page (agent-search/1)",
    description=(
        "Validates an `agent-search/1` inspection request and delegates to `InspectService`. "
        "Returns up to 200 compact slices and warnings without dumping full page text "
        "(max 64 KiB). Currently returns HTTP 501 `unsupported` until fetching and slicing "
        "are connected."
    ),
)
async def inspect_page(
    payload: InspectRequest,
    service: InspectService = Depends(get_inspect_service),
) -> InspectResponse:
    """Delegate `/inspect` to the configured `InspectService`."""
    return await service.inspect(payload)
