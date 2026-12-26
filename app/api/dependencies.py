"""FastAPI dependency providers for injecting services into routes."""

from __future__ import annotations

from fastapi import Request

from app.config import Settings
from app.services.find_service import FindService
from app.services.inspect_service import InspectService
from app.services.open_service import OpenService


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_find_service(request: Request) -> FindService:
    settings: Settings = request.app.state.settings
    return FindService(max_results=settings.max_find_results)


def get_inspect_service(request: Request) -> InspectService:
    settings: Settings = request.app.state.settings
    return InspectService(max_slices=settings.max_outline_slices)


def get_open_service() -> OpenService:
    return OpenService()
