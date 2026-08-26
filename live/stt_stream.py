#!/usr/bin/env python3
"""Deepgram streaming STT (Nova-3 / Flux) — WS interim partials for elite speed path."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))


def _load_dotenv() -> None:
    try:
        from key_vault import load_keys

        load_keys()
        return
    except Exception:
        pass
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


def _transcribe_ws(wav_path: Path, model: str, key: str) -> dict | None:
    """Push WAV over Deepgram live WS; collect interim + final transcripts."""
    try:
        import asyncio
        import websockets
    except ImportError:
        return None

    raw = Path(wav_path).read_bytes()
    # skip RIFF header for PCM stream if present; Deepgram accepts wav container too
    qs = (
        f"model={model}&encoding=linear16&sample_rate=16000&channels=1"
        f"&interim_results=true&punctuate=true&endpointing=300"
    )
    url = f"wss://api.deepgram.com/v1/listen?{qs}"

    async def _run() -> dict:
        finals: list[str] = []
        interims: list[str] = []
        t0 = time.perf_counter()
        async with websockets.connect(
            url,
            additional_headers={"Authorization": f"Token {key}"},
            open_timeout=20,
            close_timeout=5,
        ) as ws:
            # Send audio in chunks (skip 44-byte WAV header when linear16)
            pcm = raw[44:] if len(raw) > 44 and raw[:4] == b"RIFF" else raw
            chunk = 3200
            for i in range(0, len(pcm), chunk):
                await ws.send(pcm[i : i + chunk])
                await asyncio.sleep(0)
            await ws.send(json.dumps({"type": "CloseStream"}))
            while True:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=15)
                except (asyncio.TimeoutError, Exception):
                    break
                data = json.loads(msg)
                if data.get("type") == "Results":
                    alts = (data.get("channel") or {}).get("alternatives") or [{}]
                    text = (alts[0].get("transcript") or "").strip()
                    if not text:
                        continue
                    if data.get("is_final"):
                        finals.append(text)
                    else:
                        interims.append(text)
                if data.get("type") == "Metadata" and data.get("request_id") and finals:
                    break
        ms = (time.perf_counter() - t0) * 1000.0
        text = " ".join(finals).strip() or (interims[-1] if interims else "")
        return {
            "ok": bool(text),
            "text": text,
            "stt_ms": round(ms, 2),
            "backend": "deepgram_ws",
            "model": model,
            "interim_count": len(interims),
            "error": None if text else "empty_transcript",
        }

    try:
        return asyncio.run(_run())
    except Exception as exc:
        return {
            "ok": False,
            "text": "",
            "stt_ms": 0.0,
            "backend": "deepgram_ws",
            "model": model,
            "error": type(exc).__name__,
        }


def transcribe_file_streaming(wav_path: Path, model: str | None = None) -> dict:
    """Prefer Deepgram live WS with interim_results; fall back to HTTP listen."""
    import urllib.request

    _load_dotenv()
    key = os.environ.get("DEEPGRAM_API_KEY", "").strip()
    if not key:
        return {
            "ok": False,
            "text": "",
            "stt_ms": 0.0,
            "error": "missing_DEEPGRAM_API_KEY",
            "backend": "deepgram_stream",
        }
    model = (model or os.environ.get("DEEPGRAM_MODEL", "nova-3")).strip()

    prefer_ws = (os.environ.get("ECHOVOX_STT_WS", "1") or "1").strip() not in ("0", "false", "False")
    if prefer_ws:
        ws_res = _transcribe_ws(wav_path, model, key)
        if ws_res is not None and ws_res.get("ok"):
            return ws_res

    params = f"model={model}&smart_format=true&punctuate=true&endpointing=300&interim_results=false"
    url = f"https://api.deepgram.com/v1/listen?{params}"
    raw = Path(wav_path).read_bytes()
    req = urllib.request.Request(
        url,
        data=raw,
        headers={"Authorization": f"Token {key}", "Content-Type": "audio/wav"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            status = resp.status
        ms = (time.perf_counter() - t0) * 1000.0
        alts = data.get("results", {}).get("channels", [{}])[0].get("alternatives", [{}])
        text = ((alts[0].get("transcript") if alts else "") or "").strip()
        return {
            "ok": bool(text),
            "text": text,
            "stt_ms": round(ms, 2),
            "http_status": status,
            "backend": "deepgram_http",
            "model": model,
            "error": None if text else "empty_transcript",
        }
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "text": "",
            "stt_ms": round(ms, 2),
            "backend": "deepgram_http",
            "model": model,
            "error": type(exc).__name__,
        }


def prefer_streaming_stt(wav_path: Path) -> dict:
    """If Deepgram key present, use it; else signal caller to fall back."""
    _load_dotenv()
    if not os.environ.get("DEEPGRAM_API_KEY", "").strip():
        return {"ok": False, "error": "no_deepgram", "backend": "none"}
    return transcribe_file_streaming(wav_path)
