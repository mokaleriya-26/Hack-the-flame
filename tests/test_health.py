"""Tests for GET /health."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_root_returns_operational_json(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {
        "project": "Hack the Flame 2.0 - AI Agent Search Engine",
        "status": "running",
        "message": "Search engine API is operational",
        "endpoints": {
            "health": "/health",
            "documentation": "/docs",
            "find": "POST /find",
            "inspect": "POST /inspect",
            "open": "POST /open",
        },
    }


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["contract"] == "agent-search/1"
    assert body["version"] == "0.1.0"
    assert body["endpoints"]["/health"] == "ready"
    assert body["endpoints"]["/find"] in {
        "ready_fallback_configured",
        "ready_requires_source_or_provider",
    }
    assert body["endpoints"]["/inspect"] == "phase_2_placeholder"
    assert body["endpoints"]["/open"] == "phase_2_placeholder"
    assert body["python_version"]
    assert body["platform"]
    assert body["timestamp"]
