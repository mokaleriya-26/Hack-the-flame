#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

if [[ ! -x ".venv/bin/python" ]]; then
  echo "[ERROR] Virtual environment not found. Run ./scripts/setup_mac.sh first." >&2
  exit 1
fi

if ! .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
  echo "[ERROR] Python 3.11+ is required inside .venv. Recreate it with ./scripts/setup_mac.sh." >&2
  exit 1
fi

if [[ ! -f ".env" ]]; then
  if [[ -f ".env.example" ]]; then
    cp ".env.example" ".env"
    echo "Created .env from .env.example"
  else
    echo "[WARNING] Neither .env nor .env.example found; using built-in defaults." >&2
  fi
fi

CFG_LINE="$(.venv/bin/python -c "from app.config import get_settings; s = get_settings(); s.ensure_directories(); print(f'{s.host}|{s.port}')")"
CFG_HOST="${CFG_LINE%%|*}"
CFG_PORT="${CFG_LINE#*|}"

HOST="${HOST:-$CFG_HOST}"
PORT="${PORT:-$CFG_PORT}"

echo "=== Starting Hack the Flame 2.0 Agent Search Engine ==="
echo "Server URL:       http://${HOST}:${PORT}"
echo "Health-check URL: http://${HOST}:${PORT}/health"
echo

exec .venv/bin/python server.py --host "$HOST" --port "$PORT"
