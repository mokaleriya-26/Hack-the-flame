"""Phase 7 release-readiness tests: contract strictness, version retention, and mocked route guard."""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.browser_manager import PlaywrightBrowserManager
from app.core.version_tracker import PageVersionTracker


def test_wire_contract_schemas_have_no_internal_field_leaks(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()
    find_501 = openapi["paths"]["/find"]["post"]["responses"]["501"]["description"]
    assert "provider" in find_501.lower()
    assert "placeholder" not in find_501.lower()

    # Exact top-level response properties required by agent-search/1
    schemas = openapi["components"]["schemas"]
    assert set(schemas["FindResponse"]["properties"].keys()) == {"results"}
    assert set(schemas["FindResult"]["properties"].keys()) == {"url", "title", "date", "trust", "why"}
    assert set(schemas["InspectResponse"]["properties"].keys()) == {"outline", "warnings"}
    assert set(schemas["SliceSummary"]["properties"].keys()) == {"slice_id", "kind", "title", "tokens"}
    assert set(schemas["OpenResponse"]["properties"].keys()) == {"slice_id", "kind", "content", "date", "warnings"}
    assert "query" not in schemas["OpenRequest"].get("required", [])


def test_version_tracker_enforces_retention_cap(tmp_path: Path) -> None:
    tracker = PageVersionTracker(tmp_path / "cap.db", enabled=True, max_versions_per_url=3)
    url = "https://example.org/changelog"
    for i in range(6):
        tracker.record_observation(url, f"Release notes iteration {i} with unique value {i * 100}.")
    versions = tracker.list_versions(url)
    assert len(versions) == 3
    assert "500" in versions[0].content


def test_playwright_route_guard_aborts_private_ip_navigation_mocked(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Mocked test verifying Playwright route-interception SSRF abort logic (no real browser)."""
    captured_decisions: list[tuple[str, str]] = []

    class _FakeRoute:
        def __init__(self, url: str) -> None:
            self.request = types.SimpleNamespace(url=url)

        async def abort(self, reason: str) -> None:
            captured_decisions.append((self.request.url, f"abort:{reason}"))

        async def continue_(self) -> None:
            captured_decisions.append((self.request.url, "continue"))

    class _FakePage:
        def __init__(self) -> None:
            self.url = "https://93.184.216.34/"
            self._handler = None

        async def route(self, _pattern: str, handler) -> None:  # type: ignore[no-untyped-def]
            self._handler = handler

        async def goto(self, _url: str, **_kwargs):  # type: ignore[no-untyped-def]
            assert self._handler is not None
            await self._handler(_FakeRoute("http://127.0.0.1/secret"))
            await self._handler(_FakeRoute("http://169.254.169.254/latest/meta-data/"))
            await self._handler(_FakeRoute("https://93.184.216.34/asset.js"))
            return types.SimpleNamespace(status=200)

        async def content(self) -> str:
            return "<html><body><h1>Rendered</h1></body></html>"

    class _FakeContext:
        async def add_cookies(self, _cookies) -> None:  # type: ignore[no-untyped-def]
            return None

        async def new_page(self) -> _FakePage:
            return _FakePage()

    class _FakeBrowser:
        async def new_context(self, **_kwargs) -> _FakeContext:  # type: ignore[no-untyped-def]
            return _FakeContext()

        async def close(self) -> None:
            return None

    class _FakePlaywrightCM:
        async def __aenter__(self):  # type: ignore[no-untyped-def]
            return types.SimpleNamespace(
                chromium=types.SimpleNamespace(launch=lambda **_kw: _async_val(_FakeBrowser()))
            )

        async def __aexit__(self, *_args) -> None:
            return None

    async def _async_val(v):  # type: ignore[no-untyped-def]
        return v

    fake_async_api = types.ModuleType("playwright.async_api")
    fake_async_api.async_playwright = lambda: _FakePlaywrightCM()
    fake_pkg = types.ModuleType("playwright")
    fake_pkg.async_api = fake_async_api
    monkeypatch.setitem(sys.modules, "playwright", fake_pkg)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_async_api)

    manager = PlaywrightBrowserManager(allow_private=False, timeout_seconds=5.0)
    res = asyncio.run(manager.render("https://93.184.216.34/"))
    assert res.status_code == 200
    assert ("http://127.0.0.1/secret", "abort:blockedbyclient") in captured_decisions
    assert ("http://169.254.169.254/latest/meta-data/", "abort:blockedbyclient") in captured_decisions
    assert ("https://93.184.216.34/asset.js", "continue") in captured_decisions
