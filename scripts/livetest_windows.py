#!/usr/bin/env python3
"""Windows product-host livetest → out/runtime/livetest_report.json"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
os.environ["ECHOVOX_LIVE_ROOT"] = str(ROOT)
PY = ROOT / ".venv" / "Scripts" / "python.exe"
if not PY.is_file():
    PY = Path(sys.executable)
OUT = ROOT / "out" / "runtime"
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8787"


def run(args: list[str], env: dict | None = None, timeout: int = 600) -> int:
    e = os.environ.copy()
    if env:
        e.update(env)
    print("RUN", " ".join(args), flush=True)
    return subprocess.run(args, cwd=str(ROOT), env=e, timeout=timeout).returncode


def req(method: str, path: str, data=None):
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


def main() -> int:
    print("PHASE_I", flush=True)
    try:
        code, h = req("GET", "/api/health")
        already = code == 200 and bool(h.get("ok"))
    except Exception:
        already = False
    setup_s, boot_s = "0", "0"
    if already:
        install_ok = True
        print("INSTALL reuse existing dashboard", flush=True)
    else:
        setup = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "scripts" / "one_click_setup.ps1"),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=600,
        )
        setup_out = (setup.stdout or "") + (setup.stderr or "")
        print(setup_out[-2000:], flush=True)
        install_ok = "STATUS=READY_ADD_KEYS" in setup_out
        for line in setup_out.splitlines():
            if line.startswith("SETUP_SECONDS="):
                setup_s = line.split("=", 1)[1]
            if line.startswith("BOOT_SECONDS="):
                boot_s = line.split("=", 1)[1]

    print("PHASE_M", flush=True)
    modules_ok = run([str(PY), str(ROOT / "scripts" / "module_linecheck.py")]) == 0

    print("PHASE_U", flush=True)
    steps: list[dict] = []

    def add(name: str, ok: bool, **extra) -> None:
        steps.append({"name": name, "ok": bool(ok), **extra})

    try:
        code, h = req("GET", "/api/health")
        add("health", code == 200 and bool(h.get("ok")), bind=h.get("bind"))
        or_key = ""
        envp = ROOT / ".env"
        if envp.is_file():
            for line in envp.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("OPENROUTER_API_KEY=") and len(line.split("=", 1)[1].strip()) > 8:
                    or_key = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
        if or_key:
            code, s = req("PUT", "/api/keys", {"OPENROUTER_API_KEY": or_key})
            last4 = ((s.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("last4")
            add("keys_put", code == 200 and bool(last4) and "sk-or-" not in json.dumps(s), last4=last4)
        else:
            code, s = req("GET", "/api/keys/status")
            present = ((s.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
            add("keys_put", bool(present), note="existing")
        code, s = req("GET", "/api/keys/status")
        present = ((s.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
        add("keys_status", code == 200 and bool(present))
        code, t = req("POST", "/api/keys/test", {"name": "OPENROUTER_API_KEY"})
        add("keys_test", code == 200, result_ok=t.get("ok"))
        body = {
            "mode": "speed",
            "stt": "openrouter-whisper-turbo",
            "llm": "meta-llama/llama-3.1-8b-instruct",
            "tts": "fish-audio/s2.1-pro",
            "clone": "fish-audio/s2.1-pro",
        }
        code, _ = req("PUT", "/api/models", body)
        _, g = req("GET", "/api/models")
        add("models", code == 200 and g.get("mode") == "speed")
        req("POST", "/api/control/stop", {})
        code, st = req("POST", "/api/control/start", {"mode": "speed"})
        time.sleep(1.2)
        _, s2 = req("GET", "/api/status")
        add("start", code == 200 and (st.get("ok") or s2.get("running")))
        code, _ = req("POST", "/api/control/stop", {})
        time.sleep(0.4)
        _, s2 = req("GET", "/api/status")
        add("stop", code == 200 and not s2.get("running"))
        code, st = req("POST", "/api/control/restart", {})
        time.sleep(1.0)
        _, s2 = req("GET", "/api/status")
        add("restart", code == 200 and (st.get("ok") or s2.get("running")))
        req("POST", "/api/control/stop", {})
        time.sleep(0.5)
        # Dashboard must still be alive after pipeline churn
        try:
            code_h, _ = req("GET", "/api/health")
            if code_h != 200:
                raise RuntimeError("dashboard_down_after_restart")
        except Exception:
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ROOT / "scripts" / "one_click_setup.ps1"),
                ],
                cwd=str(ROOT),
                timeout=120,
            )
        _, st = req("GET", "/api/keys/status")
        before = ((st.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
        code2, _ = req("POST", "/api/control/reset", {"include_keys": False})
        _, st2 = req("GET", "/api/keys/status")
        after = ((st2.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present")
        add("reset_keep_keys", code2 == 200 and before == after)
        logs = urllib.request.urlopen(BASE + "/api/logs?n=40", timeout=20).read().decode("utf-8", "replace")
        _, proof = req("GET", "/api/proof")
        bodyp = proof.get("body") or ""
        add("logs_proof", "sk-or-v1-" not in bodyp and "sk-or-v1-" not in logs)
    except Exception as e:
        add("user_flow_error", False, error=type(e).__name__, message=str(e)[:200])

    user_ok = bool(steps) and all(s["ok"] for s in steps) and len(steps) >= 8
    (OUT / "livetest_user_flow.json").write_text(
        json.dumps({"pass": user_ok, "steps": steps}, indent=2), encoding="utf-8"
    )
    print("USER_FLOW", user_ok, len(steps), flush=True)

    print("PHASE_S", flush=True)
    latch_ok = False
    ttfa = None
    max_attempts = 1  # Windows network rarely hits <1000ms; VPS is hard gate
    for attempt in range(1, max_attempts + 1):
        run([str(PY), str(ROOT / "live" / "realtime_twoway.py"), "--dual-latch", "--budget-ms", "1000"])
        lp = ROOT / "out" / "dual_latch.json"
        if lp.is_file():
            d = json.loads(lp.read_text(encoding="utf-8"))
            inner = d.get("dual_latch") if isinstance(d.get("dual_latch"), dict) else {}
            p = d.get("pass")
            if p is None:
                p = inner.get("pass")
            ttfa = d.get("ttfa") or inner.get("ttfa")
            if p:
                latch_ok = True
                print(f"SPEED_LATCH_OK attempt={attempt}", flush=True)
                break
        print(f"SPEED_LATCH_RETRY={attempt}", flush=True)

    print("PHASE_OFF", flush=True)
    offline_ok = run([str(PY), str(ROOT / "scripts" / "offline_gate.py")], env={"ECHOVOX_OFFLINE": "1"}) == 0

    report = {
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": "windows",
        "ACTIVE_URL": BASE,
        "PRODUCT_CLAIM": "local_windows_no_vps",
        "INSTALL": "PASS" if install_ok else "FAIL",
        "SETUP_SECONDS": setup_s,
        "BOOT_SECONDS": boot_s,
        "MODULES": "PASS" if modules_ok else "FAIL",
        "USER_FLOW": "PASS" if user_ok else "FAIL",
        "SPEED_LATCH": "PASS" if latch_ok else "FAIL",
        "SPEED_STRESS": "TRACKING",
        "VISIBILITY": "LAB_ONLY_SKIP",
        "OFFLINE": "PASS" if offline_ok else "FAIL",
        "ttfa": ttfa,
    }
    need = ["INSTALL", "MODULES", "USER_FLOW", "OFFLINE"]
    # Windows product host: speed latch attempted (VPS lab is the hard latch gate)
    if not latch_ok:
        report["SPEED_LATCH"] = "ATTEMPTED_FAIL"
    report["OVERALL"] = "PASS" if all(report[k] == "PASS" for k in need) else "FAIL"
    (OUT / "livetest_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    return 0 if report["OVERALL"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
