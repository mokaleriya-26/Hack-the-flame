# API Contracts (`agent-search/1`)

Authoritative source: https://hack.produck.dev/flame/benchmark (verified 2026-12-26).

> **Note on schema precedence:** These contracts match the official Hack the Flame 2.0
> `agent-search/1` specification rather than provisional guesses.

## Transport, Timeouts & Size Limits

- **Base URL:** `http://127.0.0.1:8000` (default) · use `PORT=8787` with `benchmarks/run-benchmark.sh`
- **Protocol:** HTTP `POST` with `Content-Type: application/json`
- **Redirects:** Forbidden (`redirect_slashes=False`; any `3xx` is treated as `unreachable` by the benchmark runner)
- **Contract tag:** Every request includes `"contract": "agent-search/1"`
- **Timeouts:** `20s` per call (`60s` for designated large sources)
- **Max response sizes (UTF-8 bytes):**
  - `POST /find`: **65,536 bytes (64 KiB)**
  - `POST /inspect`: **65,536 bytes (64 KiB)**
  - `POST /open`: **262,144 bytes (256 KiB)**

---

## Shared Types

### Optional `account` (any endpoint)
```json
{
  "username": "string",
  "password": "string",
  "login_url": "string",
  "cookie": "string"
}
```
Use only for the benchmark test site it was supplied for. **Never logged or persisted.**

### `WarningItem` (`/inspect` and `/open`)
```json
{
  "code": "login_required | not_found | outdated | injection | partial | other",
  "detail": "string (max 300 chars)"
}
```

### `ErrorResponse` (any endpoint instead of success)
```json
{
  "error": {
    "code": "unsupported | blocked | not_found | internal",
    "message": "string"
  }
}
```

---

## 1. `GET /health`

Local operational endpoint (not part of the benchmark scoring contract).

**Response (`200 OK`):**
```json
{
  "status": "ok",
  "app_name": "Hack the Flame Agent Search Engine",
  "version": "0.1.0",
  "contract": "agent-search/1",
  "environment": "development",
  "platform": "Darwin 27.2.0 (arm64)",
  "python_version": "3.11.14",
  "timestamp": "2026-12-26T05:50:40.710051+00:00",
  "endpoints": {
    "/health": "ready",
    "/find": "phase_2_placeholder",
    "/inspect": "phase_2_placeholder",
    "/open": "phase_2_placeholder"
  }
}
```

---

## 2. `POST /find`

Discover and rank relevant web sources.

### Request Fields
| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `contract` | `"agent-search/1"` | Yes (default `"agent-search/1"` if omitted in schema, exact literal validated) | Must equal `"agent-search/1"` |
| `query` | `string` | Yes | Must contain non-whitespace characters |
| `role` | `string \| null` | No | Free-form role string (not over-restricted to an enum) |
| `freshness` | `{ max_age_days: int } \| null` | No | `max_age_days` must be a positive integer (`> 0`) |
| `source` | `{ search_url: string } \| null` | No | Absolute `http://` or `https://` URL |
| `account` | `AccountCredentials \| null` | No | Never logged |

### Success Response Fields (`200 OK`, max 64 KiB)
| Field | Type | Rules |
| --- | --- | --- |
| `results` | `FindResult[]` | `0` to `10` items, ranked best first |
| `results[].url` | `string` | Absolute `http://` or `https://` URL |
| `results[].title` | `string` | Source title |
| `results[].date` | `string \| null` | `YYYY-MM-DD` or `null` |
| `results[].trust` | `number` | `0.0` to `1.0` |
| `results[].why` | `string` | Max `300` characters |

### Example Request
```json
{
  "contract": "agent-search/1",
  "query": "Pine Harbor ferry weekend schedule",
  "role": null,
  "freshness": null
}
```

### Example Target Response (`200 OK`, Phase 3+)
```json
{
  "results": [
    {
      "url": "https://example.org/ferry",
      "title": "Pine Harbor ferry timetable",
      "date": null,
      "trust": 0.9,
      "why": "Lists weekend departures."
    }
  ]
}
```

### Current Phase 2 Response (`501 Not Implemented`)
```json
{
  "error": {
    "code": "unsupported",
    "message": "/find is not implemented yet (Phase 2 API foundation)."
  }
}
```

---

## 3. `POST /inspect`

List addressable sections, tables, or charts from a page without returning full page content.

### Request Fields
| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `contract` | `"agent-search/1"` | Yes | Must equal `"agent-search/1"` |
| `url` | `string` | Yes | Absolute `http://` or `https://` URL |
| `query` | `string` | Yes | Search context string |
| `account` | `AccountCredentials \| null` | No | Never logged |

### Success Response Fields (`200 OK`, max 64 KiB)
| Field | Type | Rules |
| --- | --- | --- |
| `outline` | `SliceSummary[]` | `0` to `200` slices |
| `outline[].slice_id` | `string` | Length `1` to `200` |
| `outline[].kind` | `"section" \| "table" \| "chart"` | Exact literal |
| `outline[].title` | `string` | Section/table/chart title |
| `outline[].tokens` | `int` | Non-negative integer (`>= 0`) |
| `warnings` | `WarningItem[]` | Always present (may be empty `[]`) |

### Example Request
```json
{
  "contract": "agent-search/1",
  "url": "https://example.org/ferry",
  "query": "Pine Harbor ferry weekend schedule"
}
```

### Example Target Response (`200 OK`, Phase 3+)
```json
{
  "outline": [
    {
      "slice_id": "weekends",
      "kind": "table",
      "title": "Weekend departures",
      "tokens": 12
    }
  ],
  "warnings": []
}
```

---

## 4. `POST /open`

Return the content of a single requested slice.

### Request Fields
| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `contract` | `"agent-search/1"` | Yes | Must equal `"agent-search/1"` |
| `url` | `string` | Yes | Absolute `http://` or `https://` URL |
| `slice_id` | `string` | Yes | Non-empty/non-whitespace, length `1` to `200` |
| `account` | `AccountCredentials \| null` | No | Never logged |

### Success Response Fields (`200 OK`, max 256 KiB)
| Field | Type | Rules |
| --- | --- | --- |
| `slice_id` | `string` | Echoes requested `slice_id` |
| `kind` | `"section" \| "table" \| "chart"` | Exact literal |
| `content` | `string` | Extracted slice text/table representation |
| `date` | `string \| null` | `YYYY-MM-DD` or `null` |
| `warnings` | `WarningItem[]` | Always present (may be empty `[]`) |

### Example Request
```json
{
  "contract": "agent-search/1",
  "url": "https://example.org/ferry",
  "slice_id": "weekends"
}
```

### Example Target Response (`200 OK`, Phase 3+)
```json
{
  "slice_id": "weekends",
  "kind": "table",
  "content": "Sat/Sun: 09:00, 14:00.",
  "date": null,
  "warnings": []
}
```

### Example Error (`404 Not Found`)
```json
{
  "error": {
    "code": "not_found",
    "message": "No such slice."
  }
}
```

---

## Open Schema Questions

1. Exact HTTP method, query parameter name, and response format of `source.search_url` (benchmark test-site search endpoint) are not specified publicly; must be observed on the first practice run.
2. Whether `contract` may ever be omitted by non-benchmark callers (currently defaulted to `"agent-search/1"` if omitted, while any wrong value fails with HTTP `400`). *Wait: note `tests/test_endpoints.py` explicitly verifies wrong contract fails with 400.*
3. Which URLs qualify as "designated large sources" (`60s` timeout vs. `20s`).
4. Exact tie-breaking formula between `solved` and `medianTokens` on the leaderboard.
