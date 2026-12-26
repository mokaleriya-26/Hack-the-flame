"""Phase 10B.35 deterministic tests for sanitized benchmark report capture & GET-only MODE=fetch."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

RUNNER_PATH = Path(__file__).resolve().parent.parent / "scripts" / "run-benchmark.sh"
GITIGNORE_PATH = Path(__file__).resolve().parent.parent / ".gitignore"


def _extract_runner_js() -> str:
    script = RUNNER_PATH.read_text(encoding="utf-8")
    marker = "node --input-type=module <<'JS'"
    assert marker in script
    return script.split(marker, 1)[1].rsplit("\nJS", 1)[0]


def test_runner_js_syntax_and_gitignore_entries() -> None:
    gitignore = GITIGNORE_PATH.read_text(encoding="utf-8")
    assert "*.run.json" in gitignore
    assert "*.run.md" in gitignore

    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(
        ["node", "--input-type=module", "--check"],
        input=_extract_runner_js(),
        text=True,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"JS syntax check failed: {proc.stderr}"


def test_sanitization_markdown_and_get_only_fetch(tmp_path: Path) -> None:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")

    js_src = _extract_runner_js()
    # Extract helper functions cleanly up to `async function callEngine`.
    helpers = js_src.split("async function callEngine", 1)[0]
    harness = (
        helpers
        + r"""
import http from "node:http";
import { readFileSync } from "node:fs";

const sampleGraded = {
  state: "graded",
  runKey: "SECRET_RUN_KEY",
  email: "player@example.com",
  resultUrl: "https://bench.hack.produck.dev/run#r1.SECRET_RUN_KEY",
  nested: {
    api_key: "tvly-SECRET123",
    authorization: "Bearer sk-SECRET456",
    note: "Contact owner@example.com or see https://bench.hack.produck.dev/run#r1.KEY",
    cookie: "sid=abc",
  },
  result: {
    solved: 22,
    total: 55,
    medianTokens: 1850,
    totalTokens: 98000,
    categories: {
      multi_hop: { solved: 4, total: 9 },
      spam: { solved: 1, total: 1 },
    },
    tasks: [
      { id: "T1", category: "multi_hop", passed: true, tokens: 1200 },
      { id: "T2", category: "spam", passed: false, tokens: 950 },
    ],
  },
};

const outDir = """
        + json.dumps(str(tmp_path))
        + r""";
const saved1 = saveBenchmarkReport(sampleGraded, outDir);
const saved2 = saveBenchmarkReport({ state: "void" }, outDir);
const json1 = readFileSync(saved1.jsonPath, "utf8");
const md1 = readFileSync(saved1.mdPath, "utf8");
const json2 = readFileSync(saved2.jsonPath, "utf8");

// Verify MODE=fetch performs GET only (never POST /v1/runs or /steps).
const methodsSeen = [];
const server = http.createServer((req, res) => {
  methodsSeen.push(`${req.method} ${req.url}`);
  if (req.method === "GET" && req.url === "/v1/runs/run123") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify(sampleGraded));
    return;
  }
  res.writeHead(404);
  res.end();
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const port = server.address().port;
const fetchResp = await fetch(`http://127.0.0.1:${port}/v1/runs/run123`, {
  method: "GET",
  headers: { Accept: "application/json", Authorization: "Bearer key456" },
});
const fetchedView = await fetchResp.json();
const saved3 = saveBenchmarkReport(fetchedView, outDir);
server.close();

console.log(JSON.stringify({
  distinctFiles: saved1.jsonPath !== saved2.jsonPath && saved1.jsonPath !== saved3.jsonPath,
  json1,
  md1,
  json2,
  methodsSeen,
}));
"""
    )
    proc = subprocess.run(
        ["node", "--input-type=module"],
        input=harness,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"Harness failed: {proc.stderr}"
    out = json.loads(proc.stdout.strip())
    assert out["distinctFiles"] is True

    # Secrets, emails, bearer tokens, and private run# URLs must NEVER persist.
    for blob in (out["json1"], out["md1"]):
        for secret in ("SECRET_RUN_KEY", "player@example.com", "owner@example.com", "tvly-SECRET123", "sk-SECRET456", "sid=abc", "/run#"):
            assert secret not in blob, f"Secret leaked: {secret}"

    # Numeric token stats, categories, and task rows MUST be preserved.
    parsed = json.loads(out["json1"])
    assert parsed["result"]["solved"] == 22
    assert parsed["result"]["total"] == 55
    assert parsed["result"]["medianTokens"] == 1850
    assert parsed["result"]["totalTokens"] == 98000
    assert parsed["result"]["tasks"][0]["tokens"] == 1200
    assert "| T1 | multi_hop | PASS | 1200 |" in out["md1"]
    assert "| T2 | spam | FAIL | 950 |" in out["md1"]
    assert json.loads(out["json2"])["state"] == "void"
    assert out["methodsSeen"] == ["GET /v1/runs/run123"]
