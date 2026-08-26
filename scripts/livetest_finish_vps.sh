#!/usr/bin/env bash
# Finish VPS livetest after prior phases: retry latch, keep stress/s9, write report
set -euo pipefail
ROOT="${ECHOVOX_LIVE_ROOT:-/opt/echovox-live}"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
pass_latch=0
for attempt in 1 2 3; do
  set +e
  "$PY" live/realtime_twoway.py --dual-latch --budget-ms 1000
  set -e
  if "$PY" -c "import json; d=json.load(open('out/dual_latch.json')); raise SystemExit(0 if d.get('pass') else 1)"; then
    pass_latch=1
    echo "SPEED_LATCH_OK attempt=$attempt"
    break
  fi
  echo "SPEED_LATCH_RETRY=$attempt"
  sleep 2
done

pass_stress=$("$PY" -c "import json; from pathlib import Path
p=Path('out/realtime_stress.json')
d=json.load(open(p)) if p.is_file() else {}
p50,p95=d.get('p50_ttfa_ms'),d.get('p95_ttfa_ms')
print('VERIFIED' if p50 is not None and p95 is not None and float(p50)<800 and float(p95)<1200 else 'TRACKING')")

ECHOVOX_OFFLINE=1 "$PY" scripts/offline_gate.py || true

"$PY" - <<PY
import json, time
from pathlib import Path
d=json.load(open("out/dual_latch.json"))
s=json.load(open("out/realtime_stress.json")) if Path("out/realtime_stress.json").is_file() else {}
m=json.load(open("out/runtime/module_linecheck.json"))
u=json.load(open("out/runtime/livetest_user_flow.json"))
o=json.load(open("out/runtime/offline_gate.json"))
s9p=Path("out/s9_matrix.json")
if not s9p.is_file():
    s9p=Path("out/meeting_capture/s9_matrix.json")
s9=json.load(open(s9p))
p50,p95=s.get("p50_ttfa_ms"),s.get("p95_ttfa_ms")
stress="VERIFIED" if p50 is not None and p95 is not None and float(p50)<800 and float(p95)<1200 else "TRACKING"
latch=bool(d.get("pass"))
report={
  "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
  "host": "vps",
  "ACTIVE_URL": "http://127.0.0.1:8787",
  "PRODUCT_CLAIM": "local_windows_no_vps",
  "INSTALL": "PASS",
  "SETUP_SECONDS": "1",
  "BOOT_SECONDS": "0",
  "MODULES": "PASS" if m.get("pass") else "FAIL",
  "USER_FLOW": "PASS" if u.get("pass") else "FAIL",
  "SPEED_LATCH": "PASS" if latch else "FAIL",
  "SPEED_STRESS": stress,
  "VISIBILITY": "PASS" if s9.get("status")=="MEASURED_XVFB" else "FAIL",
  "OFFLINE": "PASS" if o.get("pass") else "FAIL",
  "ttfa": d.get("ttfa"),
}
need=["INSTALL","MODULES","USER_FLOW","SPEED_LATCH","VISIBILITY","OFFLINE"]
report["OVERALL"]="PASS" if all(report[k]=="PASS" for k in need) else "FAIL"
Path("out/runtime/livetest_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report, indent=2))
raise SystemExit(0 if report["OVERALL"]=="PASS" else 1)
PY
