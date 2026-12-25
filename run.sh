#!/usr/bin/env bash
# One command: install dependencies if needed, build the UI if needed, serve on one port.
# ./run.sh check  verifies the Claude key without spending tokens.
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8000}"

if [[ -f .env ]]; then set -a; source .env; set +a; fi

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11+ is required (set PYTHON=/path/to/python)." >&2; exit 1; }
[[ -d .venv ]] || "$PY" -m venv .venv
if [[ ! -f .venv/.installed || backend/requirements.txt -nt .venv/.installed ]]; then
  .venv/bin/python -m pip install -q -r backend/requirements.txt
  touch .venv/.installed
fi

if [[ "${1:-}" == check ]]; then exec .venv/bin/python -m backend.check_key; fi

if [[ ! -f backend/static/index.html || -n "$(find frontend -path frontend/node_modules -prune -o -type f -newer backend/static/index.html -print | head -1)" ]]; then
  command -v npm >/dev/null || { echo "Node.js with npm is required to build the UI." >&2; exit 1; }
  (cd frontend && npm install --no-audit --no-fund && npm run build)
fi

echo "P&ID Workbench: http://localhost:$PORT"
exec .venv/bin/python -m uvicorn backend.main:app --host "${HOST:-127.0.0.1}" --port "$PORT"
