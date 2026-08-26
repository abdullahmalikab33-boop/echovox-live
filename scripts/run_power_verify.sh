#!/bin/bash
set -euo pipefail
cd /opt/echovox-live
mkdir -p out/logs out/clone docs samples/real
export ECHOVOX_LIVE_ROOT=/opt/echovox-live
# Load env without printing secrets
set -a
# shellcheck disable=SC1091
source .env
set +a
.venv/bin/python live/power_verify.py --real 2>&1 | tee out/logs/power_verify.log
exit "${PIPESTATUS[0]}"
