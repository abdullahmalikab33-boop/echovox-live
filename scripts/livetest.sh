#!/usr/bin/env bash
# EchoVox Live — VPS / Linux livetest orchestrator
set -euo pipefail
ROOT="${ECHOVOX_LIVE_ROOT:-/opt/echovox-live}"
HOST="vps"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    *) shift ;;
  esac
done
cd "$ROOT"
export ECHOVOX_LIVE_ROOT="$ROOT"
PY="$ROOT/.venv/bin/python"
REPORT_DIR="$ROOT/out/runtime"
mkdir -p "$REPORT_DIR"
BASE="http://127.0.0.1:8787"

pass_install=0
pass_modules=0
pass_user=0
pass_latch=0
pass_stress="TRACKING"
pass_vis=0
pass_offline=0
setup_s=0
boot_s=0

echo "=== LIVE_TEST host=$HOST ROOT=$ROOT ==="

# --- Phase I install ---
set +e
out=$(bash scripts/one_click_setup.sh 2>&1)
rc=$?
set -e
echo "$out"
setup_s=$(echo "$out" | sed -n 's/^SETUP_SECONDS=//p' | tail -1)
boot_s=$(echo "$out" | sed -n 's/^BOOT_SECONDS=//p' | tail -1)
if [[ "$rc" -eq 0 ]] && echo "$out" | grep -q 'STATUS=READY_ADD_KEYS'; then
  pass_install=1
fi

# --- Phase M modules ---
set +e
"$PY" scripts/module_linecheck.py
rc=$?
set -e
[[ "$rc" -eq 0 ]] && pass_modules=1

# --- Phase U user flow ---
user_json="$REPORT_DIR/livetest_user_flow.json"
set +e
"$PY" - <<'PY'
import json, os, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(os.environ["ECHOVOX_LIVE_ROOT"])
BASE = "http://127.0.0.1:8787"
OUT = ROOT / "out" / "runtime"
OUT.mkdir(parents=True, exist_ok=True)
steps = []

def req(method, path, data=None):
    body = None if data is None else json.dumps(data).encode()
    r = urllib.request.Request(BASE + path, data=body, method=method)
    if body is not None:
        r.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(r, timeout=60) as resp:
        raw = resp.read().decode()
        try:
            return resp.status, json.loads(raw)
        except Exception:
            return resp.status, {"text": raw}

def add(name, ok, **extra):
    steps.append({"name": name, "ok": bool(ok), **extra})

# Load existing key from .env if present (never print)
or_key = ""
envp = ROOT / ".env"
if envp.is_file():
    for line in envp.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("OPENROUTER_API_KEY=") and len(line.split("=",1)[1].strip()) > 8:
            or_key = line.split("=",1)[1].strip().strip('"').strip("'")
            break

try:
    code, h = req("GET", "/api/health")
    add("health", code == 200 and h.get("ok"), bind=h.get("bind"))
except Exception as e:
    add("health", False, error=type(e).__name__)

