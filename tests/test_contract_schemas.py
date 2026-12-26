"""Tests for official agent-search/1 Pydantic schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.schemas import (
    AccountCredentials,
    FindRequest,
    FindResponse,
    FindResult,
    FreshnessFilter,
    InspectRequest,
    InspectResponse,
    OpenRequest,
    OpenResponse,
    SliceSummary,
    WarningItem,
)


def test_find_request_accepts_official_example() -> None:
    req = FindRequest(
        contract="agent-search/1",
        query="Pine Harbor ferry weekend schedule",
        role=None,
        freshness=None,
    )
    assert req.query == "Pine Harbor ferry weekend schedule"
    assert req.source is None
    assert req.account is None


def test_find_request_accepts_freshness_source_and_account() -> None:
    req = FindRequest(
        contract="agent-search/1",
        query="Cloudflare Workers paid plan",
        role="security",
        freshness=FreshnessFilter(max_age_days=30),
        source={"search_url": "https://site-abc.sites.hack.produck.dev/search"},
        account=AccountCredentials(
            username="alice",
            password="secret-password",
            login_url="https://site-abc.sites.hack.produck.dev/login",
            cookie="sid=xyz",
        ),
    )
    assert req.freshness is not None and req.freshness.max_age_days == 30
    assert "secret-password" not in repr(req)
    assert "sid=xyz" not in repr(req)


def test_find_request_rejects_wrong_contract_and_bad_freshness() -> None:
    with pytest.raises(ValidationError):
        FindRequest(contract="wrong/1", query="hello")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        FreshnessFilter(max_age_days=0)


def test_find_response_enforces_constraints() -> None:
    result = FindResult(
        url="https://example.org/ferry",
        title="Pine Harbor ferry timetable",
        date="2026-12-01",
        trust=0.9,
        why="Lists weekend departures.",
    )
    resp = FindResponse(results=[result])
    assert len(resp.results) == 1

    with pytest.raises(ValidationError):
        FindResult(url="ftp://example.org/file", title="Bad", date=None, trust=0.5, why="No.")

    with pytest.raises(ValidationError):
        FindResult(url="https://example.org", title="Bad date", date="12/01/2026", trust=0.5, why="No.")

    with pytest.raises(ValidationError):
        FindResult(url="https://example.org", title="Impossible date", date="2026-02-30", trust=0.5, why="No.")

    with pytest.raises(ValidationError):
        FindResult(url="https://example.org", title="Bad trust", date=None, trust=1.5, why="No.")

    with pytest.raises(ValidationError):
        FindResult(url="https://example.org", title="Too long why", date=None, trust=0.5, why="x" * 301)

    with pytest.raises(ValidationError):
        FindResponse(results=[result] * 11)


def test_inspect_and_open_schemas() -> None:
    inspect_req = InspectRequest(
        contract="agent-search/1",
        url="https://example.org/ferry",
        query="weekend schedule",
    )
    assert inspect_req.url == "https://example.org/ferry"

    inspect_resp = InspectResponse(
        outline=[SliceSummary(slice_id="weekends", kind="table", title="Weekend departures", tokens=12)],
        warnings=[WarningItem(code="partial", detail="Dynamic section omitted.")],
    )
    assert inspect_resp.outline[0].kind == "table"

    open_req = OpenRequest(
        contract="agent-search/1",
        url="https://example.org/ferry",
        slice_id="weekends",
    )
    assert open_req.slice_id == "weekends"

    open_resp = OpenResponse(
        slice_id="weekends",
        kind="table",
        content="Sat/Sun: 09:00, 14:00.",
        date=None,
        warnings=[],
    )
    assert open_resp.content == "Sat/Sun: 09:00, 14:00."
