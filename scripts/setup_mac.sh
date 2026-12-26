#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "=== Hack the Flame 2.0 - macOS Setup ==="

PYTHON_CMD=""
for candidate in python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      PYTHON_CMD="$candidate"
      break
    fi
  fi
done

if [[ -z "$PYTHON_CMD" ]]; then
  echo "[ERROR] Python 3.11 or newer was not found on PATH." >&2
  echo "        Install via Homebrew (brew install python@3.11) or https://www.python.org/downloads/macos/." >&2
  exit 1
fi

PY_VER="$("$PYTHON_CMD" -c 'import sys; print(sys.version.split()[0])')"
echo "Using Python ${PY_VER} (${PYTHON_CMD})"

if [[ ! -x ".venv/bin/python" ]]; then
  echo "Creating virtual environment at .venv ..."
  "$PYTHON_CMD" -m venv .venv
else
  echo "Existing virtual environment found at .venv"
fi

echo "Upgrading pip and installing dependencies from requirements.txt ..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

if [[ ! -f ".env" ]]; then
  if [[ -f ".env.example" ]]; then
    cp ".env.example" ".env"
    echo "Created .env from .env.example"
  else
    echo "[ERROR] .env.example not found." >&2
    exit 1
  fi
else
  echo "Existing .env found (leaving untouched)."
fi

echo "Validating configuration ..."
.venv/bin/python -c "from app.config import get_settings; s = get_settings(); s.ensure_directories(); print(f'Config OK: {s.host}:{s.port} ({s.contract_version})')"

echo
echo "Setup complete! Start the server with:"
echo "  ./scripts/run_mac.sh"
