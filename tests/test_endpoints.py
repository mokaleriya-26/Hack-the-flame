"""Tests for /find, /inspect, and /open Milestone 1 endpoints and error handling."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from app.utils.limits import ENDPOINT_BYTE_LIMITS, estimate_tokens, fits_byte_limit, json_byte_size


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        (
            "/find",
            {
                "contract": "agent-search/1",
                "query": "Pine Harbor ferry weekend schedule",
                "role": None,
                "freshness": None,
            },
        ),
        (
            "/inspect",
            {
                "contract": "agent-search/1",
                "url": "https://example.org/ferry",
                "query": "weekend schedule",
            },
        ),
        (
            "/open",
            {
                "contract": "agent-search/1",
                "url": "https://example.org/ferry",
                "slice_id": "weekends",
            },
        ),
    ],
)
def test_milestone_1_endpoints_return_official_unsupported_error(
    client: TestClient, path: str, payload: dict[str, object]
) -> None:
    response = client.post(path, json=payload, follow_redirects=False)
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
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    secret_user = "benchmark_user_do_not_log"
    secret_pass = "super_secret_password_12345"
    secret_cookie = "session=secret_cookie_value_999"

    with caplog.at_level(logging.DEBUG, logger="flame"):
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
    assert response.status_code == 501
    combined_logs = " ".join(record.getMessage() for record in caplog.records)
    assert secret_user not in combined_logs
    assert secret_pass not in combined_logs
    assert secret_cookie not in combined_logs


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
