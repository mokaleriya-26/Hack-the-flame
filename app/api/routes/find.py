"""POST /find route delegating to FindService."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_find_service
from app.api.schemas import ErrorResponse, FindRequest, FindResponse
from app.services.find_service import FindService

router = APIRouter(tags=["agent-search"])


@router.post(
    "/find",
    response_model=FindResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid request payload."},
        500: {"model": ErrorResponse, "description": "Internal or size-limit error."},
        501: {"model": ErrorResponse, "description": "No search provider configured (supply source.search_url or env fallback)."},
    },
    summary="Discover and rank relevant web sources (agent-search/1)",
    description=(
        "Validates an `agent-search/1` discovery request and delegates to `FindService`. "
        "Returns up to 10 ranked HTTP(S) results (max 64 KiB) using BM25, role-aware expansion, "
        "trust/authority scoring, freshness checks, and spam filtering."
    ),
)
async def find_sources(
    payload: FindRequest,
    service: FindService = Depends(get_find_service),
) -> FindResponse:
    """Delegate `/find` to the configured `FindService`."""
    return await service.find(payload)
