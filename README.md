# Hack the Flame 2.0 — AI-Agent Search Engine

A single cross-platform Python backend (**Windows 10/11** and **macOS**) implementing the official
Hack the Flame 2.0 **`agent-search/1`** HTTP contract so AI agents get compact, ranked, verified
evidence instead of whole-page dumps.

- **Official event:** https://hack.produck.dev/flame
- **Official benchmark spec:** https://hack.produck.dev/flame/benchmark
- **Leaderboard:** https://bench.hack.produck.dev/board/flame
- **Detailed Milestone 1 analysis:** [docs/milestone-1-analysis.md](docs/milestone-1-analysis.md)

---

## Current Status (Milestone 1 — Foundation)

| Component | Status |
| --- | --- |
| Official `agent-search/1` Pydantic schemas | Implemented & tested |
| `GET /health` endpoint | Implemented & tested |
| `POST /find` contract validation & error envelope | Wired (returns HTTP `501` `unsupported` until Milestone 2) |
| `POST /inspect` contract validation & error envelope | Wired (returns HTTP `501` `unsupported` until Milestone 3) |
| `POST /open` contract validation & error envelope | Wired (returns HTTP `501` `unsupported` until Milestone 4) |
| Credential redaction (`account` never logged) | Implemented & tested |
| Official byte-limit & token estimation helpers | Implemented & tested |
| Windows & macOS setup/run scripts | Created (Windows untested on this macOS host) |
| Live search, fetching, slicing, Playwright | Planned for Milestones 2–4 |

---

## Project Structure

```text
Hack-the-flame/
├── app/
│   ├── __init__.py
│   ├── config.py                  # Cross-platform Pydantic Settings (pathlib, UTF-8)
│   ├── main.py                    # FastAPI app factory, error handlers, GET /health
│   ├── api/
│   │   ├── routes/
│   │   │   ├── find.py            # POST /find (Milestone 1 contract shell)
│   │   │   ├── inspect.py         # POST /inspect (Milestone 1 contract shell)
│   │   │   └── open.py            # POST /open (Milestone 1 contract shell)
│   │   └── schemas/
│   │       └── contract.py        # Official agent-search/1 request/response models
│   └── utils/
│       ├── limits.py              # 64 KiB / 256 KiB UTF-8 byte checks & token estimator
│       └── logging.py             # UTF-8 logging with secret/account redaction
├── benchmarks/
│   ├── README.md
│   └── run-benchmark.sh           # Official Hack the Flame runner (reference copy)
├── data/                          # Local runtime cache/storage (gitignored)
├── docs/
│   └── milestone-1-analysis.md    # Spec analysis, task mapping, dependency matrix
├── logs/                          # Runtime logs (gitignored)
├── scripts/
│   ├── setup_windows.bat
│   ├── run_windows.bat
│   ├── setup_mac.sh
│   ├── run_mac.sh
│   └── smoke_test.py              # Cross-platform live server smoke check
├── tests/
│   ├── conftest.py
│   ├── test_config.py
│   ├── test_contract_schemas.py
│   ├── test_endpoints.py
│   └── test_health.py
├── .env.example
├── .gitignore
├── pyproject.toml
├── requirements.txt
├── server.py                      # Universal CLI entry point (python server.py --port ...)
└── README.md
```

---

## Prerequisites

- **Python 3.11+** (same codebase on Windows 10/11 and macOS Apple Silicon or Intel)
- **No Docker required**, **no GPU required**, **no external LLM API key required** for the core pipeline
- **Node.js 22+ and Bash** *(only when running `benchmarks/run-benchmark.sh` in later milestones)*

---

## Setup & Run — macOS

```bash
chmod +x scripts/setup_mac.sh scripts/run_mac.sh
./scripts/setup_mac.sh
./scripts/run_mac.sh
```

Or run manually with the virtual environment:

```bash
.venv/bin/python server.py --host 127.0.0.1 --port 8000
```

---

## Setup & Run — Windows 10/11 (Command Prompt / PowerShell)

```bat
scripts\setup_windows.bat
scripts\run_windows.bat
```

Or run manually with the virtual environment:

```bat
.venv\Scripts\python.exe server.py --host 127.0.0.1 --port 8000
```

---

## Environment Configuration

Setup copies `.env.example` to `.env` if `.env` does not exist. Key variables:

| Variable | Default | Description |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | Bind interface |
| `PORT` | `8000` | Server port (use `8787` with `run-benchmark.sh`) |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `DATA_DIR` | `data` | Local cache/SQLite folder (relative to project root) |
| `LOG_DIR` | `logs` | Local UTF-8 log folder |
| `REQUEST_TIMEOUT_SECONDS` | `15` | Default outbound HTTP fetch timeout (M2+) |

All API keys (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `BRAVE_SEARCH_API_KEY`, `TAVILY_API_KEY`) are optional and commented out in `.env.example`.

---

## API Endpoints (`agent-search/1`)

Server default: `http://127.0.0.1:8000` · OpenAPI docs: `http://127.0.0.1:8000/docs`

### `GET /health`
Returns server status, contract version, platform, Python version, UTC timestamp, and per-endpoint implementation status.

### `POST /find`
Request: `{ "contract": "agent-search/1", "query": "...", "role": null, "freshness": null, "source?": { "search_url": "..." }, "account?": { ... } }`
Max reply size: **64 KiB**. Milestone 1 status: validates payload, returns HTTP `501` `{ "error": { "code": "unsupported", "message": "..." } }`.

### `POST /inspect`
Request: `{ "contract": "agent-search/1", "url": "https://...", "query": "...", "account?": { ... } }`
Max reply size: **64 KiB**. Milestone 1 status: validates payload, returns HTTP `501` `unsupported`.

### `POST /open`
Request: `{ "contract": "agent-search/1", "url": "https://...", "slice_id": "...", "account?": { ... } }`
Max reply size: **256 KiB**. Milestone 1 status: validates payload, returns HTTP `501` `unsupported`.

> Trailing-slash redirects are disabled (`redirect_slashes=False`) because the benchmark treats any `3xx` redirect as a failure.

---

## Running Tests & Smoke Check

### Offline pytest suite (macOS / Linux)
```bash
.venv/bin/python -m pytest
```

### Offline pytest suite (Windows)
```bat
.venv\Scripts\python.exe -m pytest
```

### Live smoke check (with the server running in another terminal)
```bash
# macOS
.venv/bin/python scripts/smoke_test.py --base-url http://127.0.0.1:8000

# Windows
.venv\Scripts\python.exe scripts\smoke_test.py --base-url http://127.0.0.1:8000
```

---

## Troubleshooting

- **`Python 3.11+ not found`:** Install Python 3.11+ (`brew install python@3.11` on macOS, or python.org installer on Windows with *Add Python to PATH* checked).
- **Port already in use:** Override with `PORT=8787 ./scripts/run_mac.sh` (macOS) or `set PORT=8787 && scripts\run_windows.bat` (Windows).
- **`/find` returns HTTP `501`:** Expected in Milestone 1. Live search, inspection, and extraction arrive in Milestones 2–4.

---

## Known Limitations

- Search, webpage fetching, dynamic JS rendering, PDF/table parsing, freshness checking, and prompt-injection filtering are **not implemented yet** in Milestone 1.
- Windows batch scripts have been carefully authored for Windows 10/11 but have **not yet been executed on a Windows machine**.
- The exact query/response shape of benchmark `source.search_url` endpoints is not documented publicly and will be verified on the first practice run.
