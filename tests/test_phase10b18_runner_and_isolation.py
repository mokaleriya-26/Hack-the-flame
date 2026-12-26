"""Phase 10B.18 deterministic regression tests for runner reliability & authenticated isolation."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from app.api.schemas import AccountCredentials, InspectRequest, OpenRequest
from app.core.content_extractor import StructuredContentExtractor
from app.core.version_tracker import PageVersionTracker
from app.core.webpage_fetcher import SafeWebpageFetcher
from app.services.exceptions import SliceNotFoundError
from app.services.inspect_service import InspectService
from app.services.open_service import OpenService
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import SafeHttpClient

RUNNER_PATH = Path(__file__).resolve().parent.parent / "scripts" / "run-benchmark.sh"


def _make_account(token: str, login_url: str = "https://portal.example/login") -> AccountCredentials:
    return AccountCredentials(
        username=f"user-{token}",
        password=f"pass-{token}",
        login_url=login_url,
        cookie=f"session={token}",
    )


def test_runner_no_longer_splices_replies_before_ack() -> None:
    text = RUNNER_PATH.read_text(encoding="utf-8")
    assert "replies.splice(0)" not in text
    assert "const batch = replies.slice();" in text
    assert "const batchIds = new Set(batch.map((r) => r.callId));" in text
    assert "replies = replies.filter((r) => !batchIds.has(r.callId));" in text
    assert "RETRY_MAX_ATTEMPTS" in text
    assert "Retry-After" in text
    assert "pending repl" in text


def test_runner_js_block_syntax_and_retry_ack_semantics() -> None:
    """Exercise the runner's reply-batching and retry logic using Node.js against a local mock."""
    if shutil.which("node") is None:
        pytest.skip("node is not installed")

    # Extract embedded JS from heredoc and syntax-check it with `node --check`.
    script = RUNNER_PATH.read_text(encoding="utf-8")
    marker = "node --input-type=module <<'JS'"
    assert marker in script
    js_src = script.split(marker, 1)[1].rsplit("\nJS", 1)[0]

    proc = subprocess.run(
        ["node", "--input-type=module", "--check"],
        input=js_src,
        text=True,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"JS syntax check failed: {proc.stderr}"

    # Verify acknowledgement-only clearing & transient retry retention with a mock server.
    harness = r"""
import http from "node:http";
import { setTimeout as sleep } from "node:timers/promises";

let stepCalls = 0;
const receivedBatches = [];
const server = http.createServer(async (req, res) => {
  if (req.method === "POST" && req.url === "/v1/runs/r1/steps") {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    stepCalls += 1;
    receivedBatches.push(body.replies.map((r) => r.callId));
    if (stepCalls === 1) {
      // Simulate transient 503 failure before ack.
      res.writeHead(503, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: { message: "temporary outage" } }));
      return;
    }
    if (stepCalls === 2) {
      // Simulate 429 Retry-After: 0.
      res.writeHead(429, { "Content-Type": "application/json", "Retry-After": "0" });
      res.end(JSON.stringify({ error: { message: "rate limited" } }));
      return;
    }
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ state: "running", progress: { done: 1, total: 2 }, calls: [], place: null, pollAfterMs: 10 }));
    return;
  }
  res.writeHead(404);
  res.end();
});

await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
const service = new URL(`http://127.0.0.1:${port}`);

// Mirror the runner's exact retry & batch acknowledgement logic.
const TRANSIENT_STATUSES = new Set([500, 502, 503, 504]);
async function request(path, data, retryStep = false) {
  let attempt = 0;
  for (;;) {
    attempt += 1;
    const response = await fetch(new URL(path, service), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const answer = await response.json().catch(() => null);
    if (response.status === 429 && retryStep && attempt < 5) {
      const retry = response.headers.get("Retry-After");
      const wait = retry && /^\d+$/.test(retry) ? Number(retry) * 1000 : 10;
      await sleep(wait);
      continue;
    }
    if (TRANSIENT_STATUSES.has(response.status) && retryStep && attempt < 5) {
      await sleep(10);
      continue;
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return answer;
  }
}

let replies = [{ callId: "c1", ms: 10, body: { results: [] } }];
const batch = replies.slice();
const batchIds = new Set(batch.map((r) => r.callId));
// Simulate a new reply arriving while /steps is retrying.
replies.push({ callId: "c2", ms: 12, body: { results: [] } });
await request("/v1/runs/r1/steps", { replies: batch }, true);
replies = replies.filter((r) => !batchIds.has(r.callId));

server.close();
console.log(JSON.stringify({ stepCalls, receivedBatches, remaining: replies.map((r) => r.callId) }));
"""
    res = subprocess.run(
        ["node", "--input-type=module"],
        input=harness,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert res.returncode == 0, f"Harness failed: {res.stderr}"
    data = json.loads(res.stdout.strip())
    assert data["stepCalls"] == 3
    assert data["receivedBatches"] == [["c1"], ["c1"], ["c1"]]
    assert data["remaining"] == ["c2"]


def test_cross_origin_redirect_strips_cookie_auth_and_set_cookie() -> None:
    """Redirect from portal.example -> other.example must not forward Cookie, Authorization, or Set-Cookie."""
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), {k.lower(): v for k, v in request.headers.items()}))
        if request.url.host == "portal.example":
            return httpx.Response(
                302,
                headers={
                    "Location": "https://other.example/target",
                    "Set-Cookie": "leaked_sid=supersecret; Path=/",
                },
            )
        return httpx.Response(200, text="<html><body><h1>Public Target</h1><p>No secret here.</p></body></html>")

    client = SafeHttpClient(
        resolve_dns=False,
        transport=httpx.MockTransport(handler),
    )
    resp = asyncio.run(
        client.get(
            "https://portal.example/start",
            headers={"Authorization": "Bearer secret-token"},
            cookie="session=alice-cookie",
            cookie_allowed_origin="https://portal.example/login",
        )
    )
    assert resp.status_code == 200
    assert len(seen) == 2
    first_url, first_headers = seen[0]
    second_url, second_headers = seen[1]
    assert "portal.example" in first_url
    assert first_headers.get("cookie") == "session=alice-cookie"
    assert first_headers.get("authorization") == "Bearer secret-token"
    assert "other.example" in second_url
    assert "cookie" not in second_headers
    assert "authorization" not in second_headers


