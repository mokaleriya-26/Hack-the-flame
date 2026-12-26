"""Official Hack the Flame 2.0 `agent-search/1` HTTP contract models.

Source: https://hack.produck.dev/flame/benchmark
"""

from __future__ import annotations

import re
from datetime import date as _date
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

CONTRACT_VERSION = "agent-search/1"

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SliceKind = Literal["section", "table", "chart"]
WarningCode = Literal["login_required", "not_found", "outdated", "injection", "partial", "other"]
ErrorCode = Literal["unsupported", "blocked", "not_found", "internal"]


def _validate_http_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL must be an absolute HTTP or HTTPS URL.")
    return value


def _validate_iso_date(value: str | None) -> str | None:
    if value is None:
        return None
    if not _ISO_DATE_RE.match(value):
        raise ValueError("Date must be in YYYY-MM-DD format or null.")
    try:
        _date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Date must be a valid YYYY-MM-DD calendar date.") from exc
    return value


class AccountCredentials(BaseModel):
    """Optional credentials supplied only for a designated benchmark test site.

    Must never be logged or persisted.
    """

    model_config = ConfigDict(extra="ignore")

    username: str = Field(..., repr=False)
    password: str = Field(..., repr=False)
    login_url: str = Field(..., repr=False)
    cookie: str = Field(..., repr=False)


class FreshnessFilter(BaseModel):
    """Maximum acceptable document age in days."""

    model_config = ConfigDict(extra="ignore")

    max_age_days: int = Field(..., gt=0)


class SourceHint(BaseModel):
    """Optional benchmark test-site search entry point."""

    model_config = ConfigDict(extra="ignore")

    search_url: str

    @field_validator("search_url")
    @classmethod
    def check_search_url(cls, value: str) -> str:
        return _validate_http_url(value)


class WarningItem(BaseModel):
    """Structured warning returned by /inspect and /open."""

    code: WarningCode
    detail: str = Field(..., max_length=300)


class ErrorDetail(BaseModel):
    """Official error payload details."""

    code: ErrorCode
    message: str


class ErrorResponse(BaseModel):
    """Official error envelope returned instead of a success reply."""

    error: ErrorDetail


def _validate_non_blank(value: str, field_name: str) -> str:
    if not value or not value.strip():
        raise ValueError(f"{field_name} must not be empty or whitespace-only.")
    return value


class FindRequest(BaseModel):
    """POST /find request body."""

    model_config = ConfigDict(extra="ignore")

    contract: Literal["agent-search/1"] = CONTRACT_VERSION
    query: str
    role: str | None = None
    freshness: FreshnessFilter | None = None
    source: SourceHint | None = None
    account: AccountCredentials | None = Field(default=None, repr=False)

    @field_validator("query")
    @classmethod
    def check_query(cls, value: str) -> str:
        return _validate_non_blank(value, "query")


class FindResult(BaseModel):
    """Single ranked search result item."""

    url: str
    title: str
    date: str | None = None
    trust: float = Field(..., ge=0.0, le=1.0)
    why: str = Field(..., max_length=300)

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        return _validate_http_url(value)

    @field_validator("date")
    @classmethod
    def check_date(cls, value: str | None) -> str | None:
        return _validate_iso_date(value)


class FindResponse(BaseModel):
    """POST /find success response body (up to 10 results, 64 KiB max)."""

    results: list[FindResult] = Field(..., max_length=10)


class InspectRequest(BaseModel):
    """POST /inspect request body."""

    model_config = ConfigDict(extra="ignore")

    contract: Literal["agent-search/1"] = CONTRACT_VERSION
    url: str
    query: str
    account: AccountCredentials | None = Field(default=None, repr=False)

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        return _validate_http_url(value)


class SliceSummary(BaseModel):
    """Addressable slice descriptor inside a page outline."""

    slice_id: str = Field(..., min_length=1, max_length=200)
    kind: SliceKind
    title: str
    tokens: int = Field(..., ge=0)


class InspectResponse(BaseModel):
    """POST /inspect success response body (up to 200 slices, 64 KiB max)."""

    outline: list[SliceSummary] = Field(..., max_length=200)
    warnings: list[WarningItem]


class OpenRequest(BaseModel):
    """POST /open request body."""

    model_config = ConfigDict(extra="ignore")

    contract: Literal["agent-search/1"] = CONTRACT_VERSION
    url: str
    slice_id: str = Field(..., min_length=1, max_length=200)
    account: AccountCredentials | None = Field(default=None, repr=False)

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        return _validate_http_url(value)

    @field_validator("slice_id")
    @classmethod
    def check_slice_id(cls, value: str) -> str:
        return _validate_non_blank(value, "slice_id")


class OpenResponse(BaseModel):
    """POST /open success response body (256 KiB max)."""

    slice_id: str = Field(..., min_length=1, max_length=200)
    kind: SliceKind
    content: str
    date: str | None = None
    warnings: list[WarningItem]

    @field_validator("date")
    @classmethod
    def check_date(cls, value: str | None) -> str | None:
        return _validate_iso_date(value)


class HealthResponse(BaseModel):
    """GET /health response for local verification and scripts."""

    status: Literal["ok"]
    app_name: str
    version: str
    contract: str
    environment: str
    platform: str
    python_version: str
    timestamp: str
    endpoints: dict[str, str]
