#!/usr/bin/env bash
set -euo pipefail

usage() {
  printf '%s\n' \
    'Usage: [MODE=check|practice|final|fetch] bash run-benchmark.sh' \
    'Requires Bash and Node.js 22+.' \
    'ENGINE_CMD  Trusted foreground server command (default: python3 server.py --port $PORT)' \
    'PORT        Local engine port (default: 8787)' \
    'QUERY       Query your engine can answer (check mode only)' \
    'NAME        Participant name to show on the leaderboard (required for a new run)' \
    'TEAM_NAME   Team name to show on the leaderboard (required for a new run)' \
    'EMAIL       Private contact email for organizers (required for a new run)' \
    'ENGINE_NAME Engine name (default: My engine)' \
    'RESUME      Private id.key handle for an interrupted run (practice or final mode)' \
    'BENCHMARK_URL  Service origin (default: https://bench.hack.produck.dev)'
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
esac
if (( $# )); then usage >&2; exit 2; fi

: "${ENGINE_CMD:=python3 server.py --port ${PORT:-8787}}"
: "${PORT:=8787}"
: "${QUERY:=Pine Harbor ferry weekend schedule}"
: "${MODE:=check}"
: "${BENCHMARK_URL:=https://bench.hack.produck.dev}"
: "${ENGINE_NAME:=My engine}"
export PORT QUERY MODE BENCHMARK_URL ENGINE_NAME NAME TEAM_NAME EMAIL RESUME

case "$MODE" in
  check) ;;
  fetch)
    : "${RESUME:?Set RESUME to the private id.key handle to fetch a report}"
    ;;
  practice|final)
    if [[ -z "${RESUME:-}" ]]; then
      : "${NAME:?Set NAME to your participant name}"
      : "${TEAM_NAME:?Set TEAM_NAME to your team name}"
      : "${EMAIL:?Set EMAIL to your contact email}"
    fi
    ;;
  *) printf "MODE must be check, practice, final, or fetch\n" >&2; exit 2 ;;
esac
if ! [[ "$PORT" =~ ^[1-9][0-9]{0,4}$ ]] || (( PORT > 65535 )); then
  printf "PORT must be an integer from 1 to 65535\n" >&2
  exit 2
fi
if ! command -v node >/dev/null || ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 22 ? 1 : 0)'; then
  printf "Node.js 22 or newer is required\n" >&2
  exit 2
fi

if [[ "$MODE" != "fetch" ]]; then
  port_ready() { ( : >"/dev/tcp/127.0.0.1/$PORT" ) 2>/dev/null; }
  if port_ready; then
    printf "Port %s is already in use\n" "$PORT" >&2
    exit 1
  fi

  # Put the engine and its children in a separate process group for cleanup.
  set -m
  ( unset EMAIL RESUME PASS_PRIVATE_KEY; exec bash -c "$ENGINE_CMD" ) </dev/null &
  engine_pid=$!
  set +m
  trap 'kill -- "-$engine_pid" 2>/dev/null || true; wait "$engine_pid" 2>/dev/null || true' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM

  for ((attempt=0; attempt<30; attempt++)); do
    if ! kill -0 "$engine_pid" 2>/dev/null; then
      printf "Engine exited before it was ready\n" >&2
      exit 1
    fi
    if port_ready; then break; fi
    sleep 1
  done
  if ! port_ready; then
    printf "Engine did not listen on 127.0.0.1:%s within 30s\n" "$PORT" >&2
    exit 1
  fi
fi

node --input-type=module <<'JS'
import { mkdirSync, writeFileSync } from "node:fs";
import nodeHttp from "node:http";
import nodeHttps from "node:https";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const SENSITIVE_KEY_RE = /^(?:runkey|resume|resumehandle|email|authorization|cookie|set-cookie|apikey|api_key|x-api-key|bearer|resulturl|result_url|password|secret)$/i;
const SENSITIVE_SUBSTR_RE = /(?:secret|password|api[_-]?key|authorization|cookie|runkey|resume)/i;
const EMAIL_VALUE_RE = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g;

