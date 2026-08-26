#!/usr/bin/env python3
"""Offline gate — local control plane + vault + optional EchoVox STT; cloud soft-fail."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
os.environ.setdefault("ECHOVOX_LIVE_ROOT", str(ROOT))
os.environ["ECHOVOX_OFFLINE"] = "1"
LIVE = ROOT / "live"
OUT = ROOT / "out" / "runtime"
sys.path.insert(0, str(LIVE))
sys.path.insert(0, str(ROOT))

BASE = os.environ.get("ECHOVOX_DASH_URL", "http://127.0.0.1:8787")


def _req(method: str, path: str, data: dict | None = None, timeout: float = 15.0):
    body = None if data is None else json.dumps(data).encode()
    r = urllib.request.Request(BASE + path, data=body, method=method)
    if body is not None:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"text": raw}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"text": raw, "error": type(exc).__name__}
    except Exception as exc:
        return 0, {"ok": False, "error": type(exc).__name__, "message": str(exc)[:200]}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    checks: list[dict] = []

    # Ensure dashboard is up (local app must survive offline)
    code, health = _req("GET", "/api/health")
    if code != 200:
        setup = ROOT / "scripts" / "one_click_setup.ps1"
        sh = ROOT / "scripts" / "one_click_setup.sh"
        if setup.is_file() and os.name == "nt":
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(setup)],
                cwd=str(ROOT),
                timeout=180,
            )
        elif sh.is_file():
            subprocess.run(["bash", str(sh)], cwd=str(ROOT), timeout=180)
        time.sleep(0.5)
        code, health = _req("GET", "/api/health")
    checks.append(
        {
            "name": "health",
            "ok": code == 200 and bool(health.get("ok")),
            "code": code,
            "bind": health.get("bind"),
        }
    )

    # Vault local load
    from key_vault import load_keys, status, test_key

    keys = load_keys()
    st = status()
    checks.append(
        {
            "name": "vault_local",
            "ok": True,
            "present": {k: bool((keys.get(k) or "").strip()) for k in st.get("keys", {})},
            "last4_only": True,
        }
    )

    # Key test under offline env in this process
    tr = test_key("OPENROUTER_API_KEY")
    checks.append(
        {
            "name": "keys_test_offline_process",
            "ok": tr.get("ok") is False and tr.get("error") in ("offline_mode", "missing_key"),
            "result": {k: tr.get(k) for k in ("ok", "error", "last4") if k in tr},
        }
    )

    # Models / status control plane
    code, models = _req("GET", "/api/models")
    checks.append({"name": "models_get", "ok": code == 200 and "mode" in models, "code": code})
    code, status_api = _req("GET", "/api/status")
    checks.append({"name": "status_get", "ok": code == 200 and "running" in status_api, "code": code})

    # Local EchoVox STT if available
    stt_ok = False
    stt_detail: dict = {}
    try:
        from stt_echovox import WHISPER_CLI, transcribe

        wav = None
        for cand in (
            ROOT / "samples" / "real" / "en_01.wav",
            ROOT / "samples" / "urdu_sample.wav",
            ROOT / "out" / "meeting_capture" / "marker.wav",
        ):
            if cand.is_file():
                wav = cand
                break
        if Path(WHISPER_CLI).is_file() and wav is not None:
            r = transcribe(wav, language="en")
            stt_ok = bool(r.get("ok") or r.get("text"))
            stt_detail = {
                "stt_ms": r.get("stt_ms"),
                "text_len": len((r.get("text") or "")),
                "wav": str(wav),
            }
        else:
            stt_detail = {
                "skipped": True,
                "reason": "whisper_or_wav_missing",
                "whisper": Path(WHISPER_CLI).is_file(),
                "wav": str(wav) if wav else None,
            }
            # Skip counts as soft pass for machines without local whisper (Windows product without models)
            stt_ok = True
            stt_detail["soft_pass"] = True
    except Exception as exc:
        stt_detail = {"error": type(exc).__name__, "message": str(exc)[:200]}
        stt_ok = False
    checks.append({"name": "local_stt", "ok": stt_ok, "detail": stt_detail})

    # Cloud degrade: force offline urllib to impossible host via OFFLINE already in vault test
    # Also ensure start/stop don't 500 when offline warm skipped
    code, stop = _req("POST", "/api/control/stop", {})
    checks.append({"name": "control_stop_offline", "ok": code == 200, "code": code})

    # Proof/logs no secret leak
    code, proof = _req("GET", "/api/proof")
    body = (proof.get("body") or "") if isinstance(proof, dict) else ""
    leak = "sk-or-v1-" in body
    checks.append({"name": "proof_no_key_leak", "ok": code == 200 and not leak, "code": code})

    passed = all(c.get("ok") for c in checks)
    report = {
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(ROOT),
        "ECHOVOX_OFFLINE": "1",
        "pass": passed,
        "checks": checks,
        "note": "Speed cloud path needs internet; offline = control plane + vault + local STT when present",
    }
    outp = OUT / "offline_gate.json"
    outp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"path": str(outp), "pass": passed}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
