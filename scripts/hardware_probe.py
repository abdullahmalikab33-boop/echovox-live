#!/usr/bin/env python3
"""Hardware probe — laptop/USB mic + laptop/USB speakers. No invented clocks."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["ECHOVOX_LIVE_ROOT"] = str(ROOT)
sys.path.insert(0, str(ROOT / "live"))

from audio_devices import list_devices, probe_pair, doctor_audio, save_live_config  # noqa: E402

RUNTIME = ROOT / "out" / "runtime"


def main() -> int:
    # Prefer direct mode for machines without VB-CABLE during local HW test
    save_live_config({"output_mode": "direct"})
    devices = list_devices()
    probe = probe_pair()
    doc = doctor_audio()
    report = {
        "ok": bool(devices.get("ok") and probe.get("ok")),
        "backend": devices.get("backend"),
        "error": devices.get("error"),
        "hostapis": devices.get("hostapis"),
        "mics": probe.get("mics"),
        "speakers": probe.get("speakers"),
        "mic_probe": probe.get("mic_probe"),
        "speaker_probe": probe.get("speaker_probe"),
        "doctor": {
            "ok": doc.get("ok"),
            "codes": doc.get("codes"),
            "warnings": doc.get("warnings"),
            "summary": doc.get("devices_summary"),
        },
    }
    RUNTIME.mkdir(parents=True, exist_ok=True)
    path = RUNTIME / "hardware_probe_report.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"HW_PROBE {'PASS' if report['ok'] else 'FAIL'} -> {path}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
