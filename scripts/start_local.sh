#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -f ".env" && -f ".env.example" ]]; then
  cp ".env.example" ".env"
  echo "[JAgent] Copied .env.example -> .env (please fill in your LLM/MCP API keys)"
fi

PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
  done
}
trap cleanup EXIT INT TERM

echo "[JAgent] Starting PES backend on http://127.0.0.1:8021 ..."
uv run python -m jagent.pes &
PIDS+=($!)

echo "[JAgent] Starting Vite frontend on http://127.0.0.1:5273 ..."
npm --prefix ui-admin run dev &
PIDS+=($!)

echo ""
echo "JAgent v1.0 is running:"
echo "  Workbench : http://127.0.0.1:5273/"
echo "  PES API   : http://127.0.0.1:8021/"
echo "Press Ctrl+C to stop."
echo ""

wait
