"""Fish Audio TTS + clone enrollment QC (H2, H7). Failsafe flags (H4)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path


def enroll_qc(reference_wav: Path, min_seconds: float = 8.0) -> dict:
    """H7: reject reference < 8s or empty."""
    p = Path(reference_wav)
    if not p.is_file() or p.stat().st_size == 0:
        return {"ok": False, "duration_s": 0.0, "error": "empty_or_missing"}
    try:
        with wave.open(str(p), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            duration = frames / float(rate) if rate else 0.0
    except wave.Error as exc:
        return {"ok": False, "duration_s": 0.0, "error": f"wav_error:{exc}"}
    if duration < min_seconds:
        return {
            "ok": False,
            "duration_s": round(duration, 3),
            "error": f"too_short:{duration:.2f}s<{min_seconds}s",
        }
    return {"ok": True, "duration_s": round(duration, 3), "error": None}


def synthesize(text: str, out_path: Path, api_key: str | None = None, reference_id: str | None = None) -> dict:
    text = (text or "").strip()
    if not text:
        return {
            "ok": False,
            "fish_ttfa_ms": None,
            "fish_total_ms": 0.0,
            "error": "empty_text",
            "pass_through": True,
            "bytes": 0,
        }

    key = api_key or os.environ.get("FISH_API_KEY", "").strip()
    if not key:
        return {
            "ok": False,
            "fish_ttfa_ms": None,
            "fish_total_ms": 0.0,
            "error": "missing_FISH_API_KEY",
            "pass_through": True,
            "bytes": 0,
        }

    model = os.environ.get("FISH_MODEL", "s2.1-pro-free").strip() or "s2.1-pro-free"
    ref = reference_id or os.environ.get("FISH_REFERENCE_ID", "").strip() or None

    payload: dict = {
        "text": text,
        "format": "wav",
        "normalize": True,
        "latency": "normal",
    }
    # Fish OpenAPI variants: reference_id when enrolled
    if ref:
        payload["reference_id"] = ref

    # Prefer OpenAPI v1 TTS endpoint
    url = "https://api.fish.audio/v1/tts"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "model": model,
        },
        method="POST",
    )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    ttfa_ms = None
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            chunks: list[bytes] = []
            first = True
            while True:
                block = resp.read(8192)
                if not block:
                    break
                if first:
                    ttfa_ms = (time.perf_counter() - t0) * 1000.0
                    first = False
                chunks.append(block)
        total_ms = (time.perf_counter() - t0) * 1000.0
        data = b"".join(chunks)
        if not data:
            return {
                "ok": False,
                "fish_ttfa_ms": round(ttfa_ms, 2) if ttfa_ms is not None else None,
                "fish_total_ms": round(total_ms, 2),
                "error": "empty_audio_response",
                "pass_through": True,
                "bytes": 0,
            }
        out_path.write_bytes(data)
        return {
            "ok": True,
            "fish_ttfa_ms": round(ttfa_ms, 2) if ttfa_ms is not None else None,
            "fish_total_ms": round(total_ms, 2),
            "error": None,
            "pass_through": False,
            "bytes": len(data),
            "path": str(out_path),
            "model": model,
        }
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        total_ms = (time.perf_counter() - t0) * 1000.0
        err = str(exc)
        if isinstance(exc, urllib.error.HTTPError):
            try:
                err = f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:400]}"
            except Exception:
                err = f"HTTP {exc.code}"
        return {
            "ok": False,
            "fish_ttfa_ms": round(ttfa_ms, 2) if ttfa_ms is not None else None,
            "fish_total_ms": round(total_ms, 2),
            "error": err,
            "pass_through": True,
            "bytes": 0,
        }
