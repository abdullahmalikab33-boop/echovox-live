"""EchoVox / whisper.cpp STT wrapper. Timings from perf_counter only."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
WHISPER_CLI = ROOT / "EchoVox" / "whisper.cpp" / "build" / "bin" / "whisper-cli"
TINY_MODEL = ROOT / "models" / "ggml-tiny.bin"
SMALL_MODEL = ROOT / "models" / "ggml-small.bin"


def pick_model() -> Path:
    if SMALL_MODEL.is_file():
        return SMALL_MODEL
    if TINY_MODEL.is_file():
        return TINY_MODEL
    raise FileNotFoundError(f"No model under {ROOT / 'models'}")


def transcribe(wav_path: Path, language: str = "ur") -> dict:
    model = pick_model()
    if not WHISPER_CLI.is_file():
        raise FileNotFoundError(f"whisper-cli missing: {WHISPER_CLI}")
    wav_path = Path(wav_path)
    if not wav_path.is_file():
        raise FileNotFoundError(wav_path)

    cmd = [
        str(WHISPER_CLI),
        "-m",
        str(model),
        "-l",
        language,
        "-f",
        str(wav_path),
        "-nt",
        "-np",
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LD_LIBRARY_PATH": str(WHISPER_CLI.parent)},
    )
    stt_ms = (time.perf_counter() - t0) * 1000.0

    lines: list[str] = []
    for line in (proc.stdout or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("[") and "]" in s[:32]:
            text = s.split("]", 1)[-1].strip()
            if text:
                lines.append(text)
        elif not s.startswith("whisper_") and "ggml" not in s.lower():
            lines.append(s)
    text = " ".join(lines).strip()
    return {
        "ok": proc.returncode == 0,
        "text": text,
        "stt_ms": round(stt_ms, 2),
        "model": model.name,
        "returncode": proc.returncode,
        "stderr_tail": (proc.stderr or "")[-500:],
    }
