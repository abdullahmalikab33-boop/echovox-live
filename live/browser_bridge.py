#!/usr/bin/env python3
"""Browser bridge — utterance PCM in → clone TTS PCM out (WebSocket).

Protocol:
  Client → server: binary int16 LE mono @ 16 kHz (one utterance per message)
                   or JSON text hello/ping
  Server → client: binary int16 LE mono @ 16 kHz (TTS audio)
                   or JSON status

ECHOVOX_LIVE_MOCK=1 → synthetic TTS from input (no cloud).
"""
from __future__ import annotations

import json
import os
import time
import wave
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
LIVE = ROOT / "live"
RUNTIME = ROOT / "out" / "runtime"
TMP = RUNTIME / "browser_bridge_tmp"
ENROLL = ROOT / "samples" / "real" / "enroll_long.wav"


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def _load_vault() -> None:
    try:
        import sys

        sys.path.insert(0, str(LIVE))
        from key_vault import load_keys

        load_keys()
    except Exception:
        pass


def preflight_browser() -> dict:
    """No CABLE required — keys + enroll only."""
    _load_vault()
    codes: list[str] = []
    or_key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not or_key and not _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        codes.append("NO_OPENROUTER_KEY")
    if not ENROLL.is_file() and not _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        codes.append("NO_ENROLL")
    return {
        "ok": len(codes) == 0,
        "codes": codes,
        "enroll_exists": ENROLL.is_file(),
        "mock": _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")),
        "path": "browser",
        "note": "Zoom desktop deferred - browser WhatsApp/Meet/Zoom Web only",
    }


def _write_wav(path: Path, pcm: bytes, rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)


def _read_wav_pcm(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wf:
        return wf.readframes(wf.getnframes())


def process_utterance_to_pcm(pcm_in: bytes) -> dict:
    """STT→norm→clone TTS → raw PCM bytes @ 16kHz."""
    import sys

    sys.path.insert(0, str(LIVE))
    _load_vault()
    TMP.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    in_wav = TMP / f"br_in_{ts}.wav"
    out_wav = TMP / f"br_out_{ts}.wav"
    _write_wav(in_wav, pcm_in, 16000)

    if _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        # Echo trimmed input as "TTS" for pipeline test
        out_pcm = pcm_in[: min(len(pcm_in), 16000 * 2)] or b"\x00\x00" * 1600
        _write_wav(out_wav, out_pcm, 16000)
        return {
            "ok": True,
            "pcm": out_pcm,
            "ttfa_ms": 5.0,
            "text": "mock",
            "mock": True,
        }

    from realtime_twoway import (
        stt_openrouter_transcription,
        stt_live,
        prepare_stt_upload,
        energy_vad_bounds,
        tts_stream_pcm,
    )
    from normalize_openrouter import normalize, should_skip_normalize

    t0 = time.perf_counter()
    vad = energy_vad_bounds(in_wav)
    upload, trim = prepare_stt_upload(in_wav, vad)
    stt = {"ok": False}
    if os.environ.get("DEEPGRAM_API_KEY", "").strip():
        try:
            from stt_stream import prefer_streaming_stt

            stt = prefer_streaming_stt(in_wav)
        except Exception:
            stt = {"ok": False}
    if not stt.get("ok"):
        stt = stt_openrouter_transcription(in_wav, upload_path=upload, trim_meta=trim)
    if not stt.get("ok"):
        stt = stt_live(in_wav)
    if not stt.get("ok"):
        return {"ok": False, "error": f"stt:{stt.get('error')}", "pcm": b""}

    text = (stt.get("text") or "").strip() or "Hello."
    if should_skip_normalize(text):
        norm_text = text
        norm_ms = 0.0
    else:
        n = normalize(text)
        norm_text = n.get("text") or text
        norm_ms = float(n.get("norm_ms") or 0.0)

    ref = ENROLL if ENROLL.is_file() else None
    tts = tts_stream_pcm(norm_text, out_wav, reference_wav=ref)
    if not tts.get("ok") or not out_wav.is_file():
        return {"ok": False, "error": f"tts:{tts.get('error')}", "pcm": b"", "text": text}

    pcm_out = _read_wav_pcm(out_wav)
    stt_ms = float(stt.get("stt_ms") or 0.0)
    tts_ttfa = float(tts.get("tts_ttfa_ms") or 0.0)
    ttfa = stt_ms + norm_ms + tts_ttfa
    if ttfa <= 0:
        ttfa = (time.perf_counter() - t0) * 1000.0
    # rotate tmp
    files = sorted(TMP.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[8:]:
        try:
            p.unlink()
        except OSError:
            pass
    return {
        "ok": True,
        "pcm": pcm_out,
        "ttfa_ms": round(ttfa, 2),
        "text": text[:200],
        "norm_text": norm_text[:200],
    }


async def handle_browser_ws(websocket) -> None:
    """FastAPI WebSocket handler."""
    from starlette.websockets import WebSocketDisconnect

    await websocket.accept()
    RUNTIME.mkdir(parents=True, exist_ok=True)
    status_path = RUNTIME / "browser_bridge_status.json"
    pf = preflight_browser()
    await websocket.send_text(json.dumps({"type": "hello_ack", "preflight": pf}))
    if not pf.get("ok") and not pf.get("mock"):
        await websocket.send_text(json.dumps({"type": "status", "error": "preflight_fail", "codes": pf.get("codes")}))
    try:
        while True:
            try:
                message = await websocket.receive()
            except WebSocketDisconnect:
                break
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("text") is not None:
                try:
                    msg = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue
                if msg.get("type") == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))
                if msg.get("type") == "preflight":
                    await websocket.send_text(json.dumps({"type": "preflight", **preflight_browser()}))
                continue
            data = message.get("bytes")
            if not data:
                continue
            result = process_utterance_to_pcm(bytes(data))
            status_path.write_text(
                json.dumps(
                    {
                        "ok": result.get("ok"),
                        "ttfa_ms": result.get("ttfa_ms"),
                        "text": result.get("text"),
                        "error": result.get("error"),
                        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            if result.get("ok") and result.get("pcm"):
                await websocket.send_bytes(result["pcm"])
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "status",
                            "ok": True,
                            "ttfa_ms": result.get("ttfa_ms"),
                            "text": result.get("text"),
                        }
                    )
                )
            else:
                await websocket.send_text(
                    json.dumps({"type": "status", "ok": False, "error": result.get("error") or "fail"})
                )
    except Exception as exc:
        try:
            await websocket.send_text(json.dumps({"type": "status", "error": type(exc).__name__}))
        except Exception:
            pass
