#!/usr/bin/env python3
"""MOCK_ labeled clone enroll/status/preview verify — measured only."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["ECHOVOX_LIVE_ROOT"] = str(ROOT)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "live"))

from fastapi.testclient import TestClient

from dashboard.app import CLONE_ACTIVE, ENROLL_LONG, app
from supervisor import load_models


def main() -> int:
    client = TestClient(app)
    mock = ROOT / "out" / "runtime" / "mock_clone"
    short = mock / "MOCK_enroll_short.wav"
    long = mock / "MOCK_enroll_long.wav"
    report: dict = {"checks": []}

    def add(name: str, ok: bool, **extra) -> None:
        report["checks"].append({"name": name, "ok": ok, **extra})
        print(("PASS" if ok else "FAIL"), name, extra)

    r = client.get("/api/health")
    add("health", r.status_code == 200 and r.json().get("ok") is True, status=r.status_code)

    r = client.get("/api/models")
    add(
        "models_has_use_clone_default",
        r.status_code == 200 and "use_clone" in r.json(),
        body_keys=list(r.json().keys()),
    )

    with short.open("rb") as f:
        r = client.post(
            "/api/clone/enroll",
            files={"file": ("MOCK_enroll_short.wav", f, "audio/wav")},
        )
    j = r.json()
    add(
        "short_qc_fail",
        r.status_code == 200
        and j.get("ok") is False
        and "too_short" in str(j.get("error") or j.get("enroll_qc")),
        status=r.status_code,
        error=j.get("error"),
        enroll_qc=j.get("enroll_qc"),
    )

    with long.open("rb") as f:
        r = client.post(
            "/api/clone/enroll",
            files={"file": ("MOCK_enroll_long.wav", f, "audio/wav")},
            data={"transcript": "MOCK sine tone enrollment"},
        )
    j = r.json()
    add(
        "long_enroll_ok",
        r.status_code == 200 and j.get("ok") is True and ENROLL_LONG.is_file(),
        status=r.status_code,
        enroll_exists=ENROLL_LONG.is_file(),
        use_clone=j.get("use_clone"),
        env=j.get("realtime_use_clone_env"),
    )
    models = load_models()
    add("models_json_use_clone", models.get("use_clone") is True, use_clone=models.get("use_clone"))
    add("clone_active_json", CLONE_ACTIVE.is_file(), path=str(CLONE_ACTIVE))

    r = client.get("/api/clone/status")
    sj = r.json()
    add(
        "status_qc_ok",
        r.status_code == 200 and (sj.get("enroll_qc") or {}).get("ok") is True,
        enroll_qc=sj.get("enroll_qc"),
        use_clone=sj.get("use_clone"),
    )

    r = client.post("/api/clone/preview", json={"text": "Hello clone preview."})
    pj = r.json()
    err = str(pj.get("error") or "")
    ok_preview = (pj.get("ok") is True and pj.get("preview_exists") is True) or (
        "missing_OPENROUTER_API_KEY" in err
    )
    add(
        "preview_measured_or_missing_key",
        r.status_code == 200 and ok_preview,
        body={
            k: pj.get(k)
            for k in ("ok", "error", "tts_ttfa_ms", "http_status", "bytes", "preview_exists")
        },
    )

    r = client.delete("/api/clone/active")
    dj = r.json()
    add(
        "deactivate",
        r.status_code == 200
        and dj.get("use_clone") is False
        and dj.get("realtime_use_clone_env") == "0",
        body=dj,
    )

    r = client.get("/")
    html = r.text
    add(
        "ui_clone_tab",
        r.status_code == 200 and 'data-tab="clone"' in html and "panel-clone" in html,
    )

    report["pass"] = all(c["ok"] for c in report["checks"])
    out = ROOT / "out" / "runtime" / "MOCK_clone_verify.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("OVERALL", "PASS" if report["pass"] else "FAIL")
    print("wrote", out)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
