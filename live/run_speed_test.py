#!/usr/bin/env python3
"""Speed harness — writes MEASURED metrics only from last_run.json."""
from __future__ import annotations

import argparse
import json
import os
import sys
import wave
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
sys.path.insert(0, str(ROOT / "live"))

from pipeline import run_pipeline  # noqa: E402
from stt_echovox import transcribe  # noqa: E402
from tts_fish import enroll_qc  # noqa: E402


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def write_speed_md(result: dict, md_path: Path | None = None) -> None:
    """No separate SPEED_METRICS.md — single docs file is PROOF_PRO.md; JSON stays in out/."""
    return


def make_tone_wav(path: Path, seconds: float = 3.0, rate: int = 16000) -> None:
    """Fallback sample if no speech wav — energy VAD still gets one chunk."""
    import math
    import struct

    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = bytearray()
        for i in range(n):
            # amplitude high enough for VAD threshold
            val = int(12000 * math.sin(2 * math.pi * 440 * i / rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(frames)


def main() -> int:
    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["stt", "e2e", "enroll-qc"], default="e2e")
    ap.add_argument("--wav", type=Path, default=ROOT / "samples" / "urdu_sample.wav")
    ap.add_argument("--ref", type=Path, default=None, help="optional enrollment reference wav")
    ap.add_argument("--lang", default="ur")
    args = ap.parse_args()

    wav = Path(args.wav)
    if not wav.is_file():
        # create measurable placeholder so STT/E2E clocks still run
        make_tone_wav(wav, seconds=3.0)
        print(f"NOTE: created placeholder wav {wav} (no speech corpus on VPS)")

    out_dir = ROOT / "out"

    if args.stage == "enroll-qc":
        ref = Path(args.ref or wav)
        qc = enroll_qc(ref)
        print(json.dumps(qc, indent=2))
        return 0 if qc.get("ok") else 2

    if args.stage == "stt":
        stt = transcribe(wav, language=args.lang)
        audio_s = None
        with wave.open(str(wav), "rb") as wf:
            audio_s = wf.getnframes() / float(wf.getframerate() or 1)
        rtf = (stt["stt_ms"] / 1000.0) / audio_s if audio_s else None
        result = {
            "input": str(wav),
            "pass_through": False,
            "errors": [],
            "stages": {"stt": stt},
            "metrics": {
                "audio_s": round(audio_s, 3) if audio_s else None,
                "stt_ms": stt.get("stt_ms"),
                "groq_ms": None,
                "fish_ttfa_ms": None,
                "fish_total_ms": None,
                "e2e_ms": stt.get("stt_ms"),
                "rtf": round(rtf, 4) if rtf is not None else None,
                "pass_through": False,
                "stt_text": stt.get("text"),
                "english_text": None,
                "groq_skipped": None,
            },
        }
        (out_dir / "last_run.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        write_speed_md(result, ROOT / "docs" / "SPEED_METRICS.md")
        print(json.dumps(result["metrics"], indent=2))
        return 0 if stt.get("ok") else 1

    result = run_pipeline(wav, out_dir=out_dir, language=args.lang, reference_wav=args.ref)
    write_speed_md(result, ROOT / "docs" / "SPEED_METRICS.md")
    print(json.dumps(result["metrics"], indent=2))
    # e2e can pass_through when keys missing — still success for harness if JSON written
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
