#!/usr/bin/env python3
"""MOCK_ live call acceptance — no Zoom, no invented audio clocks.

Run:  ECHOVOX_LIVE_MOCK=1 python scripts/MOCK_live_call.py
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["ECHOVOX_LIVE_ROOT"] = str(ROOT)
os.environ["ECHOVOX_LIVE_MOCK"] = "1"
os.environ.setdefault("ECHOVOX_OFFLINE", "0")

LIVE = ROOT / "live"
sys.path.insert(0, str(LIVE))
sys.path.insert(0, str(ROOT))

RUNTIME = ROOT / "out" / "runtime"
CHECKLIST = RUNTIME / "live_call_checklist.json"
REPORT = RUNTIME / "MOCK_live_call_report.json"


def _ok(name: str, passed: bool, detail: dict | None = None) -> dict:
    return {"name": name, "pass": passed, "detail": detail or {}}


def test_preflight_fail_without_enroll_gate() -> dict:
    """In mock mode preflight should pass audio; still validates structure."""
    from preflight import run_preflight

    pf = run_preflight({"use_clone": True})
    # mock allows missing enroll/key
    return _ok("preflight_mock_ok", bool(pf.get("mock")) and pf.get("ok") is True, pf)


def test_preflight_codes_structure() -> dict:
    from preflight import run_preflight

    # Force non-mock temporarily for code path — restore after
    os.environ["ECHOVOX_LIVE_MOCK"] = "0"
    try:
        pf = run_preflight({"use_clone": False})
        codes = pf.get("codes") or []
        has = "CLONE_REQUIRED" in codes or "NO_ENROLL" in codes or "NO_OPENROUTER_KEY" in codes or "NO_CABLE" in codes
        return _ok("preflight_fail_codes", (not pf.get("ok")) and has, {"codes": codes})
    finally:
        os.environ["ECHOVOX_LIVE_MOCK"] = "1"


def test_self_echo_gate() -> dict:
    import live_call as lc

    lc._outbound_playing.set()
    lc._outbound_playing_until = time.time() + 2.0
    active = lc._self_echo_active()
    lc._outbound_playing.clear()
    lc._outbound_playing_until = 0.0
    inactive = not lc._self_echo_active()
    return _ok("self_echo_gate", active and inactive, {"active": active, "inactive": inactive})


def test_queue_max_drop() -> dict:
    import queue
    import live_call as lc

    q: queue.Queue = queue.Queue(maxsize=lc.QUEUE_MAX + 1)
    lc._state["dropped_utterances"] = 0
    for i in range(5):
        lc._enqueue(q, {"i": i, "pcm": b"\x00\x00" * 100})
    # max retained ≈ QUEUE_MAX
    size = q.qsize()
    dropped = int(lc._state.get("dropped_utterances") or 0)
    return _ok("queue_max2_drops", size <= lc.QUEUE_MAX and dropped >= 3, {"size": size, "dropped": dropped})


def test_devices_mock() -> dict:
    from audio_devices import list_devices, doctor_audio, is_cable_name

    d = list_devices()
    doc = doctor_audio()
    cable_ok = any(is_cable_name(str(o.get("name") or "")) for o in (d.get("outputs") or []))
    return _ok("devices_mock", bool(d.get("mock") and d.get("ok") and cable_ok and doc.get("ok")), {"devices": d.get("backend"), "doc": doc.get("codes")})


def test_mock_session_sink() -> dict:
    """Run short live_call --mock --duration; expect cable_sink.wav."""
    import subprocess

    py = sys.executable
    sink = RUNTIME / "live_tmp" / "cable_sink.wav"
    hp_sink = RUNTIME / "live_tmp" / "headphones_sink.wav"
    if sink.is_file():
        sink.unlink()
    if hp_sink.is_file():
        hp_sink.unlink()
    env = os.environ.copy()
    env["ECHOVOX_LIVE_MOCK"] = "1"
    env["ECHOVOX_LIVE_ROOT"] = str(ROOT)
    env["ECHOVOX_OUTPUT_MODE"] = "cable"
    env["ECHOVOX_OUTPUT_MODE"] = "cable"
    # Ensure enroll exists or mock path works without keys
    proc = subprocess.run(
        [py, str(LIVE / "live_call.py"), "--mock", "--duration", "4"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    status_path = RUNTIME / "live_status.json"
    status = {}
    if status_path.is_file():
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception:
            status = {}
    sink_ok = (sink.is_file() and sink.stat().st_size > 44) or (hp_sink.is_file() and hp_sink.stat().st_size > 44)
    passed = proc.returncode == 0 and sink_ok
    return _ok(
        "mock_session_cable_sink",
        passed,
        {
            "returncode": proc.returncode,
            "sink_ok": sink_ok,
            "sink_bytes": sink.stat().st_size if sink.is_file() else 0,
            "hp_sink_bytes": hp_sink.stat().st_size if hp_sink.is_file() else 0,
            "session": status.get("session"),
            "stderr_tail": (proc.stderr or "")[-300:],
            "stdout_tail": (proc.stdout or "")[-400:],
        },
    )


def test_provider_timeout_no_kill() -> dict:
    """Timeout helper returns error dict, does not raise."""
    import live_call as lc

    def slow():
        time.sleep(2.0)
        return {"ok": True}

    r = lc._run_with_timeout(slow, 0.2, {"ok": False, "error": "timeout"})
    return _ok("provider_timeout_soft", r.get("error") == "timeout" or r.get("ok") is False, r)


def test_listen_refuses_cable() -> dict:
    from audio_devices import play_wav_headphones, write_wav_pcm16

    wav = RUNTIME / "live_tmp" / "MOCK_listen_probe.wav"
    write_wav_pcm16(wav, b"\x00\x00" * 800, 16000)
    r = play_wav_headphones(wav, "CABLE Input (VB-Audio Virtual Cable)")
    return _ok("listen_never_cable", r.get("error") == "LISTEN_DEVICE_IS_CABLE", r)


def write_checklist_template() -> dict:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    data = {
        "ok": True,
        "signed": False,
        "notes": "Manual Zoom checklist — fill after real call; do not invent results.",
        "steps": {
            "preflight_green": None,
            "zoom_mic_cable": None,
            "ten_phrases_clone": None,
            "listen_translate": None,
            "cloud_down_recover": None,
            "stop_silence": None,
            "verify_latch_ok": None,
        },
        "automated_mock": True,
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if not CHECKLIST.is_file():
        CHECKLIST.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return _ok("checklist_template", CHECKLIST.is_file(), {"path": str(CHECKLIST)})


def main() -> int:
    tests = [
        test_devices_mock,
        test_preflight_fail_without_enroll_gate,
        test_preflight_codes_structure,
        test_self_echo_gate,
        test_queue_max_drop,
        test_provider_timeout_no_kill,
        test_listen_refuses_cable,
        test_mock_session_sink,
        write_checklist_template,
    ]
    results = []
    for fn in tests:
        try:
            results.append(fn())
        except Exception as exc:
            results.append(_ok(fn.__name__, False, {"error": type(exc).__name__, "msg": str(exc)[:200]}))
    passed = sum(1 for r in results if r["pass"])
    report = {
        "ok": passed == len(results),
        "passed": passed,
        "total": len(results),
        "results": results,
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(ROOT),
    }
    RUNTIME.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"MOCK_LIVE_CALL {'PASS' if report['ok'] else 'FAIL'} {passed}/{len(results)}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
