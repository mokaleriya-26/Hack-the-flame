"""Tests for /find, /inspect, and /open Milestone 1 endpoints and error handling."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.utils.limits import ENDPOINT_BYTE_LIMITS, estimate_tokens, fits_byte_limit, json_byte_size


def test_find_without_provider_returns_official_unsupported_error(client: TestClient) -> None:
    response = client.post(
        "/find",
        json={
            "contract": "agent-search/1",
            "query": "Pine Harbor ferry weekend schedule",
            "role": None,
            "freshness": None,
        },
        follow_redirects=False,
    )
    assert response.status_code == 501
    body = response.json()
    assert body["error"]["code"] == "unsupported"
    assert isinstance(body["error"]["message"], str)
    assert body["error"]["message"]


def test_invalid_requests_return_official_error_envelope(client: TestClient) -> None:
    response = client.post("/find", json={"contract": "bad/0", "query": "test"})
    assert response.status_code == 400
    body = response.json()
    assert set(body.keys()) == {"error"}
    assert body["error"]["code"] == "unsupported"
    assert isinstance(body["error"]["message"], str)


def test_no_trailing_slash_redirects(client: TestClient) -> None:
    response = client.post(
        "/find/",
        json={"contract": "agent-search/1", "query": "test"},
        follow_redirects=False,
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_account_credentials_never_appear_in_logs(
    client: TestClient, flame_log_stream
) -> None:  # type: ignore[no-untyped-def]
    import httpx
    from app.api.dependencies import get_inspect_service
    from app.core.content_extractor import StructuredContentExtractor
    from app.core.webpage_fetcher import SafeWebpageFetcher
    from app.services.inspect_service import InspectService
    from app.utils.safe_http import SafeHttpClient

    mock_http = SafeHttpClient(
        resolve_dns=False,
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text="<html><body><h1>Topic</h1></body></html>", headers={"Content-Type": "text/html"})),
    )
    client.app.dependency_overrides[get_inspect_service] = lambda: InspectService(  # type: ignore[attr-defined]
        fetcher=SafeWebpageFetcher(http_client=mock_http),
        extractor=StructuredContentExtractor(),
    )

    secret_user = "benchmark_user_do_not_log"
    secret_pass = "super_secret_password_12345"
    secret_cookie = "session=secret_cookie_value_999"

    try:
        response = client.post(
            "/inspect",
            json={
                "contract": "agent-search/1",
                "url": "https://site-test.sites.hack.produck.dev/topic/1",
                "query": "pump trips",
                "account": {
                    "username": secret_user,
                    "password": secret_pass,
                    "login_url": "https://site-test.sites.hack.produck.dev/login",
                    "cookie": secret_cookie,
                },
            },
        )
    finally:
        client.app.dependency_overrides.clear()  # type: ignore[attr-defined]

    assert response.status_code == 200
    captured = flame_log_stream.getvalue()
    assert "path=/inspect" in captured
    assert secret_user not in captured
    assert secret_pass not in captured
    assert secret_cookie not in captured


def test_byte_limit_and_token_helpers() -> None:
    assert ENDPOINT_BYTE_LIMITS["/find"] == 65_536
    assert ENDPOINT_BYTE_LIMITS["/inspect"] == 65_536
    assert ENDPOINT_BYTE_LIMITS["/open"] == 262_144

    small = {"results": []}
    assert fits_byte_limit("/find", small)
    assert json_byte_size({"a": "é"}) == len('{"a":"é"}'.encode("utf-8"))

    oversized = {"results": ["x" * 70_000]}
    assert not fits_byte_limit("/find", oversized)
    assert fits_byte_limit("/open", oversized)

    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("a" * 400) == 100