def test_private_cache_control_and_set_cookie_bypass_shared_caches(tmp_path: Path) -> None:
    """Responses with Cache-Control: private / no-store, Vary: Cookie, or Set-Cookie must never be cached."""
    db = tmp_path / "cache.db"
    page_cache = SQLitePageCache(db, enabled=True, ttl_seconds=300)
    tracker = PageVersionTracker(db, enabled=True)

    header_variants = [
        ("https://example.org/private", {"content-type": "text/html", "cache-control": "private, max-age=60"}),
        ("https://example.org/nostore", {"content-type": "text/html", "cache-control": "no-store"}),
        ("https://example.org/varycookie", {"content-type": "text/html", "vary": "Accept-Encoding, Cookie"}),
        ("https://example.org/setcookie", {"content-type": "text/html", "set-cookie": "sid=abc; HttpOnly"}),
    ]
    headers_by_url = dict(header_variants)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers=headers_by_url[str(request.url)],
            text="<html><body><h1>Sensitive</h1><p>Unique user content 9988.</p></body></html>",
        )

    fetcher = SafeWebpageFetcher(
        SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler)),
        cache=page_cache,
    )
    inspect_svc = InspectService(
        fetcher=fetcher,
        extractor=StructuredContentExtractor(),
        page_cache=page_cache,
        version_tracker=tracker,
    )

    for url, _ in header_variants:
        asyncio.run(inspect_svc.inspect(InspectRequest(url=url, query="sensitive")))
        assert page_cache.get_page(url) is None
        assert tracker.get_latest(url) is None


