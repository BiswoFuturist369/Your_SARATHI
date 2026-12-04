#!/usr/bin/env bash
set -euo pipefail

cd /app

echo "[Render Boot] Ensuring ML-DSA-65 keys & seeded demo databases..."
python scripts/gen_keys.py
python scripts/reset_demo.py

echo "[Render Boot] Starting internal Mock Legacy Portal on 127.0.0.1:8001..."
python portal/app.py &
PORTAL_PID=$!

for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8001/ >/dev/null; then
    echo "[Render Boot] Mock Portal is ready."
    break
  fi
  sleep 0.5
done

echo "[Render Boot] Starting Sarathi FastAPI Backend on 0.0.0.0:${PORT:-8000}..."
exec uvicorn agent.main:app --host 0.0.0.0 --port "${PORT:-8000}"
