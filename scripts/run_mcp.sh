#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
TRANSPORT="${1:-stdio}"
.venv/bin/python -m mcp_server.server --transport "$TRANSPORT"