function sanitizeReportValue(value) {
  if (typeof value === "string") {
    let cleaned = value.replace(EMAIL_VALUE_RE, "[REDACTED_EMAIL]");
    if (/\/run#/i.test(cleaned) || /\bBearer\s+\S+/i.test(cleaned)) {
      cleaned = "[REDACTED]";
    }
    return cleaned;
  }
  if (Array.isArray(value)) {
    return value.map((item) => sanitizeReportValue(item));
  }
  if (value && typeof value === "object") {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      // Preserve legitimate numeric token-usage stats (tokens, medianTokens, totalTokens, etc.).
      if (typeof v === "number" && /token/i.test(k)) {
        out[k] = v;
        continue;
      }
      if (SENSITIVE_KEY_RE.test(k) || SENSITIVE_SUBSTR_RE.test(k)) {
        continue;
      }
      out[k] = sanitizeReportValue(v);
    }
    return out;
  }
  return value;
}

function renderMarkdownSummary(report) {
  const lines = ["# Benchmark Run Report", ""];
  lines.push(`- **State:** ${report.state ?? "unknown"}`);
  const res = report.result && typeof report.result === "object" ? report.result : null;
  if (res && typeof res.solved === "number" && typeof res.total === "number") {
    lines.push(`- **Score:** ${res.solved} / ${res.total}`);
  }
  if (res) {
    for (const field of ["medianTokens", "totalTokens", "avgTokens", "tokens"]) {
      if (typeof res[field] === "number") {
        lines.push(`- **${field}:** ${res[field]}`);
      }
    }
  }
  const categories = res?.categories ?? report.categories;
  if (categories && typeof categories === "object" && !Array.isArray(categories)) {
    lines.push("", "## Categories", "", "| Category | Result |", "| --- | --- |");
    for (const [name, val] of Object.entries(categories)) {
      const rendered = typeof val === "object" && val !== null ? JSON.stringify(val) : String(val);
      lines.push(`| ${name} | ${rendered} |`);
    }
  }
  const tasks = res?.tasks ?? report.tasks;
  if (Array.isArray(tasks) && tasks.length) {
    lines.push("", "## Tasks", "", "| Task | Category | Status | Tokens |", "| --- | --- | --- | --- |");
    for (const t of tasks) {
      if (!t || typeof t !== "object") continue;
      const tid = t.id ?? t.taskId ?? "-";
      const cat = t.category ?? "-";
      const status = t.passed === true ? "PASS" : t.passed === false ? "FAIL" : String(t.status ?? "-");
      const tok = typeof t.tokens === "number" ? t.tokens : "-";
      lines.push(`| ${tid} | ${cat} | ${status} | ${tok} |`);
    }
  }
  lines.push("");
  return lines.join("\n");
}

