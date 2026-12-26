# Benchmarks

Official Hack the Flame 2.0 benchmark runner and notes.

- **Official specification:** https://hack.produck.dev/flame/benchmark
- **Leaderboard:** https://bench.hack.produck.dev/board/flame
- **Event page:** https://hack.produck.dev/flame
- **Contract version:** `agent-search/1`

## Reference runner

`run-benchmark.sh` is downloaded from `https://hack.produck.dev/flame/run-benchmark.sh`.
It requires **Bash** and **Node.js 22+**.

> Note: In **Milestone 1**, `/find`, `/inspect`, and `/open` intentionally return HTTP `501`
> (`error.code = "unsupported"`). `run-benchmark.sh` in `MODE=check` will start passing once
> Milestones 2–4 implement live search, inspection, and slice extraction.

## Running local check (Milestone 4+)

```bash
export ENGINE_CMD=".venv/bin/python server.py --port 8787"
export PORT=8787
export QUERY="A query your engine can answer"
bash benchmarks/run-benchmark.sh
```

On Windows, run from **Git Bash** (or WSL) with:

```bash
export ENGINE_CMD=".venv/Scripts/python.exe server.py --port 8787"
export PORT=8787
export QUERY="A query your engine can answer"
bash benchmarks/run-benchmark.sh
```
