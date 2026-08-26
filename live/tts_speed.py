#!/usr/bin/env python3
"""Speed TTS path — Cartesia Sonic / ElevenLabs Flash (optional); fish stays clone path."""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))


def _load_dotenv() -> None:
    try:
        from key_vault import load_keys

        load_keys()
    except Exception:
        env = ROOT / ".env"
        if not env.is_file():
            return
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def synthesize_speed(text: str, out_wav: Path, provider: str | None = None) -> dict:
    """Return TTS with ttfa_ms; fall through to OpenRouter fish if speed keys missing."""
    _load_dotenv()
    text = (text or "").strip()[:2000]
    if not text:
        return {"ok": False, "tts_ttfa_ms": None, "error": "empty_text", "bytes": 0}
    provider = (provider or os.environ.get("ECHOVOX_TTS_SPEED", "cartesia-sonic")).strip()
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    if provider.startswith("cartesia") and os.environ.get("CARTESIA_API_KEY", "").strip():
        return _cartesia(text, out_wav)
    if provider.startswith("eleven") and os.environ.get("ELEVENLABS_API_KEY", "").strip():
        return _eleven(text, out_wav)

    # Fallback: existing OpenRouter fish path
    from tts_openrouter import synthesize

    return synthesize(text, out_wav)


def _cartesia(text: str, out_wav: Path) -> dict:
    import urllib.error
    import urllib.request

    key = os.environ["CARTESIA_API_KEY"].strip()
    model = os.environ.get("CARTESIA_MODEL", "sonic-turbo")
    voice = os.environ.get("CARTESIA_VOICE_ID", "a0e99841-438c-4a64-b679-ae501e7d6091")
    payload = {
        "model_id": model,
        "transcript": text,
        "voice": {"mode": "id", "id": voice},
        "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 24000},
    }
    req = urllib.request.Request(
        "https://api.cartesia.ai/tts/bytes",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "X-API-Key": key,
            "Cartesia-Version": "2024-06-10",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    t0 = time.perf_counter()
    ttfa = None
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            chunks = []
            first = True
            while True:
                b = resp.read(4096)
                if not b:
                    break
                if first:
                    ttfa = (time.perf_counter() - t0) * 1000.0
                    first = False
                chunks.append(b)
        data = b"".join(chunks)
        total = (time.perf_counter() - t0) * 1000.0
        out_wav.write_bytes(data)
        return {
            "ok": len(data) > 64,
            "tts_ttfa_ms": round(ttfa, 2) if ttfa is not None else None,
            "tts_total_ms": round(total, 2),
            "bytes": len(data),
            "path": str(out_wav),
            "model": model,
            "provider": "cartesia",
            "error": None if len(data) > 64 else "short_audio",
        }
    except Exception as exc:
        total = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "tts_ttfa_ms": round(ttfa, 2) if ttfa is not None else None,
            "tts_total_ms": round(total, 2),
            "bytes": 0,
            "error": type(exc).__name__,
            "provider": "cartesia",
        }


def _eleven(text: str, out_wav: Path) -> dict:
    import urllib.request

    key = os.environ["ELEVENLABS_API_KEY"].strip()
    voice = os.environ.get("ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM")
    model = os.environ.get("ELEVENLABS_MODEL", "eleven_flash_v2_5")
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=pcm_24000"
    payload = {"text": text, "model_id": model}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/pcm"},
        method="POST",
    )
    t0 = time.perf_counter()
    ttfa = None
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            chunks = []
            first = True
            while True:
                b = resp.read(4096)
                if not b:
                    break
                if first:
                    ttfa = (time.perf_counter() - t0) * 1000.0
                    first = False
                chunks.append(b)
        data = b"".join(chunks)
        total = (time.perf_counter() - t0) * 1000.0
        pcm = out_wav.with_suffix(".pcm")
        pcm.write_bytes(data)
        subprocess.run(
            ["ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(pcm), str(out_wav)],
            capture_output=True,
            check=False,
        )
        return {
            "ok": out_wav.is_file() and out_wav.stat().st_size > 64,
            "tts_ttfa_ms": round(ttfa, 2) if ttfa is not None else None,
            "tts_total_ms": round(total, 2),
            "bytes": len(data),
            "path": str(out_wav),
            "model": model,
            "provider": "elevenlabs",
            "error": None,
        }
    except Exception as exc:
        total = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "tts_ttfa_ms": round(ttfa, 2) if ttfa is not None else None,
            "tts_total_ms": round(total, 2),
            "bytes": 0,
            "error": type(exc).__name__,
            "provider": "elevenlabs",
        }
