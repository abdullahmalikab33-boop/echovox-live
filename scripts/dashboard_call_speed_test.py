#!/usr/bin/env python3
"""Customer-shaped dashboard call test — file-utterance mock (industry pattern).

Chosen method (research): WAV file → STT → norm → TTS sink, measure TTFA
(same class as voice-agent-simulator / Autonoma latency harness — no Zoom).

Hits http://127.0.0.1:8787 then runs dual-latch speed + MOCK live session.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["ECHOVOX_LIVE_ROOT"] = str(ROOT)
BASE = os.environ.get("ECHOVOX_DASH_URL", "http://127.0.0.1:8787")
RUNTIME = ROOT / "out" / "runtime"
REPORT = RUNTIME / "dashboard_call_speed_report.json"


def http_json(method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            ms = (time.perf_counter() - t0) * 1000
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"_text": raw[:500]}
            if isinstance(payload, dict):
                payload["_http_ms"] = round(ms, 2)
                payload["_http_status"] = getattr(resp, "status", 200)
            return payload if isinstance(payload, dict) else {"ok": True, "data": payload, "_http_ms": round(ms, 2)}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"error_body": raw[:400]}
        payload["_http_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        payload["_http_status"] = exc.code
        payload["ok"] = False
        return payload
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "msg": str(exc)[:200]}


def main() -> int:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    issues: list[str] = []
    results: dict = {"method": "file_utterance_wav_pipeline", "base": BASE, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    # 1) Dashboard APIs
    health = http_json("GET", "/api/health")
    results["health"] = health
    if not health.get("ok"):
        issues.append("dashboard_health_fail")

    pre = http_json("GET", "/api/live/preflight")
    results["preflight"] = {k: pre.get(k) for k in ("ok", "codes", "warnings", "openrouter_present", "enroll_exists", "_http_ms")}
    devices = http_json("GET", "/api/devices")
    results["devices"] = {
        "ok": devices.get("ok"),
        "backend": devices.get("backend"),
        "error": devices.get("error"),
        "mics": len(devices.get("mics") or []),
        "outputs": len(devices.get("outputs") or []),
        "loopbacks": len(devices.get("loopbacks") or []),
        "_http_ms": devices.get("_http_ms"),
    }
    if devices.get("error") == "ModuleNotFoundError":
        issues.append("sounddevice_missing")

    keys = http_json("GET", "/api/keys/status")
    or_present = bool(((keys.get("keys") or {}).get("OPENROUTER_API_KEY") or {}).get("present"))
    results["keys"] = {"openrouter": or_present, "_http_ms": keys.get("_http_ms")}

    clone = http_json("GET", "/api/clone/status")
    results["clone"] = {
        "enroll_exists": clone.get("enroll_exists"),
        "use_clone": clone.get("use_clone"),
        "qc_ok": (clone.get("enroll_qc") or {}).get("ok"),
        "duration_s": (clone.get("enroll_qc") or {}).get("duration_s"),
        "_http_ms": clone.get("_http_ms"),
    }

    # 2) Try Start live via API (expect preflight fail without CABLE — honest)
    start_live = http_json("POST", "/api/control/start", {"mode": "live"}, timeout=60)
    results["start_live"] = {
        "ok": start_live.get("ok"),
        "error": start_live.get("error"),
        "codes": (start_live.get("preflight") or {}).get("codes"),
        "pid": start_live.get("pid"),
        "_http_ms": start_live.get("_http_ms"),
    }
    if start_live.get("ok"):
        time.sleep(1.5)
        st = http_json("GET", "/api/live/status")
        results["live_status_after_start"] = {
            "running": st.get("running"),
            "session": (st.get("live") or {}).get("session"),
            "ttfa_ms": (st.get("live") or {}).get("ttfa_ms"),
        }
        http_json("POST", "/api/control/stop", {})
    else:
        if start_live.get("error") == "preflight_fail":
            results["start_live_note"] = "expected_without_vb_cable_or_mock"
        else:
            issues.append(f"start_live:{start_live.get('error')}")

    # 3) Speed path — dual-latch (file A↔B legs) via Verify API — REAL cloud TTFA
    http_json("POST", "/api/control/stop", {})
    t_verify = time.perf_counter()
    verify = http_json("POST", "/api/verify", {"kind": "dual-latch"}, timeout=20)
    results["verify_start"] = {"ok": verify.get("ok"), "pid": verify.get("pid"), "error": verify.get("error"), "_http_ms": verify.get("_http_ms")}

    latch = None
    deadline = time.time() + 180
    while time.time() < deadline:
        time.sleep(2)
        st = http_json("GET", "/api/status")
        latch_path = ROOT / "out" / "dual_latch.json"
        if latch_path.is_file():
            try:
                latch = json.loads(latch_path.read_text(encoding="utf-8"))
            except Exception:
                latch = None
        if not st.get("running") and latch is not None:
            break
        if not st.get("running") and verify.get("ok") and (time.time() - t_verify) > 8:
            # job finished; wait for file
            if latch_path.is_file():
                try:
                    latch = json.loads(latch_path.read_text(encoding="utf-8"))
                except Exception:
                    pass
            break

    results["dual_latch_wall_s"] = round(time.perf_counter() - t_verify, 2)
    if latch:
        ttfa = latch.get("ttfa") or {}
        results["dual_latch"] = {
            "pass": latch.get("pass"),
            "ok": latch.get("ok"),
            "a_ttfa_ms": ttfa.get("a_ms") or ttfa.get("a") or (ttfa.get("A") if isinstance(ttfa, dict) else None),
            "b_ttfa_ms": ttfa.get("b_ms") or ttfa.get("b") or (ttfa.get("B") if isinstance(ttfa, dict) else None),
            "budget_ms": latch.get("budget_ms"),
            "raw_ttfa_keys": list(ttfa.keys()) if isinstance(ttfa, dict) else type(ttfa).__name__,
            "ttfa": ttfa,
        }
        # Extract numeric TTFAs
        nums = []
        if isinstance(ttfa, dict):
            for v in ttfa.values():
                if isinstance(v, (int, float)):
                    nums.append(float(v))
                elif isinstance(v, dict):
                    for x in v.values():
                        if isinstance(x, (int, float)):
                            nums.append(float(x))
        results["dual_latch"]["ttfa_values_ms"] = nums
        if nums:
            p50 = sorted(nums)[len(nums) // 2]
            results["dual_latch"]["p50_ms"] = round(p50, 2)
            if p50 > 1200:
                issues.append(f"latency_degraded_p50_{p50:.0f}ms")
            if p50 > 800:
                results["dual_latch"]["budget_note"] = "above_800ms_warm_target_tracking"
        if not latch.get("pass") and latch.get("ok") is False:
            issues.append("dual_latch_fail")
    else:
        issues.append("dual_latch_missing")
        results["dual_latch"] = None

    # 4) MOCK live session (file pump → cable_sink) — no Zoom
    env = os.environ.copy()
    env["ECHOVOX_LIVE_ROOT"] = str(ROOT)
    env["ECHOVOX_LIVE_MOCK"] = "1"
    mock = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "MOCK_live_call.py")],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    mock_report = {}
    mr = RUNTIME / "MOCK_live_call_report.json"
    if mr.is_file():
        mock_report = json.loads(mr.read_text(encoding="utf-8"))
    results["mock_live"] = {
        "exit": mock.returncode,
        "ok": mock_report.get("ok"),
        "passed": mock_report.get("passed"),
        "total": mock_report.get("total"),
        "tail": (mock.stdout or "")[-300:],
    }
    if mock.returncode != 0 or not mock_report.get("ok"):
        issues.append("mock_live_fail")

    results["issues"] = issues
    results["verdict"] = "PASS" if not issues else ("PASS_WITH_TRACKING" if all(
        i.startswith("latency_") or i == "sounddevice_missing" or "preflight" in i for i in issues
    ) and "dual_latch_missing" not in issues and "mock_live_fail" not in issues and "dashboard_health_fail" not in issues else "FAIL")

    # Refine verdict
    hard = [i for i in issues if i not in ("sounddevice_missing",) and not i.startswith("latency_degraded")]
    # sounddevice may be fixed mid-run — recheck
    if "sounddevice_missing" in issues and results["devices"].get("ok"):
        issues = [i for i in issues if i != "sounddevice_missing"]
        results["issues"] = issues
    hard = [i for i in issues if not i.startswith("latency_degraded") and i != "sounddevice_missing"]
    results["verdict"] = "PASS" if not hard else "FAIL"
    if any(i.startswith("latency_degraded") for i in issues) and results["verdict"] == "PASS":
        results["verdict"] = "PASS_TRACKING_LATENCY"

    REPORT.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    print(f"DASH_CALL_SPEED {results['verdict']} issues={issues}")
    return 0 if results["verdict"].startswith("PASS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
