"""OpenRouter TTS + clone via input_references. Measures tts_ttfa_ms (first byte)."""
from __future__ import annotations

import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path


def _load_dotenv() -> None:
    root = os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live")
    env_path = os.path.join(root, ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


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


def _ensure_wav(data: bytes, out_path: Path, response_format: str) -> Path:
    """Write audio bytes; convert pcm/mp3 to wav when needed via ffmpeg."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = (response_format or "mp3").lower()
    if fmt == "wav" or (len(data) >= 4 and data[:4] == b"RIFF"):
        out_path.write_bytes(data)
        return out_path
    tmp = out_path.with_suffix(f".raw.{fmt}")
    tmp.write_bytes(data)
    if fmt == "pcm":
        # Assume 24kHz mono 16-bit LE (OpenAI TTS common); ffmpeg will wrap
        cmd = [
            "ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1",
            "-i", str(tmp), str(out_path),
        ]
    else:
        cmd = ["ffmpeg", "-y", "-i", str(tmp), str(out_path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    tmp.unlink(missing_ok=True)
    if proc.returncode != 0 or not out_path.is_file():
        # fallback: keep raw as .mp3/.bin sibling
        fallback = out_path.with_suffix(f".{fmt}")
        fallback.write_bytes(data)
        return fallback
    return out_path


def synthesize(
    text: str,
    out_path: Path,
    api_key: str | None = None,
    reference_wav: Path | None = None,
    reference_transcript: str | None = None,
    model: str | None = None,
    voice: str | None = None,
) -> dict:
    """TTS via OpenRouter /audio/speech. Clone when reference_wav given."""
    _load_dotenv()
    text = (text or "").strip()
    if not text:
        return {
            "ok": False,
            "tts_ttfa_ms": None,
            "tts_total_ms": 0.0,
            "error": "empty_text",
            "pass_through": True,
            "bytes": 0,
            "http_status": None,
        }

    # Truncate oversized text before TTS
    if len(text) > 2000:
        text = text[:2000]

    key = (api_key if api_key is not None else os.environ.get("OPENROUTER_API_KEY", "")).strip()
    if not key:
        return {
            "ok": False,
            "tts_ttfa_ms": None,
            "tts_total_ms": 0.0,
            "error": "missing_OPENROUTER_API_KEY",
            "pass_through": True,
            "bytes": 0,
            "http_status": None,
        }

    base = os.environ.get("OPENROUTER_BASE", "https://openrouter.ai/api/v1").rstrip("/")
    use_clone = reference_wav is not None and Path(reference_wav).is_file()
    if use_clone:
        tts_model = (
            model
            or os.environ.get("OPENROUTER_CLONE_MODEL", "fish-audio/s2.1-pro")
        ).strip()
        tts_voice = voice if voice is not None else os.environ.get("OPENROUTER_CLONE_VOICE", "")
    else:
        tts_model = (
            model
            or os.environ.get("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro")
        ).strip()
        tts_voice = voice if voice is not None else os.environ.get("OPENROUTER_TTS_VOICE", "").strip()
        # OpenAI alloy only when using openai TTS; fish uses empty/default
        if not tts_voice and "openai" in tts_model:
            tts_voice = "alloy"

    response_format = os.environ.get("OPENROUTER_TTS_FORMAT", "mp3").strip() or "mp3"

    payload: dict = {
        "model": tts_model,
        "input": text,
        "response_format": response_format,
    }
    if tts_voice:
        payload["voice"] = tts_voice

    clone_note = None
    if use_clone:
        qc = enroll_qc(Path(reference_wav))
        if not qc["ok"]:
            return {
                "ok": False,
                "tts_ttfa_ms": None,
                "tts_total_ms": 0.0,
                "error": f"enroll_qc:{qc.get('error')}",
                "pass_through": True,
                "bytes": 0,
                "http_status": None,
                "enroll_qc": qc,
            }
        raw = Path(reference_wav).read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        # Cap reference size ~12MB decoded to stay under 15MiB limit
        if len(raw) > 12 * 1024 * 1024:
            return {
                "ok": False,
                "tts_ttfa_ms": None,
                "tts_total_ms": 0.0,
                "error": "reference_too_large",
                "pass_through": True,
                "bytes": 0,
                "http_status": None,
                "enroll_qc": qc,
            }
        refs: list[dict] = [
            {
                "type": "input_audio",
                "input_audio": {"data": f"data:audio/wav;base64,{b64}"},
            }
        ]
        if reference_transcript:
            refs.append({"type": "text", "text": reference_transcript})
        payload["input_references"] = refs
        clone_note = "input_references"

    req = urllib.request.Request(
        f"{base}/audio/speech",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://echovox-live.local",
            "X-Title": "EchoVox Live",
        },
        method="POST",
    )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    ttfa_ms = None
    http_status = None
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            http_status = resp.status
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
        if not data or len(data) < 64:
            return {
                "ok": False,
                "tts_ttfa_ms": round(ttfa_ms, 2) if ttfa_ms is not None else None,
                "tts_total_ms": round(total_ms, 2),
                "error": "empty_audio_response",
                "pass_through": True,
                "bytes": len(data),
                "http_status": http_status,
                "model": tts_model,
                "clone": clone_note,
            }
        written = _ensure_wav(data, out_path, response_format)
        return {
            "ok": True,
            "tts_ttfa_ms": round(ttfa_ms, 2) if ttfa_ms is not None else None,
            "tts_total_ms": round(total_ms, 2),
            "error": None,
            "pass_through": False,
            "bytes": len(data),
            "path": str(written),
            "http_status": http_status,
            "model": tts_model,
            "clone": clone_note,
            "voice": tts_voice or None,
        }
    except urllib.error.HTTPError as exc:
        total_ms = (time.perf_counter() - t0) * 1000.0
        http_status = exc.code
        # Brief error without dumping body that may contain request echoes
        try:
            body_snip = exc.read()[:200].decode("utf-8", errors="replace")
        except Exception:
            body_snip = ""
        # Redact anything that looks like a key
        if "sk-or-" in body_snip:
            body_snip = "[redacted]"
        return {
            "ok": False,
            "tts_ttfa_ms": round(ttfa_ms, 2) if ttfa_ms is not None else None,
            "tts_total_ms": round(total_ms, 2),
            "error": f"HTTP_{http_status}:{body_snip[:120]}",
            "pass_through": True,
            "bytes": 0,
            "http_status": http_status,
            "model": tts_model,
            "clone": clone_note,
            "fallback_documented": use_clone,
        }
    except (urllib.error.URLError, TimeoutError) as exc:
        total_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "tts_ttfa_ms": round(ttfa_ms, 2) if ttfa_ms is not None else None,
            "tts_total_ms": round(total_ms, 2),
            "error": type(exc).__name__,
            "pass_through": True,
            "bytes": 0,
            "http_status": http_status,
            "model": tts_model,
            "clone": clone_note,
        }
