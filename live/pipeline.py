"""Orchestrator: VAD → EchoVox STT → OpenRouter norm → OpenRouter TTS → metrics JSON."""
from __future__ import annotations

import json
import os
import time
import wave
from pathlib import Path

from normalize_openrouter import normalize
from stt_echovox import transcribe
from tts_openrouter import enroll_qc, synthesize
from vad_chunk import chunk_wav

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))


def _load_dotenv() -> None:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except OSError:
        pass


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 1)


def run_pipeline(
    wav_path: Path,
    out_dir: Path | None = None,
    language: str = "ur",
    reference_wav: Path | None = None,
) -> dict:
    _load_dotenv()
    wav_path = Path(wav_path).resolve()
    samples_root = (ROOT / "samples").resolve()
    # Path traversal guard: reject wav outside project samples (and allow out/ for loopback)
    allowed_roots = [samples_root, (ROOT / "out").resolve(), ROOT.resolve()]
    if not any(str(wav_path).startswith(str(r) + os.sep) or wav_path == r for r in allowed_roots):
        # Also allow if under ROOT entirely
        if not str(wav_path).startswith(str(ROOT.resolve()) + os.sep):
            return {
                "input": str(wav_path),
                "pass_through": True,
                "stages": {},
                "errors": ["path_rejected_outside_project"],
                "metrics": {"pass_through": True},
            }

    out_dir = Path(out_dir or (ROOT / "out"))
    out_dir.mkdir(parents=True, exist_ok=True)
    chunk_dir = out_dir / "chunks"
    if chunk_dir.exists():
        for p in chunk_dir.glob("*.wav"):
            p.unlink()
    chunk_dir.mkdir(parents=True, exist_ok=True)

    e2e_t0 = time.perf_counter()
    result: dict = {
        "input": str(wav_path),
        "pass_through": False,
        "stages": {},
        "errors": [],
    }

    if reference_wav is not None:
        qc = enroll_qc(Path(reference_wav))
        result["stages"]["enroll_qc"] = qc
        if not qc["ok"]:
            result["errors"].append(qc["error"])

    chunks = chunk_wav(wav_path, chunk_dir)
    result["stages"]["vad"] = {"chunk_count": len(chunks), "chunks": [str(c) for c in chunks]}

    chunk = chunks[0]
    audio_s = wav_duration_s(chunk)

    stt = transcribe(chunk, language=language)
    result["stages"]["stt"] = stt
    if not stt.get("ok"):
        result["errors"].append(f"stt_failed:{stt.get('returncode')}")
        result["pass_through"] = True

    text_in = stt.get("text") or ""
    norm = normalize(text_in)
    result["stages"]["normalize"] = norm
    # keep legacy key for older readers
    result["stages"]["groq"] = {
        "ok": norm.get("ok"),
        "text": norm.get("text"),
        "groq_ms": norm.get("norm_ms"),
        "skipped": norm.get("skipped"),
        "error": norm.get("error"),
        "pass_through": norm.get("pass_through"),
    }
    if norm.get("pass_through"):
        result["pass_through"] = True
        result["errors"].append(norm.get("error") or "norm_pass_through")

    english = norm.get("text") or text_in
    tts_path = out_dir / "tts_out.wav"
    tts = synthesize(english, tts_path, reference_wav=reference_wav if reference_wav else None)
    result["stages"]["tts"] = tts
    result["stages"]["fish"] = {
        "ok": tts.get("ok"),
        "fish_ttfa_ms": tts.get("tts_ttfa_ms"),
        "fish_total_ms": tts.get("tts_total_ms"),
        "error": tts.get("error"),
        "pass_through": tts.get("pass_through"),
        "bytes": tts.get("bytes"),
        "path": tts.get("path"),
    }
    if tts.get("pass_through") or not tts.get("ok"):
        result["pass_through"] = True
        if tts.get("error"):
            result["errors"].append(tts["error"])

    e2e_ms = (time.perf_counter() - e2e_t0) * 1000.0
    stt_ms = float(stt.get("stt_ms") or 0.0)
    rtf = (stt_ms / 1000.0) / audio_s if audio_s > 0 else None

    result["metrics"] = {
        "audio_s": round(audio_s, 3),
        "stt_ms": stt.get("stt_ms"),
        "norm_ms": norm.get("norm_ms"),
        "groq_ms": norm.get("norm_ms"),
        "tts_ttfa_ms": tts.get("tts_ttfa_ms"),
        "tts_total_ms": tts.get("tts_total_ms"),
        "fish_ttfa_ms": tts.get("tts_ttfa_ms"),
        "fish_total_ms": tts.get("tts_total_ms"),
        "e2e_ms": round(e2e_ms, 2),
        "rtf": round(rtf, 4) if rtf is not None else None,
        "pass_through": result["pass_through"],
        "stt_text": text_in,
        "english_text": english,
        "norm_skipped": norm.get("skipped"),
        "groq_skipped": norm.get("skipped"),
        "norm_http_status": norm.get("http_status"),
        "tts_http_status": tts.get("http_status"),
    }

    last = out_dir / "last_run.json"
    last.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
