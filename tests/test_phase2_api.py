"""Phase 2 API, OpenAPI, validation, middleware, and mocked service tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_find_service, get_inspect_service, get_open_service
from app.api.schemas import (
    ExtractedContent,
    FindResponse,
    InspectResponse,
    OpenResponse,
    PageOutline,
    SliceSummary,
    WarningItem,
)
from app.config import Settings
from app.core.query_processor import BasicQueryProcessor, ProcessedQuery
from app.core.ranking_engine import RankedDocument
from app.core.search_engine import CandidateDocument
from app.core.webpage_fetcher import FetchedPage
from app.main import create_app
from app.services.find_service import FindService
from app.services.inspect_service import InspectService
from app.services.open_service import OpenService


class _FakeSearchEngine:
    async def search(self, processed_query: ProcessedQuery, source=None, account=None, limit: int = 20):  # type: ignore[no-untyped-def]
        return [
            CandidateDocument(
                url="https://example.org/ferry",
                title="Pine Harbor ferry timetable",
                snippet=f"Schedule for {processed_query.normalized_query}",
                published_date="2026-12-01",
                origin="mock",
            )
        ]


class _FakeRankingEngine:
    def rank(self, processed_query: ProcessedQuery, candidates: list[CandidateDocument], limit: int = 10):  # type: ignore[no-untyped-def]
        return [
            RankedDocument(
                url=c.url,
                title=c.title,
                date=c.published_date,
                trust=0.9,
                why=f"Matched query for role={processed_query.role or 'general'}.",
                score=1.0,
            )
            for c in candidates[:limit]
        ]


class _FakeFetcher:
    async def fetch(self, url: str, account=None, timeout_seconds: float | None = None) -> FetchedPage:  # type: ignore[no-untyped-def]
        return FetchedPage(
            url=url,
            final_url=url,
            status_code=200,
            content_type="text/html",
            body=b"<html><body><h1>Schedule</h1></body></html>",
        )


class _FakeExtractor:
    def build_outline(self, page: FetchedPage, query: str) -> PageOutline:
        return PageOutline(
            url=page.url,
            slices=[
                SliceSummary(
                    slice_id="weekends",
                    kind="table",
                    title="Weekend departures",
                    tokens=12,
                )
            ],
            warnings=[],
        )

    def extract_slice(self, page: FetchedPage, slice_id: str) -> ExtractedContent | None:
        if slice_id != "weekends":
            return None
        return ExtractedContent(
            slice_id="weekends",
            kind="table",
            content="Sat/Sun: 09:00, 14:00.",
            date="2026-12-01",
            warnings=[WarningItem(code="partial", detail="Mocked fixture slice.")],
        )


def test_docs_and_openapi_expose_required_endpoints(client: TestClient) -> None:
    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200
    assert "swagger" in docs_resp.text.lower()

    openapi_resp = client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    schema = openapi_resp.json()
    paths = schema["paths"]
    assert "get" in paths["/health"]
    assert "post" in paths["/find"]
    assert "post" in paths["/inspect"]
    assert "post" in paths["/open"]


@pytest.mark.parametrize(
    "payload",
    [
        {"contract": "agent-search/1"},  # missing query
        {"contract": "agent-search/1", "query": ""},  # empty query
        {"contract": "agent-search/1", "query": "   \t\n "},  # whitespace-only
        {"contract": "agent-search/1", "query": "ferry", "freshness": {"max_age_days": 0}},
        {"contract": "agent-search/1", "query": "ferry", "freshness": {"max_age_days": -7}},
        {"contract": "agent-search/1", "query": "ferry", "freshness": {"max_age_days": "week"}},
        {"contract": "agent-search/1", "query": "ferry", "source": {"search_url": "ftp://bad.example/s"}},
    ],
)
def test_find_validation_rejects_invalid_inputs(client: TestClient, payload: dict[str, object]) -> None:
    response = client.post("/find", json=payload)
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "unsupported"
    assert isinstance(body["error"]["message"], str)


def test_find_accepts_free_form_role(client: TestClient) -> None:
    response = client.post(
        "/find",
        json={
            "contract": "agent-search/1",
            "query": "what is a mobile kitchen",
            "role": "disaster relief coordinator",
            "freshness": {"max_age_days": 30},
        },
    )
    assert response.status_code == 501
    assert response.json()["error"]["code"] == "unsupported"


@pytest.mark.parametrize(
    "payload",
    [
        {"contract": "agent-search/1", "query": "schedule"},  # missing url
        {"contract": "agent-search/1", "url": "https://example.org"},  # missing query
        {"contract": "agent-search/1", "url": "not-a-url", "query": "schedule"},
        {"contract": "agent-search/1", "url": "ftp://example.org/file", "query": "schedule"},
        {"contract": "agent-search/1", "url": "javascript:alert(1)", "query": "schedule"},
    ],
)
def test_inspect_validation_rejects_invalid_inputs(client: TestClient, payload: dict[str, object]) -> None:
    response = client.post("/inspect", json=payload)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported"


@pytest.mark.parametrize(
    "payload",
    [
        {"contract": "agent-search/1", "url": "https://example.org"},  # missing slice_id
        {"contract": "agent-search/1", "url": "https://example.org", "slice_id": ""},
        {"contract": "agent-search/1", "url": "https://example.org", "slice_id": "   "},
        {"contract": "agent-search/1", "url": "file:///etc/passwd", "slice_id": "intro"},
        {"contract": "agent-search/1", "url": "https://example.org", "slice_id": "a" * 201},
    ],
)
def test_open_validation_rejects_invalid_inputs(client: TestClient, payload: dict[str, object]) -> None:
    response = client.post("/open", json=payload)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported"


def test_malformed_json_returns_official_error_envelope(client: TestClient) -> None:
    response = client.post(
        "/find",
        content=b"{not valid json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400
    body = response.json()
    assert set(body.keys()) == {"error"}
    assert body["error"]["code"] == "unsupported"


def test_request_id_and_structured_request_logging(
    client: TestClient, flame_log_stream
) -> None:  # type: ignore[no-untyped-def]
    response = client.get("/health", headers={"X-Request-ID": "req-test-123"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-test-123"
    logs = flame_log_stream.getvalue()
    assert "request_id=req-test-123" in logs
    assert "method=GET" in logs
    assert "path=/health" in logs
    assert "status=200" in logs
    assert "duration_ms=" in logs


def test_sensitive_headers_never_appear_in_request_logs(
    client: TestClient, flame_log_stream
) -> None:  # type: ignore[no-untyped-def]
    secret_header = "Bearer super-secret-api-key-token"
    response = client.post(
        "/find",
        json={"contract": "agent-search/1", "query": "test query"},
        headers={"Authorization": secret_header},
    )

    assert response.status_code == 501
    combined = flame_log_stream.getvalue()
    assert "path=/find" in combined
    assert "super-secret-api-key-token" not in combined


def test_mocked_services_validate_full_end_to_end_contracts(tmp_path: Path) -> None:
    settings = Settings(app_env="test", data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    app = create_app(settings)
    app.dependency_overrides[get_find_service] = lambda: FindService(
        search_engine=_FakeSearchEngine(),
        ranking_engine=_FakeRankingEngine(),
    )
    app.dependency_overrides[get_inspect_service] = lambda: InspectService(
        fetcher=_FakeFetcher(),
        extractor=_FakeExtractor(),
    )
    app.dependency_overrides[get_open_service] = lambda: OpenService(
        fetcher=_FakeFetcher(),
        extractor=_FakeExtractor(),
    )

    with TestClient(app) as client:
        find_resp = client.post(
            "/find",
            json={"contract": "agent-search/1", "query": "  ferry   schedule ", "role": "traveler"},
        )
        assert find_resp.status_code == 200
        parsed_find = FindResponse.model_validate(find_resp.json())
        assert len(parsed_find.results) == 1
        assert "traveler" in parsed_find.results[0].why

        inspect_resp = client.post(
            "/inspect",
            json={"contract": "agent-search/1", "url": "https://example.org/ferry", "query": "weekend"},
        )
        assert inspect_resp.status_code == 200
        parsed_inspect = InspectResponse.model_validate(inspect_resp.json())
        assert parsed_inspect.outline[0].slice_id == "weekends"

        open_resp = client.post(
            "/open",
            json={"contract": "agent-search/1", "url": "https://example.org/ferry", "slice_id": "weekends"},
        )
        assert open_resp.status_code == 200
        parsed_open = OpenResponse.model_validate(open_resp.json())
        assert parsed_open.slice_id == "weekends"
        assert parsed_open.content == "Sat/Sun: 09:00, 14:00."

        missing_slice = client.post(
            "/open",
            json={"contract": "agent-search/1", "url": "https://example.org/ferry", "slice_id": "does-not-exist"},
        )
        assert missing_slice.status_code == 404
        assert missing_slice.json()["error"]["code"] == "not_found"


def test_basic_query_processor_normalizes_whitespace() -> None:
    proc = BasicQueryProcessor()
    result = proc.process("  Cloudflare   Workers\tpricing ", role="  finance  ", max_age_days=14)
    assert result.normalized_query == "Cloudflare Workers pricing"
    assert result.role == "finance"
    assert result.max_age_days == 14


def test_cache_settings_defaults(test_settings: Settings) -> None:
    assert test_settings.cache_enabled is True
    assert test_settings.cache_ttl_seconds == 300
    assert test_settings.resolved_cache_db_path.is_absolute()
    assert test_settings.max_find_results == 10
    assert test_settings.max_outline_slices == 200
