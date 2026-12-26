"""Cross-platform smoke test for a running Hack the Flame 2.0 server.

Usage:
    python scripts/smoke_test.py
    python scripts/smoke_test.py --base-url http://127.0.0.1:8787
"""

from __future__ import annotations

import argparse
import sys

import httpx

CONTRACT = "agent-search/1"


def run_smoke_test(base_url: str, timeout: float = 5.0) -> int:
    url = base_url.rstrip("/")
    failures: list[str] = []

    with httpx.Client(base_url=url, timeout=timeout, follow_redirects=False) as client:
        # 1. Health check
        resp = client.get("/health")
        if resp.status_code != 200:
            failures.append(f"GET /health returned HTTP {resp.status_code}, expected 200")
        else:
            data = resp.json()
            if data.get("status") != "ok" or data.get("contract") != CONTRACT:
                failures.append(f"GET /health returned unexpected payload: {data}")
            else:
                print(f"[PASS] GET /health -> ok (contract={data['contract']}, version={data['version']})")

        # 2. Core contract endpoints reachable (Milestone 1 returns 501 unsupported)
        probes = [
            (
                "/find",
                {"contract": CONTRACT, "query": "test query", "role": None, "freshness": None},
            ),
            (
                "/inspect",
                {"contract": CONTRACT, "url": "https://example.org/page", "query": "test query"},
            ),
            (
                "/open",
                {"contract": CONTRACT, "url": "https://example.org/page", "slice_id": "intro"},
            ),
        ]
        for path, payload in probes:
            resp = client.post(path, json=payload)
            if 300 <= resp.status_code < 400:
                failures.append(f"POST {path} returned redirect HTTP {resp.status_code} (forbidden)")
                continue
            body = resp.json()
            if resp.status_code == 200:
                print(f"[PASS] POST {path} -> HTTP 200 (implemented)")
            elif resp.status_code == 501 and body.get("error", {}).get("code") == "unsupported":
                print(f"[PASS] POST {path} -> HTTP 501 unsupported (not yet configured/implemented)")
            else:
                failures.append(f"POST {path} returned unexpected HTTP {resp.status_code}: {body}")

        # 3. Validation error envelope check
        bad_resp = client.post("/find", json={"contract": "wrong/0"})
        bad_body = bad_resp.json()
        if bad_resp.status_code != 400 or "error" not in bad_body or "code" not in bad_body["error"]:
            failures.append(
                f"POST /find (invalid) returned HTTP {bad_resp.status_code}: {bad_body}"
            )
        else:
            print(f"[PASS] POST /find (invalid) -> HTTP 400 error envelope OK")

    if failures:
        print("\nSmoke test FAILED:", file=sys.stderr)
        for item in failures:
            print(f"  - {item}", file=sys.stderr)
        return 1

    print("\nAll smoke checks passed.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test the running FastAPI server.")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Running server base URL (default: http://127.0.0.1:8000)",
    )
    args = parser.parse_args()
    try:
        return run_smoke_test(args.base_url)
    except httpx.ConnectError as exc:
        print(f"[ERROR] Could not connect to {args.base_url}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
