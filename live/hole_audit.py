#!/usr/bin/env python3
"""Self-audit hole closures H4/H5/H6/H7 — no network required."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
sys.path.insert(0, str(ROOT / "live"))

from normalize_groq import should_skip_normalize  # noqa: E402
from tts_fish import enroll_qc, synthesize  # noqa: E402


def main() -> int:
    fails: list[str] = []

    # H5 English skip
    if not should_skip_normalize("Hello this is already English text for interview"):
        fails.append("H5: should skip English")
    if should_skip_normalize("میں ٹھیک ہوں اور آج انٹرویو ہے"):
        fails.append("H5: should NOT skip Urdu")

    # H7 enroll QC
    short = enroll_qc(ROOT / "samples" / "ref_short.wav")
    if short.get("ok"):
        fails.append("H7: short ref should fail")
    long = enroll_qc(ROOT / "samples" / "ref_enroll_ok.wav")
    if not long.get("ok"):
        fails.append(f"H7: long ref should pass: {long}")

    # H4 pass_through without API key
    os.environ.pop("FISH_API_KEY", None)
    fish = synthesize("test", ROOT / "out" / "hole_tts.wav", api_key="")
    if not fish.get("pass_through"):
        fails.append("H4: missing key should pass_through")

    # H6 .env permissions
    env = ROOT / ".env"
    if not env.is_file():
        fails.append("H6: .env missing")
    else:
        mode = env.stat().st_mode & 0o777
        if mode & 0o077:
            fails.append(f"H6: .env mode too open: {oct(mode)}")
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    if ".env" not in gi:
        fails.append("H6: .env not gitignored")

    # H8 metrics exist from measured run (JSON only — single docs file is PROOF_PRO.md)
    js = ROOT / "out" / "last_run.json"
    proof = ROOT / "docs" / "PROOF_PRO.md"
    if not js.is_file():
        fails.append("H8: missing out/last_run.json")
    else:
        data = json.loads(js.read_text(encoding="utf-8"))
        m = data.get("metrics") or data
        if m.get("stt_ms") is None or m.get("e2e_ms") is None:
            fails.append("H8: last_run.json missing measured stt_ms/e2e_ms")
    if proof.is_file() and "PLACEHOLDER" in proof.read_text(encoding="utf-8"):
        fails.append("H8: PROOF_PRO.md still has placeholders")


    if fails:
        print("HOLE_AUDIT_FAIL")
        for f in fails:
            print("-", f)
        return 1
    print("HOLE_AUDIT_PASS")
    print("H4 pass_through OK")
    print("H5 english-skip OK")
    print("H6 .env 600 + gitignore OK")
    print("H7 enroll QC OK")
    print("H8 measured metrics files OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
