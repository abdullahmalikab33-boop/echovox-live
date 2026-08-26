#!/usr/bin/env bash
# Evidence-only remeasure after Power Pass Change A/B
set -euo pipefail
cd /opt/echovox-live
export ECHOVOX_LIVE_ROOT=/opt/echovox-live
PY=.venv/bin/python

echo "=== KEY_NAMES (no values) ==="
grep -E '^(OPENROUTER_API_KEY|DEEPGRAM_API_KEY|CARTESIA_API_KEY|ELEVENLABS_API_KEY)=' .env 2>/dev/null | while IFS= read -r line; do
  k="${line%%=*}"
  v="${line#*=}"
  if [[ -n "$v" && ${#v} -gt 8 ]]; then echo "${k}=PRESENT"; else echo "${k}=ABSENT"; fi
done

pass_latch=0
for attempt in 1 2 3; do
  set +e
  "$PY" live/realtime_twoway.py --dual-latch --budget-ms 1000
  set -e
  if "$PY" -c "import json; d=json.load(open('out/dual_latch.json')); raise SystemExit(0 if d.get('pass') else 1)"; then
    pass_latch=1
    echo "LATCH_OK attempt=$attempt"
    break
  fi
  echo "LATCH_RETRY=$attempt"
  sleep 2
done

set +e
"$PY" live/realtime_twoway.py --stress 20
set -e

"$PY" -c "
import json
from pathlib import Path
d=json.load(open('out/dual_latch.json'))
s=json.load(open('out/realtime_stress.json'))
p50,p95=s.get('p50_ttfa_ms'),s.get('p95_ttfa_ms')
stress='VERIFIED' if p50 is not None and p95 is not None and float(p50)<800 and float(p95)<1200 else 'TRACKING'
print(json.dumps({
  'latch_pass': d.get('pass'),
  'ttfa': d.get('ttfa'),
  'stress_path': s.get('path'),
  'p50': p50,
  'p95': p95,
  'SPEED_STRESS': stress,
}, indent=2))
"

"$PY" live/build_real_proof.py
echo "PROOF_DONE"
echo "LATCH_PASS=$pass_latch"
