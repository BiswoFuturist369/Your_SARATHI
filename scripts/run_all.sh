#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

for arg in "$@"; do
  case "$arg" in
    --headed) export PLAYWRIGHT_HEADED=true; export PLAYWRIGHT_SLOW_MO_MS=250 ;;
    --replay) export LLM_MODE=replay ;;
  esac
done

echo "Starting Rajya Parivahan Sewa (Demo) Portal on http://127.0.0.1:8001 ..."
.venv/bin/python portal/app.py &
PORTAL_PID=$!

echo "Starting Sarathi Agent Backend + Citizen App on http://127.0.0.1:8000 ..."
.venv/bin/python agent/main.py &
AGENT_PID=$!

echo "Citizen App  : http://127.0.0.1:8000"
echo "Legacy Portal: http://127.0.0.1:8001"
echo "Eval Report  : http://127.0.0.1:8000/eval-report"

trap 'kill $PORTAL_PID $AGENT_PID 2>/dev/null || true' EXIT INT TERM
wait
