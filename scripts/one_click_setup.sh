#!/usr/bin/env bash
# EchoVox Live one-click setup — timed SETUP / BOOT / ACTIVE
set -euo pipefail
ROOT="${ECHOVOX_LIVE_ROOT:-/opt/echovox-live}"
cd "$ROOT"
export ECHOVOX_LIVE_ROOT="$ROOT"

T0=$(date +%s)
echo "=== EchoVox Live one-click setup ==="
echo "ROOT=$ROOT"

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q fastapi uvicorn cryptography pydantic httpx websockets python-multipart 2>/dev/null || pip install -q fastapi uvicorn cryptography pydantic websockets python-multipart
pip install -q sounddevice numpy 2>/dev/null || true
# PyAudioWPatch is Windows-only; skip on Linux VPS lab

mkdir -p .secrets out/runtime docs dashboard/static live scripts
chmod 700 .secrets 2>/dev/null || true
touch .env
chmod 600 .env 2>/dev/null || true

T1=$(date +%s)
SETUP_SECONDS=$((T1 - T0))

# Boot dashboard
pkill -f "dashboard/app.py" 2>/dev/null || true
pkill -f "uvicorn.*8787" 2>/dev/null || true
sleep 0.3
T2=$(date +%s)
nohup .venv/bin/python dashboard/app.py serve --host 127.0.0.1 --port 8787 \
  > out/runtime/dashboard.log 2>&1 &
echo $! > out/runtime/dashboard.pid

# Wait for health
ACTIVE_URL="http://127.0.0.1:8787"
ok=0
for i in $(seq 1 40); do
  if curl -fsS "$ACTIVE_URL/api/health" >/dev/null 2>&1; then
    ok=1
    break
  fi
  sleep 0.25
done
T3=$(date +%s)
BOOT_SECONDS=$((T3 - T2))

echo "SETUP_SECONDS=$SETUP_SECONDS"
echo "BOOT_SECONDS=$BOOT_SECONDS"
echo "ACTIVE_URL=$ACTIVE_URL"
if [[ "$ok" -eq 1 ]]; then
  echo "STATUS=READY_ADD_KEYS"
  .venv/bin/python -m dashboard.app doctor || true
  exit 0
fi
echo "STATUS=BOOT_TIMEOUT"
echo "See out/runtime/dashboard.log"
exit 1
