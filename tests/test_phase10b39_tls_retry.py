"""Phase 10B.39 deterministic tests for TLS/socket retry hardening in scripts/run-benchmark.sh."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RUNNER_PATH = Path(__file__).resolve().parent.parent / "scripts" / "run-benchmark.sh"


def _find_usable_bash() -> str | None:
    """Locate a usable Bash executable, skipping the WindowsApps WSL alias on Windows."""
    if sys.platform != "win32":
        return shutil.which("bash") or "bash"

    candidates: list[str] = []
    explicit = os.environ.get("GIT_BASH_PATH", "").strip()
    if explicit:
        candidates.append(explicit)

    which_bash = shutil.which("bash")
    if which_bash and "windowsapps" not in which_bash.lower():
        candidates.append(which_bash)

    for env_var, rel_parts in (
        ("ProgramFiles", ("Git", "bin", "bash.exe")),
        ("ProgramFiles(x86)", ("Git", "bin", "bash.exe")),
        ("LocalAppData", ("Programs", "Git", "bin", "bash.exe")),
    ):
        base = os.environ.get(env_var, "").strip()
        if base:
            candidates.append(str(Path(base, *rel_parts)))

    seen: set[str] = set()
    for cand in candidates:
        norm = os.path.normcase(os.path.normpath(cand))
        if norm in seen or "windowsapps" in norm:
            continue
        seen.add(norm)
        if not Path(cand).is_file():
            continue
        try:
            probe = subprocess.run([cand, "--version"], text=True, capture_output=True, timeout=5)
        except OSError:
            continue
        if probe.returncode == 0:
            return cand
    return None


def _extract_runner_js() -> str:
    script = RUNNER_PATH.read_text(encoding="utf-8")
    marker = "node --input-type=module <<'JS'"
    assert marker in script
    return script.split(marker, 1)[1].rsplit("\nJS", 1)[0]


def test_runner_bash_and_js_syntax_and_safety_contracts() -> None:
    bash_exe = _find_usable_bash()
    if bash_exe is None:
        pytest.skip("usable bash is not installed")
    bash_check = subprocess.run([bash_exe, "-n", str(RUNNER_PATH)], text=True, capture_output=True, timeout=10)
    assert bash_check.returncode == 0, f"bash -n failed: {bash_check.stderr}"

    src = RUNNER_PATH.read_text(encoding="utf-8")
    assert 'const stepRetryMode = batch.length === 0 ? "idempotent" : "rate_limit_only";' in src
    assert 'request(path, undefined, "idempotent")' in src
    assert 'retryMode: "idempotent"' in src
    assert "ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC" in src
    assert "keepAlive: false" in src
    # Ensure starter script was never replaced with forbidden Connection header hack in fetch().
    assert '"Connection": "close"' not in src
    assert "'Connection': 'close'" not in src

    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    js_check = subprocess.run(
        ["node", "--input-type=module", "--check"],
        input=_extract_runner_js(),
        text=True,
        capture_output=True,
        timeout=15,
    )
    assert js_check.returncode == 0, f"node --check failed: {js_check.stderr}"


def test_tls_classification_body_errors_fresh_conn_and_submission_safety() -> None:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")

    helpers = _extract_runner_js().split("async function callEngine", 1)[0]
    harness = (
        helpers
        + r"""
const makeErr = (code, msg = "tls error") => {
  const e = new TypeError("fetch failed");
  e.cause = Object.assign(new Error(msg), { code });
  return e;
};

const okResp = (data) => ({
  status: 200,
  ok: true,
  headers: { get: () => null },
  async json() { return data; },
});
const statusResp = (status, data, retryAfter = null) => ({
  status,
  ok: status >= 200 && status < 300,
  headers: { get: (k) => (k.toLowerCase() === "retry-after" ? retryAfter : null) },
  async json() { return data; },
});

const noSleep = async () => {};
const logs = [];
const logError = (m) => logs.push(m);

// 1. Classification checks
const classify = {
  badRecordMac: isTransientFetchError(makeErr("ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC")),
  genericSsl: isTransientFetchError(makeErr("ERR_SSL_DECRYPTION_FAILED_OR_BAD_RECORD_MAC")),
  genericTls: isTransientFetchError(makeErr("ERR_TLS_CERT_ALTNAME_INVALID")),
  msgOnlyMac: isTransientFetchError(new Error("SSL routines::bad record mac")),
  directCode: isTlsErrorCode("ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC"),
  nonTls: isTlsErrorCode("ERR_INVALID_URL"),
};

// 2. GET retries after TLS BAD_RECORD_MAC and switches to freshImpl (keepAlive: false)
let getFetch = 0, getFresh = 0;
const getRes = await requestWithRetry("https://bench.example/v1/runs/r1", {
  method: "GET",
  retryMode: "idempotent",
  baseDelayMs: 1,
  sleepImpl: noSleep,
  logError,
  fetchImpl: async () => { getFetch += 1; throw makeErr("ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC"); },
  freshImpl: async () => { getFresh += 1; return okResp({ state: "graded" }); },
});