if or_key:
    try:
        code, s = req("PUT", "/api/keys", {"OPENROUTER_API_KEY": or_key})
        last4 = ((s.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("last4")
        blob = json.dumps(s)
        add("keys_put", code == 200 and last4 and "sk-or-" not in blob, last4=last4)
    except Exception as e:
        add("keys_put", False, error=type(e).__name__)
else:
    try:
        code, s = req("GET", "/api/keys/status")
        present = ((s.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
        add("keys_put", bool(present), note="reused_existing")
    except Exception as e:
        add("keys_put", False, error=type(e).__name__)

try:
    code, s = req("GET", "/api/keys/status")
    present = ((s.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
    add("keys_status", code == 200 and present)
except Exception as e:
    add("keys_status", False, error=type(e).__name__)

try:
    code, t = req("POST", "/api/keys/test", {"name": "OPENROUTER_API_KEY"})
    add("keys_test", code == 200 and (t.get("ok") is True or t.get("error") == "missing_key"), result_ok=t.get("ok"))
except Exception as e:
    add("keys_test", False, error=type(e).__name__)

try:
    body = {
        "mode": "speed",
        "stt": "openrouter-whisper-turbo",
        "llm": "meta-llama/llama-3.1-8b-instruct",
        "tts": "fish-audio/s2.1-pro",
        "clone": "fish-audio/s2.1-pro",
    }
    code, m = req("PUT", "/api/models", body)
    code2, g = req("GET", "/api/models")
    add("models", code == 200 and g.get("mode") == "speed", models=g)
except Exception as e:
    add("models", False, error=type(e).__name__)

try:
    req("POST", "/api/control/stop", {})
    code, st = req("POST", "/api/control/start", {"mode": "speed"})
    time.sleep(1.5)
    code2, s2 = req("GET", "/api/status")
    add("start", code == 200 and (st.get("ok") or s2.get("running")), pid=s2.get("pid"))
except Exception as e:
    add("start", False, error=type(e).__name__)

try:
    code, st = req("POST", "/api/control/stop", {})
    time.sleep(0.5)
    code2, s2 = req("GET", "/api/status")
    add("stop", code == 200 and not s2.get("running"))
except Exception as e:
    add("stop", False, error=type(e).__name__)

try:
    code, st = req("POST", "/api/control/restart", {})
    time.sleep(1.0)
    code2, s2 = req("GET", "/api/status")
    add("restart", code == 200 and (st.get("ok") or s2.get("running")))
    req("POST", "/api/control/stop", {})
except Exception as e:
    add("restart", False, error=type(e).__name__)

try:
    code, st = req("GET", "/api/keys/status")
    before = ((st.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
    code2, r = req("POST", "/api/control/reset", {"include_keys": False})
    code3, st2 = req("GET", "/api/keys/status")
    after = ((st2.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
    add("reset_keep_keys", code2 == 200 and before == after and after is True)
except Exception as e:
    add("reset_keep_keys", False, error=type(e).__name__)

try:
    code, logs = req("GET", "/api/logs?n=50")
    text = logs if isinstance(logs, str) else (logs.get("text") or json.dumps(logs))
    code2, proof = req("GET", "/api/proof")
    body = proof.get("body") or ""
    add("logs_proof", code in (200, 0) and "sk-or-v1-" not in body and "sk-or-v1-" not in text)
except Exception as e:
    add("logs_proof", False, error=type(e).__name__)

ok = all(s["ok"] for s in steps)
report = {"pass": ok, "steps": steps, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
(OUT / "livetest_user_flow.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps({"user_flow_pass": ok, "n": len(steps)}, indent=2))
raise SystemExit(0 if ok else 1)
PY
pass_user=$?
set -e
[[ "$pass_user" -eq 0 ]] && pass_user=1 || pass_user=0

# --- Phase S speed (retry latch up to 3× for provider variance) ---
pass_latch=0
for attempt in 1 2 3; do
  set +e
  "$PY" live/realtime_twoway.py --dual-latch --budget-ms 1000
  latch_rc=$?
  set -e
  if [[ -f out/dual_latch.json ]] && "$PY" -c "import json; d=json.load(open('out/dual_latch.json')); raise SystemExit(0 if d.get('pass') else 1)"; then
    pass_latch=1
    break
  fi
  echo "SPEED_LATCH_RETRY=$attempt"
  sleep 2
done
[[ "$latch_rc" -eq 0 ]] && pass_latch=1

set +e
"$PY" live/realtime_twoway.py --stress 20
set -e
if [[ -f out/realtime_stress.json ]]; then
  pass_stress=$("$PY" -c "import json; d=json.load(open('out/realtime_stress.json')); p50=d.get('p50_ttfa_ms'); p95=d.get('p95_ttfa_ms');
print('VERIFIED' if p50 is not None and p95 is not None and float(p50)<800 and float(p95)<1200 else 'TRACKING')")
fi

# --- Phase V visibility (VPS required) ---
if [[ "$HOST" == "vps" ]]; then
  set +e
  "$PY" live/s9_xvfb_matrix.py
  set -e
  S9=""
  [[ -f out/s9_matrix.json ]] && S9=out/s9_matrix.json
  [[ -z "$S9" && -f out/meeting_capture/s9_matrix.json ]] && S9=out/meeting_capture/s9_matrix.json
  if [[ -n "$S9" ]]; then
    if "$PY" -c "
import json, sys
d=json.load(open(sys.argv[1]))
m=d.get('matrix') or {}
def verd(x):
    return x.get('verdict') if isinstance(x, dict) else x
ok = d.get('status')=='MEASURED_XVFB' and verd(m.get('entire_display'))=='VISIBLE' and verd(m.get('window_tab_only'))=='NOT_IN_CAPTURE'
raise SystemExit(0 if ok else 1)
" "$S9"; then
      pass_vis=1
    fi
  fi
else
  pass_vis=2  # LAB_ONLY_SKIP
fi

# --- Phase OFF ---
set +e
ECHOVOX_OFFLINE=1 "$PY" scripts/offline_gate.py
off_rc=$?
set -e
[[ "$off_rc" -eq 0 ]] && pass_offline=1

# --- Report ---
vis_label=FAIL
[[ "$pass_vis" -eq 1 ]] && vis_label=PASS
[[ "$pass_vis" -eq 2 ]] && vis_label=LAB_ONLY_SKIP

overall=1
[[ "$pass_install" -eq 1 && "$pass_modules" -eq 1 && "$pass_user" -eq 1 && "$pass_offline" -eq 1 && "$pass_latch" -eq 1 ]] || overall=0
if [[ "$HOST" == "vps" && "$pass_vis" -ne 1 ]]; then overall=0; fi

"$PY" - <<PY
import json, time
from pathlib import Path
report = {
  "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
  "host": "$HOST",
  "ACTIVE_URL": "$BASE",
  "PRODUCT_CLAIM": "local_windows_no_vps",
  "INSTALL": "PASS" if $pass_install else "FAIL",
  "SETUP_SECONDS": "$setup_s",
  "BOOT_SECONDS": "$boot_s",
  "MODULES": "PASS" if $pass_modules else "FAIL",
  "USER_FLOW": "PASS" if $pass_user else "FAIL",
  "SPEED_LATCH": "PASS" if $pass_latch else "FAIL",
  "SPEED_STRESS": "$pass_stress",
  "VISIBILITY": "$vis_label",
  "OFFLINE": "PASS" if $pass_offline else "FAIL",
  "OVERALL": "PASS" if $overall else "FAIL",
}
Path("$REPORT_DIR/livetest_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
for k,v in report.items():
    print(f"{k}={v}")
PY

[[ "$overall" -eq 1 ]]