function saveBenchmarkReport(view, logDir = "logs") {
  const sanitized = sanitizeReportValue(view);
  mkdirSync(logDir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  let jsonPath = join(logDir, `benchmark-${stamp}.run.json`);
  let mdPath = join(logDir, `benchmark-${stamp}.run.md`);
  let suffix = 0;
  for (;;) {
    try {
      writeFileSync(jsonPath, JSON.stringify(sanitized, null, 2) + "\n", { encoding: "utf8", flag: "wx" });
      break;
    } catch (err) {
      if (err && err.code === "EEXIST") {
        suffix += 1;
        jsonPath = join(logDir, `benchmark-${stamp}-${suffix}.run.json`);
        mdPath = join(logDir, `benchmark-${stamp}-${suffix}.run.md`);
        continue;
      }
      throw err;
    }
  }
  writeFileSync(mdPath, renderMarkdownSummary(sanitized), { encoding: "utf8", flag: "wx" });
  return { jsonPath, mdPath, sanitized };
}

const RETRY_MAX_MS = 120_000;
const RETRY_MAX_ATTEMPTS = 12;
const RETRY_BASE_DELAY_MS = 500;
const RETRY_MAX_DELAY_MS = 15_000;
const TRANSIENT_STATUSES = new Set([500, 502, 503, 504]);
const TRANSIENT_NETWORK_CODES = new Set([
  "ECONNRESET",
  "ECONNREFUSED",
  "ETIMEDOUT",
  "EPIPE",
  "EAI_AGAIN",
  "ENOTFOUND",
  "UND_ERR_SOCKET",
  "UND_ERR_CONNECT_TIMEOUT",
  "UND_ERR_HEADERS_TIMEOUT",
  "UND_ERR_BODY_TIMEOUT",
]);

function extractErrorCode(error) {
  return String(error?.cause?.code || error?.code || "").toUpperCase();
}

function isTlsErrorCode(code) {
  if (!code) return false;
  return (
    code === "ERR_SSL_SSL/TLS_ALERT_BAD_RECORD_MAC" ||
    code.startsWith("ERR_SSL_") ||
    code.startsWith("ERR_TLS_")
  );
}

function isTlsError(error) {
  if (!error) return false;
  const code = extractErrorCode(error);
  if (isTlsErrorCode(code)) return true;
  const msg = String(error?.cause?.message || error?.message || "").toLowerCase();
  return (
    msg.includes("bad record mac") ||
    msg.includes("err_ssl_") ||
    msg.includes("err_tls_")
  );
}

function isTransientFetchError(error) {
  if (!error) return false;
  if (error.name === "TimeoutError" || error.name === "AbortError") return true;
  const code = extractErrorCode(error);
  if (isTlsErrorCode(code) || isTlsError(error) || TRANSIENT_NETWORK_CODES.has(code)) {
    return true;
  }
  const msg = String(error.message || "").toLowerCase();
  return error.name === "TypeError" && (msg.includes("fetch failed") || msg.includes("network"));
}

function backoffDelayMs(attempt, baseMs = RETRY_BASE_DELAY_MS, maxMs = RETRY_MAX_DELAY_MS) {
  const exp = Math.min(maxMs, baseMs * 2 ** Math.min(attempt, 10));
  const jitter = Math.floor(Math.random() * Math.max(1, Math.floor(exp * 0.25)));
  return exp + jitter;
}

function parseRetryAfterMs(retryHeader, nowMs = Date.now()) {
  if (!retryHeader) return 1000;
  if (/^\d+$/.test(retryHeader)) return Number(retryHeader) * 1000;
  const parsedDate = Date.parse(retryHeader);
  return Number.isNaN(parsedDate) ? 1000 : Math.max(0, parsedDate - nowMs);
}

function freshJsonRequest(targetUrl, { method, headers, body, timeoutMs = 30000 }) {
  const u = new URL(targetUrl);
  const mod = u.protocol === "https:" ? nodeHttps : nodeHttp;
  const agent = new mod.Agent({ keepAlive: false });
  return new Promise((resolve, reject) => {
    const req = mod.request(
      u,
      { method, headers, agent, timeout: timeoutMs },
      (res) => {
        const status = res.statusCode ?? 0;
        if (status >= 300 && status < 400) {
          res.resume();
          agent.destroy();
          reject(new TypeError("fetch failed: unexpected redirect"));
          return;
        }
        const chunks = [];
        res.on("data", (chunk) => chunks.push(chunk));
        res.on("error", (err) => {
          agent.destroy();
          reject(err);
        });
        res.on("end", () => {
          agent.destroy();
          const rawText = Buffer.concat(chunks).toString("utf8");
          const retryAfter = res.headers["retry-after"];
          resolve({
            status,
            ok: status >= 200 && status < 300,
            headers: {
              get(name) {
                const key = String(name || "").toLowerCase();
                if (key === "retry-after") return Array.isArray(retryAfter) ? retryAfter[0] ?? null : retryAfter ?? null;
                const val = res.headers[key];
                return Array.isArray(val) ? val[0] ?? null : val ?? null;
              },
            },
            async json() {
              return JSON.parse(rawText);
            },
          });
        });
      },
    );
    req.on("timeout", () => {
      const err = new Error("The operation timed out.");
      err.name = "TimeoutError";
      req.destroy(err);
    });
    req.on("error", (err) => {
      agent.destroy();
      reject(err);
    });
    if (body !== undefined) req.write(body);
    req.end();
  });
}

async function requestWithRetry(targetUrl, options = {}) {
  const {
    method = "GET",
    headers = {},
    body = undefined,
    retryMode = "none", // "none" | "rate_limit_only" | "idempotent"
    timeoutMs = 30000,
    maxAttempts = RETRY_MAX_ATTEMPTS,
    maxMs = RETRY_MAX_MS,
    baseDelayMs = RETRY_BASE_DELAY_MS,
    label = targetUrl,
    fetchImpl = fetch,
    freshImpl = freshJsonRequest,
    sleepImpl = sleep,
    logError = (msg) => console.error(msg),
  } = options;

  const giveUpAt = Date.now() + maxMs;
  let attempt = 0;
  let useFreshConnection = false;

  for (;;) {
    attempt += 1;
    let response;
    let answer;
    try {
      const reqOptions = {
        method,
        headers,
        body,
        redirect: "error",
        signal: AbortSignal.timeout(timeoutMs),
      };
      response = useFreshConnection
        ? await freshImpl(targetUrl, { method, headers, body, timeoutMs })
        : await fetchImpl(targetUrl, reqOptions);
      try {
        answer = await response.json();
      } catch (bodyError) {
        if (response.status === 429 || TRANSIENT_STATUSES.has(response.status)) {
          answer = null;
        } else {
          throw bodyError;
        }
      }
    } catch (error) {
      const isTransient = isTransientFetchError(error);
      const canRetry = retryMode === "idempotent" && isTransient && attempt < maxAttempts;
      if (canRetry) {
        const wait = backoffDelayMs(attempt - 1, baseDelayMs);
        if (Date.now() + wait <= giveUpAt) {
          useFreshConnection = true;
          const reason = extractErrorCode(error) || error?.name || "network_error";
          logError(`Transient request error on ${label} (attempt ${attempt}/${maxAttempts}): ${reason}; retrying on fresh connection in ${wait}ms`);
          await sleepImpl(wait);
          continue;
        }
      }
      const code = extractErrorCode(error) || error?.message || "network_error";
      const suffix =
        retryMode === "rate_limit_only" && isTransient
          ? " (not auto-retried to avoid duplicating an ambiguously accepted batch)"
          : "";
      const err = new Error(`Request to ${label} failed after ${attempt} attempt(s): ${code}${suffix}`);
      err.cause = error;
      throw err;
    }

    if (response.status === 429) {
      const retry = response.headers.get("Retry-After");
      const message = answer?.error?.message ?? "Benchmark request rate limit reached.";
      const wait = parseRetryAfterMs(retry);
      const canRetry429 = (retryMode === "idempotent" || retryMode === "rate_limit_only") && attempt < maxAttempts;
      if (canRetry429 && Date.now() + wait <= giveUpAt) {
        await sleepImpl(wait);
        continue;
      }
      throw new Error(retry ? `${message} (Retry-After: ${retry})` : message);
    }

    if (retryMode === "idempotent" && TRANSIENT_STATUSES.has(response.status) && attempt < maxAttempts) {
      const wait = backoffDelayMs(attempt - 1, baseDelayMs);
      if (Date.now() + wait <= giveUpAt) {
        logError(`Transient HTTP ${response.status} on ${label} (attempt ${attempt}/${maxAttempts}); retrying in ${wait}ms`);
        await sleepImpl(wait);
        continue;
      }
    }

    if (!response.ok) {
      throw new Error(answer?.error?.message ?? `Benchmark service returned HTTP ${response.status}`);
    }
    return answer;
  }
}

const { PORT, QUERY, MODE, BENCHMARK_URL, ENGINE_NAME, NAME, TEAM_NAME, EMAIL, RESUME } = process.env;
const contract = "agent-search/1";
const engine = `http://127.0.0.1:${PORT}`;
const limits = { "/find": 65536, "/inspect": 65536, "/open": 262144 };

async function callEngine({ callId, path, body, timeoutMs, maxBytes }) {
  const started = performance.now();
  let outcome;
  try {
    if (!Object.hasOwn(limits, path)) throw new Error("Unknown engine path");
    const response = await fetch(engine + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      redirect: "manual",
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (response.status >= 300 && response.status < 400) {
      void response.body?.cancel().catch(() => {});
      return { callId, ms: Math.round(performance.now() - started), failure: "redirect" };
    }
    const chunks = [];
    let size = 0;
    for await (const chunk of response.body ?? []) {
      size += chunk.length;
      if (size > Math.min(maxBytes, limits[path])) {
        outcome = { failure: "too_large" };
        break;
      }
      chunks.push(chunk);
    }
    if (!outcome) {
      try {
        outcome = { body: JSON.parse(Buffer.concat(chunks).toString("utf8")) };
      } catch {
        outcome = { failure: "invalid_json" };
      }
    }
  } catch (error) {
    outcome = { failure: error.name === "TimeoutError" ? "timeout" : "unreachable" };
  }
  return { callId, ms: Math.round(performance.now() - started), ...outcome };
}

async function checkEngine() {
  async function check(path, fields) {
    const { body, failure } = await callEngine({ path, body: { contract, ...fields }, timeoutMs: 20000, maxBytes: limits[path] });
    if (failure || !body || body.error) throw new Error(`${path}: ${failure ?? "expected a successful JSON reply"}`);
    return body;
  }
  const { results } = await check("/find", { query: QUERY, role: null, freshness: null });
  const url = results?.[0]?.url;
  if (!Array.isArray(results) || !URL.canParse(url) || !["http:", "https:"].includes(new URL(url).protocol)) {
    throw new Error("/find: expected a result with an HTTP(S) URL; try another QUERY");
  }
  const { outline, warnings } = await check("/inspect", { url, query: QUERY });
  const slice = outline?.[0];
  if (!Array.isArray(outline) || !Array.isArray(warnings) || typeof slice?.slice_id !== "string" || !slice.slice_id) {
    throw new Error("/inspect: expected at least one slice and a warnings array");
  }
  const opened = await check("/open", { url, slice_id: slice.slice_id });
  if (opened.slice_id !== slice.slice_id || typeof opened.content !== "string" || !Array.isArray(opened.warnings)) {
    throw new Error("/open: expected the requested slice ID, content and a warnings array");
  }
  console.log("Engine smoke check passed.");
}

async function play() {
  const service = new URL(BENCHMARK_URL);
  const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(service.hostname);
  if (service.protocol !== "https:" && !(service.protocol === "http:" && loopback)) {
    throw new Error("BENCHMARK_URL must use HTTPS unless it points to a loopback host");
  }
  let runKey;
  async function request(path, data, retryMode = "none") {
    return requestWithRetry(new URL(path, service).toString(), {
      method: data === undefined ? "GET" : "POST",
      headers: {
        "Content-Type": "application/json",
        ...(runKey && { Authorization: `Bearer ${runKey}` }),
      },
      body: data === undefined ? undefined : JSON.stringify(data),
      retryMode,
      timeoutMs: 30000,
      label: path,
    });
  }

  let runId;
  if (RESUME) {
    if (!/^[\w-]+\.[\w-]+$/.test(RESUME)) throw new Error("RESUME must be the private id.key handle");
    [runId, runKey] = RESUME.split(".");
  } else {
    const name = NAME.trim();
    if (!name || name.length > 60) throw new Error("NAME must be 1 to 60 characters");
    const teamName = TEAM_NAME.trim();
    if (!teamName || teamName.length > 80) throw new Error("TEAM_NAME must be 1 to 80 characters");
    ({ runId, runKey } = await request("/v1/runs", {
      name, teamName, email: EMAIL.trim().toLowerCase(), engineName: ENGINE_NAME, builtOn: [], kind: MODE, contract, event: "flame",
    }));
  }
  const path = `/v1/runs/${encodeURIComponent(runId)}`;
  console.log(`Resume handle (keep private): ${runId}.${runKey}`);
  console.log(`Result (keep private): ${new URL(`/run#${runId}.${runKey}`, service)}`);

  const started = new Set();
  let replies = [];
  let wake;
  let last;
  for (;;) {
    const batch = replies.slice();
    const batchIds = new Set(batch.map((r) => r.callId));
    let step;
    try {
      // Never auto-replay a non-empty reply batch on ambiguous TLS/socket/5xx errors;
      // only retry explicit HTTP 429 rate limits when replies are present.
      const stepRetryMode = batch.length === 0 ? "idempotent" : "rate_limit_only";
      step = await request(path + "/steps", { replies: batch }, stepRetryMode);
    } catch (error) {
      if (replies.length) {
        throw new Error(`${error.message} (${replies.length} pending repl${replies.length === 1 ? "y" : "ies"} preserved in memory; resume this run using the same private handle.)`);
      }
      throw error;
    }
    if (batchIds.size) {
      replies = replies.filter((r) => !batchIds.has(r.callId));
    }
    const place = step.place === null ? "" : `, place ${step.place} in line`;
    const progress = `${step.state}${place}: ${step.progress.done} of ${step.progress.total} tasks played`;
    if (progress !== last) console.log(last = progress);
    if (step.state !== "queued" && step.state !== "running") break;
    for (const call of step.calls) {
      if (started.has(call.callId)) continue;
      started.add(call.callId);
      void callEngine(call).then((reply) => {
        replies.push(reply.failure === "redirect" ? { ...reply, failure: "unreachable" } : reply);
        wake?.abort();
      });
    }
    if (!replies.length) {
      wake = new AbortController();
      await sleep(step.pollAfterMs, undefined, { signal: wake.signal }).catch((error) => {
        if (error.name !== "AbortError") throw error;
      });
    }
  }
  for (;;) {
    const view = await request(path, undefined, "idempotent");
    if (view.state === "graded" || view.state === "void") {
      try {
        const saved = saveBenchmarkReport(view);
        console.log(`Saved sanitized report: ${saved.jsonPath} and ${saved.mdPath}`);
      } catch (err) {
        console.error(`Warning: failed to save local benchmark report: ${err.message}`);
      }
      if (view.result) console.log(`solved ${view.result.solved} of ${view.result.total}`);
      if (view.state === "void") throw new Error("The benchmark run was void");
      return;
    }
    await sleep(2000);
  }
}

async function fetchReport() {
  const service = new URL(BENCHMARK_URL);
  const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(service.hostname);
  if (service.protocol !== "https:" && !(service.protocol === "http:" && loopback)) {
    throw new Error("BENCHMARK_URL must use HTTPS unless it points to a loopback host");
  }
  if (!RESUME || !/^[\w-]+\.[\w-]+$/.test(RESUME)) {
    throw new Error("RESUME must be the private id.key handle");
  }
  const [runId, runKey] = RESUME.split(".");
  const path = `/v1/runs/${encodeURIComponent(runId)}`;
  const view = await requestWithRetry(new URL(path, service).toString(), {
    method: "GET",
    headers: { Accept: "application/json", Authorization: `Bearer ${runKey}` },
    retryMode: "idempotent",
    timeoutMs: 30000,
    label: path,
  });
  if (!view || typeof view !== "object") {
    throw new Error("Benchmark service returned an invalid report payload");
  }
  const saved = saveBenchmarkReport(view);
  console.log(`Saved sanitized report: ${saved.jsonPath} and ${saved.mdPath}`);
  if (view.result && typeof view.result.solved === "number" && typeof view.result.total === "number") {
    console.log(`solved ${view.result.solved} of ${view.result.total}`);
  }
}

try {
  if (MODE === "check") {
    await checkEngine();
  } else if (MODE === "fetch") {
    await fetchReport();
  } else {
    await play();
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
JS