// 3. TLS failure during response.json() body parsing is retried on fresh connection
let bodyFetch = 0, bodyFresh = 0;
const bodyRes = await requestWithRetry("https://bench.example/v1/runs/r1", {
  method: "GET",
  retryMode: "idempotent",
  baseDelayMs: 1,
  sleepImpl: noSleep,
  logError,
  fetchImpl: async () => {
    bodyFetch += 1;
    return {
      status: 200,
      ok: true,
      headers: { get: () => null },
      async json() { throw makeErr("ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC", "mid-body mac"); },
    };
  },
  freshImpl: async () => { bodyFresh += 1; return okResp({ state: "graded", recoveredBody: true }); },
});

// 4. HTTP 429 and 503 retried on idempotent GET; permanent 404 is NOT retried
let httpSeqCalls = 0;
const seq = [statusResp(429, { error: { message: "slow" } }, "0"), statusResp(503, { error: { message: "busy" } }), okResp({ ok: true })];
const seqRes = await requestWithRetry("https://bench.example/v1/runs/r1", {
  method: "GET",
  retryMode: "idempotent",
  baseDelayMs: 1,
  sleepImpl: noSleep,
  logError,
  fetchImpl: async () => seq[httpSeqCalls++],
});

let permCalls = 0, permErr = "";
try {
  await requestWithRetry("https://bench.example/v1/runs/r1", {
    method: "GET",
    retryMode: "idempotent",
    baseDelayMs: 1,
    sleepImpl: noSleep,
    fetchImpl: async () => { permCalls += 1; return statusResp(404, { error: { message: "not found" } }); },
  });
} catch (e) { permErr = e.message; }

// 5. POST /v1/runs (retryMode: "none") NEVER retries automatically
let createCalls = 0, createErr = "";
try {
  await requestWithRetry("https://bench.example/v1/runs", {
    method: "POST",
    body: "{}",
    retryMode: "none",
    sleepImpl: noSleep,
    fetchImpl: async () => { createCalls += 1; throw makeErr("ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC"); },
  });
} catch (e) { createErr = e.message; }

// 6. Non-empty POST /steps (retryMode: "rate_limit_only"): retries 429, does NOT replay on ambiguous TLS error
let step429Calls = 0;
const step429Seq = [statusResp(429, { error: { message: "rate limited" } }, "0"), okResp({ state: "running" })];
const step429Res = await requestWithRetry("https://bench.example/v1/runs/r1/steps", {
  method: "POST",
  body: JSON.stringify({ replies: [{ callId: "c1" }] }),
  retryMode: "rate_limit_only",
  sleepImpl: noSleep,
  fetchImpl: async () => step429Seq[step429Calls++],
});

let stepTlsCalls = 0, stepTlsErr = "";
try {
  await requestWithRetry("https://bench.example/v1/runs/r1/steps", {
    method: "POST",
    body: JSON.stringify({ replies: [{ callId: "c1" }] }),
    retryMode: "rate_limit_only",
    sleepImpl: noSleep,
    fetchImpl: async () => { stepTlsCalls += 1; throw makeErr("ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC"); },
  });
} catch (e) { stepTlsErr = e.message; }

console.log(JSON.stringify({
  classify,
  getFetch, getFresh, getRes,
  bodyFetch, bodyFresh, bodyRes,
  httpSeqCalls, seqRes,
  permCalls, permErr,
  createCalls, createErr,
  step429Calls, step429Res,
  stepTlsCalls, stepTlsErr,
}));
"""
    )
    proc = subprocess.run(
        ["node", "--input-type=module"],
        input=harness,
        text=True,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node harness failed: {proc.stderr}"
    data = json.loads(proc.stdout)

    assert all(
        [
            data["classify"]["badRecordMac"],
            data["classify"]["genericSsl"],
            data["classify"]["genericTls"],
            data["classify"]["msgOnlyMac"],
            data["classify"]["directCode"],
        ]
    )
    assert data["classify"]["nonTls"] is False

    assert data["getFetch"] == 1 and data["getFresh"] == 1
    assert data["getRes"] == {"state": "graded"}

    assert data["bodyFetch"] == 1 and data["bodyFresh"] == 1
    assert data["bodyRes"]["recoveredBody"] is True

    assert data["httpSeqCalls"] == 3 and data["seqRes"] == {"ok": True}
    assert data["permCalls"] == 1 and "not found" in data["permErr"]

    assert data["createCalls"] == 1 and "ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC" in data["createErr"]

    assert data["step429Calls"] == 2 and data["step429Res"] == {"state": "running"}
    assert data["stepTlsCalls"] == 1
    assert "not auto-retried" in data["stepTlsErr"]
