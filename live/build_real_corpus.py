"""Build samples/real/*.wav + expected.txt + meta.json ground truth."""
from __future__ import annotations

import json
import os
import subprocess
import wave
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
REAL = ROOT / "samples" / "real"


CASES = [
    {
        "id": "en_01",
        "lang": "en",
        "text": "My name is Alex and I am applying for a software engineer role.",
        "voice": "en",
        "expect_skip_groq": True,
    },
    {
        "id": "en_02",
        "lang": "en",
        "text": "I have five years of experience building web applications.",
        "voice": "en",
        "expect_skip_groq": True,
    },
    {
        "id": "ur_01",
        "lang": "ur",
        "text": "میرا نام علی ہے اور میں سافٹ ویئر انجینئر کی نوکری کے لیے آیا ہوں۔",
        "voice": "ur",
        "expect_skip_groq": False,
        "english_hint": "My name is Ali and I came for a software engineer job.",
    },
    {
        "id": "mix_01",
        "lang": "ur",
        "text": "Main yesterday meeting mein late ho gaya because traffic bohot zyada thi.",
        "voice": "en",
        "expect_skip_groq": False,
        "english_hint": "I was late to yesterday's meeting because traffic was very heavy.",
    },
]


def _espeak_wav(text: str, voice: str, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    raw = out.with_suffix(".raw.wav")
    cmd = [
        "espeak-ng",
        "-v",
        voice,
        "-s",
        "140",
        "-w",
        str(raw),
        text,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not raw.is_file():
        raise RuntimeError(f"espeak failed for {out.name}: {proc.stderr[:200]}")
    # Normalize to 16k mono
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(raw), "-ac", "1", "-ar", "16000", str(out)],
        capture_output=True,
        check=True,
    )
    raw.unlink(missing_ok=True)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 1)


def build() -> dict:
    REAL.mkdir(parents=True, exist_ok=True)
    built = []
    for case in CASES:
        wav = REAL / f"{case['id']}.wav"
        exp = REAL / f"{case['id']}.expected.txt"
        meta = REAL / f"{case['id']}.meta.json"
        _espeak_wav(case["text"], case["voice"], wav)
        exp.write_text(case["text"] + "\n", encoding="utf-8")
        meta_obj = {
            "lang": case["lang"],
            "expect_skip_groq": case["expect_skip_groq"],
            "source": "espeak-ng",
            "duration_s": round(_wav_duration(wav), 3),
        }
        if "english_hint" in case:
            meta_obj["english_hint"] = case["english_hint"]
        meta.write_text(json.dumps(meta_obj, indent=2), encoding="utf-8")
        built.append({"id": case["id"], "wav": str(wav), "duration_s": meta_obj["duration_s"]})

    # Short enroll (<8s) and long enroll (>=8s) refs for S5
    short = REAL / "enroll_short.wav"
    long = REAL / "enroll_long.wav"
    _espeak_wav("Short.", "en", short)
    # Concatenate speech to exceed 8s
    parts = []
    for i in range(8):
        p = REAL / f"_tmp_enroll_{i}.wav"
        _espeak_wav(
            f"This is enrollment sentence number {i}. I speak clearly for voice cloning quality control.",
            "en",
            p,
        )
        parts.append(p)
    # concat with ffmpeg
    lst = REAL / "_concat.txt"
    lst.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in parts) + "\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(long)],
        capture_output=True,
        check=True,
    )
    for p in parts:
        p.unlink(missing_ok=True)
    lst.unlink(missing_ok=True)

    (REAL / "enroll_short.meta.json").write_text(
        json.dumps({"lang": "en", "purpose": "s5_short", "duration_s": round(_wav_duration(short), 3)}, indent=2),
        encoding="utf-8",
    )
    (REAL / "enroll_long.meta.json").write_text(
        json.dumps({"lang": "en", "purpose": "s5_long", "duration_s": round(_wav_duration(long), 3)}, indent=2),
        encoding="utf-8",
    )

    (REAL / "clone_target.txt").write_text(
        "The quick brown fox jumps over the lazy dog during the interview.\n",
        encoding="utf-8",
    )

    summary = {
        "cases": built,
        "enroll_short_s": round(_wav_duration(short), 3),
        "enroll_long_s": round(_wav_duration(long), 3),
    }
    (REAL / "corpus_manifest.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    build()
