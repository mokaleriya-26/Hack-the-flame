"""Tests for GET /health."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["contract"] == "agent-search/1"
    assert body["version"] == "0.1.0"
    assert body["endpoints"]["/health"] == "ready"
    assert body["endpoints"]["/find"] == "not_implemented_milestone_1"
    assert body["endpoints"]["/inspect"] == "not_implemented_milestone_1"
    assert body["endpoints"]["/open"] == "not_implemented_milestone_1"
    assert body["python_version"]
    assert body["platform"]
    assert body["timestamp"]