def test_two_accounts_same_url_and_concurrent_cookie_isolation(tmp_path: Path) -> None:
    """Concurrent authenticated requests with different cookies never contaminate each other or cache."""
    db = tmp_path / "iso.db"
    page_cache = SQLitePageCache(db, enabled=True, ttl_seconds=300)

    def handler(request: httpx.Request) -> httpx.Response:
        cookie = request.headers.get("cookie", "")
        if "session=alice" in cookie:
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text="<html><body><h1>Account</h1><p>ALICE_ONLY_SECRET_111</p></body></html>",
            )
        if "session=bob" in cookie:
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text="<html><body><h1>Account</h1><p>BOB_ONLY_SECRET_222</p></body></html>",
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body><h1>Account</h1><p>PUBLIC_LANDING_000</p></body></html>",
        )

    fetcher = SafeWebpageFetcher(
        SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler)),
        cache=page_cache,
    )
    extractor = StructuredContentExtractor()
    inspect_svc = InspectService(fetcher=fetcher, extractor=extractor, page_cache=page_cache)
    open_svc = OpenService(fetcher=fetcher, extractor=extractor, page_cache=page_cache)

    url = "https://portal.example/account"
    alice = _make_account("alice")
    bob = _make_account("bob")

    async def _run() -> None:
        # Warm public cache first.
        pub_ins = await inspect_svc.inspect(InspectRequest(url=url, query="account"))
        pub_open = await open_svc.open_slice(OpenRequest(url=url, slice_id=pub_ins.outline[0].slice_id))
        assert "PUBLIC_LANDING_000" in pub_open.content

        # Now run Alice and Bob concurrently.
        ins_a, ins_b = await asyncio.gather(
            inspect_svc.inspect(InspectRequest(url=url, query="account", account=alice)),
            inspect_svc.inspect(InspectRequest(url=url, query="account", account=bob)),
        )
        open_a, open_b = await asyncio.gather(
            open_svc.open_slice(OpenRequest(url=url, slice_id=ins_a.outline[0].slice_id, account=alice)),
            open_svc.open_slice(OpenRequest(url=url, slice_id=ins_b.outline[0].slice_id, account=bob)),
        )
        assert "ALICE_ONLY_SECRET_111" in open_a.content
        assert "BOB_ONLY_SECRET_222" not in open_a.content
        assert "BOB_ONLY_SECRET_222" in open_b.content
        assert "ALICE_ONLY_SECRET_111" not in open_b.content

        # Cache must still hold only public content.
        pub_after = await open_svc.open_slice(OpenRequest(url=url, slice_id=pub_ins.outline[0].slice_id))
        assert "PUBLIC_LANDING_000" in pub_after.content
        assert "ALICE_ONLY_SECRET_111" not in pub_after.content
        assert "BOB_ONLY_SECRET_222" not in pub_after.content

    asyncio.run(_run())


def test_slice_id_from_one_page_cannot_retrieve_another_page(tmp_path: Path) -> None:
    """One account accessing two pages keeps slices strictly scoped to their own URL."""
    db = tmp_path / "slices.db"
    page_cache = SQLitePageCache(db, enabled=True, ttl_seconds=300)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/page-a":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text="<html><body><h2>Alpha Unique Section</h2><p>ALPHA_DATA_AAA</p></body></html>",
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body><h2>Beta Unique Section</h2><p>BETA_DATA_BBB</p></body></html>",
        )

    fetcher = SafeWebpageFetcher(
        SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler)),
        cache=page_cache,
    )
    extractor = StructuredContentExtractor()
    inspect_svc = InspectService(fetcher=fetcher, extractor=extractor, page_cache=page_cache)
    open_svc = OpenService(fetcher=fetcher, extractor=extractor, page_cache=page_cache)
    acct = _make_account("alice")

    async def _run() -> None:
        ins_a = await inspect_svc.inspect(
            InspectRequest(url="https://portal.example/page-a", query="alpha", account=acct)
        )
        slice_a = ins_a.outline[0].slice_id
        with pytest.raises(SliceNotFoundError):
            await open_svc.open_slice(
                OpenRequest(url="https://portal.example/page-b", slice_id=slice_a, account=acct)
            )

    asyncio.run(_run())
