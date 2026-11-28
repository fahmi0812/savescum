#!/usr/bin/env bash
set -euo pipefail

SPRITE_NAME="${SPRITE_NAME:-savescum}"
REPO_URL="${REPO_URL:-https://github.com/fahmi0812/savescum.git}"

if ! command -v sprite >/dev/null 2>&1; then
  echo "ERROR: 'sprite' CLI not found in PATH. Install Fly.io Sprites CLI first." >&2
  exit 1
fi

if ! command -v curl >/dev/null 2>&1; then
  echo "ERROR: 'curl' is required for Live Gate G6 smoke checks." >&2
  exit 1
fi

echo "[1/5] Checking Sprites CLI authentication..."
if ! sprite org list >/dev/null 2>&1 || ! sprite list >/dev/null 2>&1; then
  echo "Sprites CLI is not authenticated. Launching 'sprite login'..."
  sprite login
fi

echo "[2/5] Ensuring sprite '${SPRITE_NAME}' exists..."
if sprite list 2>/dev/null | grep -Eq "(^|[[:space:]])${SPRITE_NAME}([[:space:]]|$)" || sprite info -s "$SPRITE_NAME" >/dev/null 2>&1; then
  echo "Sprite '${SPRITE_NAME}' already exists."
else
  sprite create "$SPRITE_NAME" --skip-console --label hacksgiving
fi

echo "[3/5] Making sprite URL public..."
if ! sprite url update --auth public -s "$SPRITE_NAME" 2>/dev/null; then
  sprite config update --url-auth public -s "$SPRITE_NAME" || true
fi
sprite info -s "$SPRITE_NAME"

echo "[4/5] Cloning, installing, seeding golden state, creating SLOT 0, and registering service inside '${SPRITE_NAME}'..."
REMOTE_SCRIPT="$(cat <<EOF
set -euo pipefail
echo "Sprite host env: SPRITE_STORAGE_DRIVER=\${SPRITE_STORAGE_DRIVER:-unset}"
rm -rf ~/savescum && git clone ${REPO_URL} ~/savescum
cd ~/savescum && chmod +x bootstrap.sh
python3 -m venv .venv && .venv/bin/pip install --no-cache-dir -r requirements.txt
.venv/bin/python -c "from app.config import resolve_paths; from app.scenarios.registry import ensure_all_golden_seeded; ensure_all_golden_seeded(resolve_paths())"

if command -v sprite-env >/dev/null 2>&1; then
  if ! sprite-env checkpoints list 2>/dev/null | grep -q "savescum:slot0:golden"; then
    sprite-env checkpoints create --comment "savescum:slot0:golden"
  else
    echo "SLOT 0 (savescum:slot0:golden) already present."
  fi

  if sprite-env services list 2>/dev/null | grep -Eq '(^|[[:space:]"])savescum([[:space:]"]|\$)'; then
    sprite-env services delete savescum >/dev/null 2>&1 || true
  fi
  sprite-env services create savescum \
    --cmd /home/sprite/savescum/bootstrap.sh \
    --dir /home/sprite/savescum \
    --http-port 8080
  sprite-env services start savescum >/dev/null 2>&1 || true
else
  echo "WARNING: sprite-env not found inside Sprite; skipping SLOT 0 checkpoint and service registration." >&2
fi

echo "--- Active Zero-Secret Gateway Connectors ---"
curl -sS https://api.sprites.dev/v1/gateway/list || true
echo ""
EOF
)"

sprite exec -s "$SPRITE_NAME" --no-stdin -- bash -lc "$REMOTE_SCRIPT"

echo "[5/5] Extracting public URL and running Live Gate G6 smoke checks..."
INFO_OUT="$(sprite info -s "$SPRITE_NAME")"
PUBLIC_URL="$(printf '%s\n' "$INFO_OUT" | grep -Eo 'https://[A-Za-z0-9._-]+\.sprites\.app' | head -n 1 || true)"
if [[ -z "$PUBLIC_URL" ]]; then
  PUBLIC_URL="$(sprite url -s "$SPRITE_NAME" 2>/dev/null | grep -Eo 'https://[A-Za-z0-9._-]+\.sprites\.app' | head -n 1 || true)"
fi
if [[ -z "$PUBLIC_URL" ]]; then
  echo "ERROR: Unable to find https://*.sprites.app URL in 'sprite info -s ${SPRITE_NAME}'." >&2
  printf '%s\n' "$INFO_OUT" >&2
  exit 1
fi

echo "Waiting for ${PUBLIC_URL}/health to respond HTTP 200..."
HEALTH_JSON=""
for _attempt in $(seq 1 30); do
  if HEALTH_JSON="$(curl -fsS --max-time 10 "${PUBLIC_URL}/health" 2>/dev/null)"; then
    break
  fi
  sleep 2
done

if [[ -z "$HEALTH_JSON" ]]; then
  echo "ERROR: Live Gate G6 failed — ${PUBLIC_URL}/health did not become ready within 60s." >&2
  exit 1
fi

echo "GET /health -> 200 OK"
printf '%s\n' "$HEALTH_JSON"
python3 -c '
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True, f"Expected ok=True, got: {data}"
rt = data.get("runtime_mode")
drv = data.get("storage_driver")
rss = data.get("rss_mb")
boot = data.get("service_boot_id")
print(f"  runtime_mode={rt} storage_driver={drv} rss_mb={rss} service_boot_id={boot}")
' "$HEALTH_JSON"

ROOT_HTML="$(curl -fsS --max-time 10 "${PUBLIC_URL}/")"
if ! printf '%s' "$ROOT_HTML" | grep -qi "SAVESCUM"; then
  echo "ERROR: Live Gate G6 failed — GET / did not contain SAVESCUM HUD." >&2
  exit 1
fi
echo "GET / -> 200 OK (SAVESCUM HUD verified)"

ZERO_JSON="$(curl -fsS --max-time 10 "${PUBLIC_URL}/api/security/zero-secret")"
echo "GET /api/security/zero-secret -> 200 OK"
python3 -c '
import json, sys
data = json.loads(sys.argv[1])
env_hits = data.get("env_secret_hits")
disk_hits = data.get("disk_secret_hits")
connectors = data.get("gateway_connectors") or []
print(f"  env_secret_hits={env_hits} disk_secret_hits={disk_hits} gateway_connectors={len(connectors)}")
assert env_hits == 0 and disk_hits == 0, f"Zero-secret gate failed: {data}"
' "$ZERO_JSON"

echo ""
echo "============================================================"
echo "LIVE GATE G6 SMOKE CHECK PASSED"
echo "Google Form Public URL : ${PUBLIC_URL}/"
echo "Health Endpoint        : ${PUBLIC_URL}/health"
echo "Zero-Secret Endpoint   : ${PUBLIC_URL}/api/security/zero-secret"
echo "============================================================"
