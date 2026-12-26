"""Domain exceptions mapped cleanly to official `agent-search/1` error responses."""

from __future__ import annotations

from app.api.schemas import ErrorCode


class ServiceError(Exception):
    """Structured error raised by services and rendered by FastAPI handlers."""

    def __init__(self, code: ErrorCode, message: str, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class NotImplementedServiceError(ServiceError):
    """Raised when an endpoint pipeline belongs to a future phase."""

    def __init__(self, message: str) -> None:
        super().__init__(code="unsupported", message=message, status_code=501)


class SliceNotFoundError(ServiceError):
    """Raised when `/open` requests a slice ID absent from the page."""

    def __init__(self, slice_id: str) -> None:
        super().__init__(
            code="not_found",
            message=f"No such slice: {slice_id}",
            status_code=404,
        )


class BlockedSourceError(ServiceError):
    """Raised when a target source cannot be accessed (e.g., login/policy block)."""

    def __init__(self, message: str) -> None:
        super().__init__(code="blocked", message=message, status_code=403)
