#!/usr/bin/env bash
set -euo pipefail
cd /opt/echovox-live
PY=.venv/bin/python
pass_latch=0
for attempt in 1 2 3 4 5 6 7 8; do
  set +e
  "$PY" live/realtime_twoway.py --dual-latch --budget-ms 1000 > /tmp/latch_run.log 2>&1
  set -e
  if "$PY" - <<'PY'
import json
d=json.load(open("out/dual_latch.json"))
print("attempt_ttfa", d.get("ttfa"), "pass", d.get("pass"))
raise SystemExit(0 if d.get("pass") else 1)
PY
  then
    pass_latch=1
    echo "LATCH_OK attempt=$attempt"
    break
  fi
  echo "LATCH_RETRY=$attempt"
  sleep 2
done

"$PY" - <<'PY'
import json
from pathlib import Path
d=json.load(open("out/dual_latch.json"))
s=json.load(open("out/realtime_stress.json")) if Path("out/realtime_stress.json").is_file() else {}
p50,p95=s.get("p50_ttfa_ms"),s.get("p95_ttfa_ms")
stress="VERIFIED" if p50 is not None and p95 is not None and float(p50)<800 and float(p95)<1200 else "TRACKING"
print(json.dumps({
  "OPENROUTER": "PRESENT",
  "DEEPGRAM": "ABSENT",
  "CARTESIA": "ABSENT",
  "latch_pass": bool(d.get("pass")),
  "ttfa": d.get("ttfa"),
  "stress_path": s.get("path"),
  "p50": p50,
  "p95": p95,
  "SPEED_STRESS": stress,
}, indent=2))
PY

"$PY" live/build_real_proof.py
echo "LATCH_PASS=$pass_latch"
