#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_ROOT"

RUNTIME_MODE="${SAVESCUM_RUNTIME:-}"
if [[ -z "$RUNTIME_MODE" ]]; then
  if [[ -S "${SPRITE_API_SOCK:-/.sprite/api.sock}" ]]; then
    RUNTIME_MODE="live"
  else
    RUNTIME_MODE="local"
  fi
fi

if [[ "$RUNTIME_MODE" == "live" ]]; then
  if [[ -z "${SPRITE_STORAGE_DRIVER:-}" ]]; then
    export SPRITE_STORAGE_DRIVER="sbd"
  elif [[ "$SPRITE_STORAGE_DRIVER" != "sbd" ]]; then
    echo "WARN: SPRITE_STORAGE_DRIVER='${SPRITE_STORAGE_DRIVER}' (expected sbd); continuing" >&2
  fi
fi

if [[ ! -d ".venv" ]]; then
  python3 -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

if ! python3 -c "import fastapi, uvicorn, httpx, pydantic" >/dev/null 2>&1; then
  if command -v taskset >/dev/null 2>&1; then
    taskset -c 0,1 pip install --no-cache-dir -r requirements.txt
  else
    pip install --no-cache-dir -r requirements.txt
  fi
fi

python3 -c "from app.config import resolve_paths; from app.scenarios.registry import ensure_all_golden_seeded; ensure_all_golden_seeded(resolve_paths())"

if [[ "$RUNTIME_MODE" == "live" ]] && command -v sprite-env >/dev/null 2>&1; then
  if ! sprite-env checkpoints list 2>/dev/null | grep -q "savescum:slot0:golden"; then
    sprite-env checkpoints create --comment "savescum:slot0:golden"
  fi
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" --workers 1
