#!/usr/bin/env python3
"""EchoVox live call session — continuous outbound clone + inbound listen (Windows).

Architecture (plan-locked):
  Thread A: mic / MOCK pump + streaming VAD → outbound queue (max 2)
  Thread B: single-flight STT→norm→clone TTS→CABLE
  Thread C: WASAPI/MOCK loopback → inbound queue (self-echo gated)
  Thread D: STT→translate→headphones TTS
  Thread E: heartbeat + device health

Env:
  ECHOVOX_LIVE_MOCK=1 — file sinks, no hardware
  ECHOVOX_BARGE_IN=1 — cancel outbound for newer utterance
  ECHOVOX_LISTEN_LANG=ur
"""
from __future__ import annotations

import argparse
import audioop
import json
import os
import queue
import signal
import sys
import threading
import time
import wave
from collections import deque
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
os.environ.setdefault("ECHOVOX_LIVE_ROOT", str(ROOT))
LIVE = ROOT / "live"
sys.path.insert(0, str(LIVE))
sys.path.insert(0, str(ROOT))

RUNTIME = ROOT / "out" / "runtime"
TMP = RUNTIME / "live_tmp"
HEARTBEAT = RUNTIME / "live_heartbeat.json"
STATUS = RUNTIME / "live_status.json"
ENROLL = ROOT / "samples" / "real" / "enroll_long.wav"

FRAME_MS = 30
PRE_ROLL_MS = 800
SILENCE_END_MS = 350
MIN_UTT_MS = 250
MAX_UTT_MS = 8000
QUEUE_MAX = 2
STT_TIMEOUT_S = float(os.environ.get("ECHOVOX_STT_TIMEOUT_S", "8"))
TTS_TIMEOUT_S = float(os.environ.get("ECHOVOX_TTS_TIMEOUT_S", "12"))
NORM_TIMEOUT_S = float(os.environ.get("ECHOVOX_NORM_TIMEOUT_S", "5"))
ECHO_TAIL_MS = 250

_stop = threading.Event()
_outbound_playing = threading.Event()
_outbound_playing_until = 0.0
_lock = threading.Lock()
_ttfa_hist: deque[float] = deque(maxlen=20)
_state: dict = {
    "session": "STARTING",
    "running": False,
    "ttfa_ms": None,
    "ttfa_p50_ms": None,
    "queue_out": 0,
    "queue_in": 0,
    "dropped_utterances": 0,
    "underruns": 0,
    "reconnects": 0,
    "cloud_down": False,
    "auth_fail": False,
    "latency_degraded": False,
    "last_outbound_text": "",
    "last_inbound_text": "",
    "last_listen_text": "",
    "last_error": None,
    "outbound_active": False,
    "listen_enabled": True,
}


def _utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(path)
    except OSError:
        try:
            path.write_text(payload, encoding="utf-8")
        except OSError:
            pass
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _update_status(**kwargs) -> None:
    with _lock:
        _state.update(kwargs)
        _state["utc"] = _utc()
        snap = dict(_state)
    _write_json(STATUS, snap)


def _heartbeat() -> None:
    _write_json(
        HEARTBEAT,
        {"pid": os.getpid(), "utc": _utc(), "session": _state.get("session"), "alive": True},
    )


def _p50(vals: list[float]) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    return s[len(s) // 2]


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def _load_vault() -> None:
    try:
        from key_vault import load_keys

        load_keys()
    except Exception:
        pass


def _rotate_tmp(keep: int = 5) -> None:
    TMP.mkdir(parents=True, exist_ok=True)
    files = sorted(TMP.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[keep:]:
        try:
            p.unlink()
        except OSError:
            pass


def _energy_frames(pcm: bytes, rate: int = 16000, frame_ms: int = FRAME_MS) -> list[int]:
    bpf = max(2, int(rate * frame_ms / 1000) * 2)
    energies = []
    for i in range(0, len(pcm) - bpf + 1, bpf):
        energies.append(audioop.rms(pcm[i : i + bpf], 2))
    return energies


def _segment_utterances(pcm: bytes, rate: int = 16000) -> list[bytes]:
    """Split continuous PCM into utterances using energy VAD (plan A2)."""
    if not pcm:
        return []
    energies = _energy_frames(pcm, rate)
    if not energies:
        return []
    peak = max(energies) or 1
    thr = max(500, int(peak * 0.12))
    silence_need = max(1, SILENCE_END_MS // FRAME_MS)
    pre_frames = max(1, PRE_ROLL_MS // FRAME_MS)
    min_frames = max(1, MIN_UTT_MS // FRAME_MS)
    max_frames = max(1, MAX_UTT_MS // FRAME_MS)
    bpf = max(2, int(rate * FRAME_MS / 1000) * 2)

    out: list[bytes] = []
    speech = False
    start = 0
    last_speech = 0
    silence = 0
    for i, e in enumerate(energies):
        if e >= thr:
            if not speech:
                speech = True
                start = max(0, i - pre_frames)
            last_speech = i
            silence = 0
        elif speech:
            silence += 1
            force = (i - start) >= max_frames
            if silence >= silence_need or force:
                end = last_speech + 1
                if end - start >= min_frames:
                    chunk = pcm[start * bpf : end * bpf]
                    if chunk:
                        out.append(chunk)
                speech = False
                silence = 0
    if speech:
        end = last_speech + 1
        if end - start >= min_frames:
            chunk = pcm[start * bpf : end * bpf]
            if chunk:
                out.append(chunk)
    return out


def _enqueue(q: queue.Queue, item, drop_counter_key: str = "dropped_utterances") -> None:
    """Queue max QUEUE_MAX; drop oldest."""
    while q.qsize() >= QUEUE_MAX:
        try:
            q.get_nowait()
            with _lock:
                _state[drop_counter_key] = int(_state.get(drop_counter_key) or 0) + 1
                dropped = _state[drop_counter_key]
            _update_status(dropped_utterances=dropped, queue_out=q.qsize())
        except queue.Empty:
            break
    try:
        q.put_nowait(item)
    except queue.Full:
        with _lock:
            _state["dropped_utterances"] = int(_state.get("dropped_utterances") or 0) + 1
        _update_status(dropped_utterances=_state["dropped_utterances"])


def _run_with_timeout(fn, timeout_s: float, default=None):
    box: dict = {"result": default, "done": False}

    def _t():
        try:
            box["result"] = fn()
        except Exception as exc:
            box["result"] = {"ok": False, "error": type(exc).__name__}
        box["done"] = True

    th = threading.Thread(target=_t, daemon=True)
    th.start()
    th.join(timeout=timeout_s)
    if not box["done"]:
        return {"ok": False, "error": "timeout"}
    return box["result"]


def process_outbound_utterance(pcm: bytes, out_device_name: str, use_clone: bool) -> dict:
    """STT → norm → clone TTS → CABLE or direct speakers. Soft-fail keeps session alive."""
    from audio_devices import write_wav_pcm16, play_wav_to_device

    _load_vault()
    _rotate_tmp()
    ts = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    in_wav = TMP / f"out_in_{ts}.wav"
    out_wav = TMP / f"out_tts_{ts}.wav"
    write_wav_pcm16(in_wav, pcm, 16000)
    t_vad = time.perf_counter()

    def _stt():
        from realtime_twoway import stt_openrouter_transcription, stt_live, prepare_stt_upload, energy_vad_bounds

        vad = energy_vad_bounds(in_wav)
        upload, trim = prepare_stt_upload(in_wav, vad)
        if os.environ.get("DEEPGRAM_API_KEY", "").strip():
            try:
                from stt_stream import prefer_streaming_stt

                stt = prefer_streaming_stt(in_wav)
                if stt.get("ok"):
                    return stt
            except Exception:
                pass
        stt = stt_openrouter_transcription(in_wav, upload_path=upload, trim_meta=trim)
        if not stt.get("ok"):
            stt = stt_live(in_wav)
        return stt

    if _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        stt = {"ok": True, "text": "Hello from mock utterance.", "stt_ms": 1.0, "backend": "mock"}
    else:
        stt = _run_with_timeout(_stt, STT_TIMEOUT_S, {"ok": False, "error": "timeout"})

    if not stt.get("ok"):
        err = stt.get("error") or "stt_fail"
        if err in ("timeout",) or "http" in str(err):
            _update_status(cloud_down=True, last_error=f"stt:{err}")
        return {"ok": False, "error": f"stt:{err}", "stage": "stt"}

    text = (stt.get("text") or "").strip()
    _update_status(last_outbound_text=text[:200], cloud_down=False)

    def _norm():
        from normalize_openrouter import normalize, should_skip_normalize

        if not text:
            return {"ok": True, "text": "Hello.", "norm_ms": 0.0, "skipped": True}
        if should_skip_normalize(text):
            return {"ok": True, "text": text, "norm_ms": 0.0, "skipped": True}
        return normalize(text)

    n = _run_with_timeout(_norm, NORM_TIMEOUT_S, None)
    if not n or not n.get("ok"):
        norm_text = text or "Hello."
        norm_ms = 0.0
    else:
        norm_text = n.get("text") or text or "Hello."
        norm_ms = float(n.get("norm_ms") or 0.0)

    ref = ENROLL if use_clone and ENROLL.is_file() else None

    def _tts():
        from realtime_twoway import tts_stream_pcm

        speed_pref = (os.environ.get("ECHOVOX_TTS_SPEED") or "").strip()
        if _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
            # Deterministic local WAV for sink tests — no cloud
            write_wav_pcm16(out_wav, pcm[: min(len(pcm), 16000 * 2)] or b"\x00\x00" * 1600, 16000)
            return {"ok": True, "tts_ttfa_ms": 5.0, "tts_total_ms": 10.0, "bytes": out_wav.stat().st_size, "mock": True}
        if ref is None and speed_pref in ("cartesia-sonic", "eleven-flash"):
            try:
                from tts_speed import synthesize_speed

                return synthesize_speed(norm_text, out_wav, provider=speed_pref)
            except Exception:
                pass
        return tts_stream_pcm(norm_text, out_wav, reference_wav=ref)

    tts = _run_with_timeout(_tts, TTS_TIMEOUT_S, {"ok": False, "error": "timeout"})
    if not tts.get("ok"):
        err = tts.get("error") or "tts_fail"
        if err == "timeout" or str(err).startswith("http"):
            _update_status(cloud_down=True, last_error=f"tts:{err}")
        if tts.get("auth_fail") or err in ("http_401",):
            _update_status(auth_fail=True)
        return {"ok": False, "error": f"tts:{err}", "stage": "tts", "text": text}

    # Mark outbound playing for self-echo gate
    global _outbound_playing_until
    try:
        with wave.open(str(out_wav), "rb") as wf:
            dur_s = wf.getnframes() / float(wf.getframerate() or 16000)
    except Exception:
        dur_s = 1.0
    _outbound_playing.set()
    _outbound_playing_until = time.time() + dur_s + (ECHO_TAIL_MS / 1000.0)
    _update_status(outbound_active=True)

    play = play_wav_to_device(out_wav, out_device_name, pad_ms=100.0)
    _outbound_playing.clear()
    _update_status(outbound_active=False)
    if not play.get("ok"):
        with _lock:
            _state["underruns"] = int(_state.get("underruns") or 0) + 1
        _update_status(underruns=_state["underruns"], last_error=play.get("error"))

    stt_ms = float(stt.get("stt_ms") or 0.0)
    tts_ttfa = float(tts.get("tts_ttfa_ms") or 0.0)
    ttfa = stt_ms + norm_ms + tts_ttfa
    if ttfa <= 0:
        ttfa = (time.perf_counter() - t_vad) * 1000.0
    with _lock:
        _ttfa_hist.append(ttfa)
        p50 = _p50(list(_ttfa_hist))
    degraded = bool(p50 and p50 > 1200 and len(_ttfa_hist) >= 10)
    _update_status(ttfa_ms=round(ttfa, 2), ttfa_p50_ms=round(p50, 2) if p50 else None, latency_degraded=degraded)
    return {
        "ok": True,
        "ttfa_ms": round(ttfa, 2),
        "text": text,
        "norm_text": norm_text[:200],
        "play": play,
        "tts": {k: tts.get(k) for k in ("ok", "tts_ttfa_ms", "bytes", "mock")},
    }


def process_inbound_utterance(pcm: bytes, headphones: str, listen_lang: str) -> dict:
    from audio_devices import write_wav_pcm16, play_wav_headphones
    from translate_openrouter import translate

    _load_vault()
    ts = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    in_wav = TMP / f"in_in_{ts}.wav"
    out_wav = TMP / f"in_tts_{ts}.wav"
    write_wav_pcm16(in_wav, pcm, 16000)

    def _stt():
        from realtime_twoway import stt_openrouter_transcription, prepare_stt_upload, energy_vad_bounds, stt_live

        vad = energy_vad_bounds(in_wav)
        upload, trim = prepare_stt_upload(in_wav, vad)
        stt = stt_openrouter_transcription(in_wav, upload_path=upload, trim_meta=trim)
        if not stt.get("ok"):
            stt = stt_live(in_wav)
        return stt

    if _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        stt = {"ok": True, "text": "How are you today?", "stt_ms": 1.0, "backend": "mock"}
    else:
        stt = _run_with_timeout(_stt, STT_TIMEOUT_S, {"ok": False, "error": "timeout"})

    if not stt.get("ok"):
        return {"ok": False, "error": f"stt:{stt.get('error')}", "captions_only": True}

    text = (stt.get("text") or "").strip()
    _update_status(last_inbound_text=text[:200])

    tr = translate(text, target_lang=listen_lang, timeout_s=8.0)
    listen_text = tr.get("text") or text
    _update_status(last_listen_text=listen_text[:200])

    # Duck: skip TTS while outbound active
    if _outbound_playing.is_set() or time.time() < _outbound_playing_until:
        return {"ok": True, "ducked": True, "text": text, "listen_text": listen_text, "captions_only": True}

    def _tts():
        from realtime_twoway import tts_stream_pcm

        if _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
            write_wav_pcm16(out_wav, pcm[: min(len(pcm), 8000)] or b"\x00\x00" * 800, 16000)
            return {"ok": True, "mock": True, "tts_ttfa_ms": 3.0}
        return tts_stream_pcm(listen_text, out_wav, reference_wav=None)

    tts = _run_with_timeout(_tts, TTS_TIMEOUT_S, {"ok": False, "error": "timeout"})
    if not tts.get("ok"):
        return {"ok": True, "captions_only": True, "text": text, "listen_text": listen_text, "tts_error": tts.get("error")}

    play = play_wav_headphones(out_wav, headphones)
    return {
        "ok": bool(play.get("ok")),
        "text": text,
        "listen_text": listen_text,
        "translate_ms": tr.get("translate_ms"),
        "play": play,
    }


def _self_echo_active() -> bool:
    return _outbound_playing.is_set() or time.time() < _outbound_playing_until


def _mic_capture_loop(out_q: queue.Queue, mic_name: str) -> None:
    """Capture mic PCM; in MOCK mode pump sample wav once then idle with silence ticks."""
    from audio_devices import mock_mode, read_wav_pcm16

    if mock_mode() or _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        sample = ROOT / "samples" / "real" / "en_01.wav"
        if not sample.is_file():
            sample = ROOT / "samples" / "urdu_sample.wav"
        # Pump a few short utterances from sample for MOCK pipeline
        if sample.is_file():
            pcm, _ = read_wav_pcm16(sample)
            # take first ~1.2s chunks
            chunk = 16000 * 2 * 12 // 10  # 1.2s
            for i in range(0, min(len(pcm), chunk * 3), chunk):
                if _stop.is_set():
                    return
                piece = pcm[i : i + chunk]
                if len(piece) > 16000:  # >0.5s
                    _enqueue(out_q, {"pcm": piece, "t": time.time()})
                time.sleep(0.05)
        # Keep alive idle
        while not _stop.is_set():
            time.sleep(0.25)
        return

    try:
        import sounddevice as sd  # type: ignore
        from audio_devices import list_devices, pick_best_mic, _wasapi_extra

        devices = list_devices()
        mic = pick_best_mic(devices.get("mics") or [], mic_name or "")
        if not mic:
            _update_status(session="NEEDS_RECONNECT", last_error="no_mic")
            return
        rate = 16000
        bpf = int(rate * FRAME_MS / 1000)
        frame_bytes = bpf * 2
        ring = bytearray()
        speech = False
        silence = 0
        start_idx = 0
        frame_i = 0
        last_speech = 0
        silence_need = max(1, SILENCE_END_MS // FRAME_MS)
        pre_frames = max(1, PRE_ROLL_MS // FRAME_MS)
        min_frames = max(1, MIN_UTT_MS // FRAME_MS)
        max_frames = max(1, MAX_UTT_MS // FRAME_MS)
        extra = _wasapi_extra() if "WASAPI" in str(mic.get("hostapi_name") or "").upper() else None
        kwargs = dict(samplerate=rate, channels=1, dtype="int16", device=mic["id"], blocksize=bpf)
        if extra is not None:
            try:
                kwargs["extra_settings"] = extra
            except Exception:
                pass

        with sd.RawInputStream(**kwargs) as stream:
            while not _stop.is_set():
                data, _ov = stream.read(bpf)
                pcm = bytes(data)
                ring.extend(pcm)
                while len(ring) >= frame_bytes * (frame_i + 1):
                    chunk = bytes(ring[frame_i * frame_bytes : (frame_i + 1) * frame_bytes])
                    rms = audioop.rms(chunk, 2)
                    thr = 400
                    if rms >= thr:
                        if not speech:
                            speech = True
                            start_idx = max(0, frame_i - pre_frames)
                        last_speech = frame_i
                        silence = 0
                    elif speech:
                        silence += 1
                        force = (frame_i - start_idx) >= max_frames
                        if silence >= silence_need or force:
                            end = last_speech + 1
                            if end - start_idx >= min_frames:
                                utt = bytes(ring[start_idx * frame_bytes : end * frame_bytes])
                                _enqueue(out_q, {"pcm": utt, "t": time.time()})
                            keep_from = end * frame_bytes
                            ring[:] = ring[keep_from:]
                            frame_i = 0
                            speech = False
                            silence = 0
                            last_speech = 0
                            start_idx = 0
                            continue
                    frame_i += 1
                    max_ring = rate * 2 * 12
                    if len(ring) > max_ring:
                        drop = len(ring) - max_ring
                        ring[:] = ring[drop:]
                        frames_dropped = drop // frame_bytes
                        frame_i = max(0, frame_i - frames_dropped)
                        start_idx = max(0, start_idx - frames_dropped)
                        last_speech = max(0, last_speech - frames_dropped)
    except Exception as exc:
        _update_status(session="NEEDS_RECONNECT", last_error=f"mic:{type(exc).__name__}")
        with _lock:
            _state["reconnects"] = int(_state.get("reconnects") or 0) + 1


def _loopback_capture_loop(in_q: queue.Queue, loopback_name: str, listen_enabled: bool) -> None:
    if not listen_enabled:
        while not _stop.is_set():
            time.sleep(0.5)
        return

    from audio_devices import mock_mode, read_wav_pcm16, is_cable_name

    if mock_mode() or _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        sample = ROOT / "samples" / "real" / "en_02.wav"
        if not sample.is_file():
            sample = ROOT / "samples" / "real" / "en_01.wav"
        if sample.is_file():
            # wait a bit so outbound can run first
            time.sleep(0.3)
            while _self_echo_active() and not _stop.is_set():
                time.sleep(0.05)
            pcm, _ = read_wav_pcm16(sample)
            chunk = 16000 * 2  # 1s
            piece = pcm[:chunk]
            if piece and not _self_echo_active():
                _enqueue(in_q, {"pcm": piece, "t": time.time()})
        while not _stop.is_set():
            time.sleep(0.25)
        return

    if loopback_name and is_cable_name(loopback_name):
        _update_status(last_error="loopback_is_cable_blocked")
        while not _stop.is_set():
            time.sleep(0.5)
        return

    # Best-effort: try PyAudioWPatch loopback; on failure mark reconnect
    try:
        import pyaudiowpatch as pyaudio  # type: ignore

        p = pyaudio.PyAudio()
        # find device
        idx = None
        for i in range(p.get_device_count()):
            info = p.get_device_info_by_index(i)
            name = str(info.get("name") or "")
            if is_cable_name(name):
                continue
            if loopback_name and loopback_name.lower() in name.lower():
                idx = i
                break
            if info.get("isLoopbackDevice") and idx is None:
                idx = i
        if idx is None:
            p.terminate()
            _update_status(last_error="no_loopback_device")
            while not _stop.is_set():
                time.sleep(0.5)
            return

        info = p.get_device_info_by_index(idx)
        rate = int(info.get("defaultSampleRate") or 48000)
        channels = max(1, int(info.get("maxInputChannels") or 1))
        ring = bytearray()
        speech = False
        silence = 0
        frame_ms = FRAME_MS
        # accumulate and convert to 16k mono for VAD

        stream = p.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            input=True,
            input_device_index=idx,
            frames_per_buffer=int(rate * frame_ms / 1000),
        )
        last_poll = time.time()
        while not _stop.is_set():
            try:
                data = stream.read(int(rate * frame_ms / 1000), exception_on_overflow=False)
            except Exception as exc:
                _update_status(session="NEEDS_RECONNECT", last_error=f"loopback:{type(exc).__name__}")
                break
            if _self_echo_active():
                ring.clear()
                speech = False
                silence = 0
                continue
            # downmix + resample to 16k
            if channels > 1:
                data = audioop.tomono(data, 2, 0.5, 0.5)
            if rate != 16000:
                data, _ = audioop.ratecv(data, 2, 1, rate, 16000, None)
            ring.extend(data)
            rms = audioop.rms(data, 2)
            thr = 400
            bpf = int(16000 * frame_ms / 1000) * 2
            if rms >= thr:
                speech = True
                silence = 0
            elif speech:
                silence += 1
                if silence >= max(1, SILENCE_END_MS // frame_ms):
                    # emit utterance
                    if len(ring) >= int(16000 * 0.25) * 2:
                        _enqueue(in_q, {"pcm": bytes(ring), "t": time.time()})
                    ring.clear()
                    speech = False
                    silence = 0
            # force max
            if len(ring) >= int(16000 * (MAX_UTT_MS / 1000.0)) * 2:
                _enqueue(in_q, {"pcm": bytes(ring), "t": time.time()})
                ring.clear()
                speech = False
            # hotplug poll every 3s — lightweight heartbeat only
            if time.time() - last_poll > 3.0:
                last_poll = time.time()
                _heartbeat()
        stream.stop_stream()
        stream.close()
        p.terminate()
    except Exception as exc:
        _update_status(last_error=f"loopback_backend:{type(exc).__name__}")
        while not _stop.is_set():
            time.sleep(0.5)


def _outbound_worker(out_q: queue.Queue, out_device_name: str, use_clone: bool, barge_in: bool) -> None:
    busy = threading.Event()
    cancel = threading.Event()

    while not _stop.is_set():
        try:
            item = out_q.get(timeout=0.2)
        except queue.Empty:
            _update_status(queue_out=out_q.qsize())
            continue
        _update_status(queue_out=out_q.qsize())
        if barge_in and busy.is_set():
            cancel.set()
            time.sleep(0.05)
        cancel.clear()
        busy.set()
        try:
            process_outbound_utterance(item["pcm"], out_device_name, use_clone)
        except Exception as exc:
            _update_status(last_error=f"outbound:{type(exc).__name__}")
        finally:
            busy.clear()


def _inbound_worker(in_q: queue.Queue, headphones: str, listen_lang: str) -> None:
    while not _stop.is_set():
        try:
            item = in_q.get(timeout=0.2)
        except queue.Empty:
            _update_status(queue_in=in_q.qsize())
            continue
        _update_status(queue_in=in_q.qsize())
        try:
            process_inbound_utterance(item["pcm"], headphones, listen_lang)
        except Exception as exc:
            _update_status(last_error=f"inbound:{type(exc).__name__}")


def _watchdog_loop() -> None:
    while not _stop.is_set():
        _heartbeat()
        _update_status(running=True)
        time.sleep(1.0)


def run_session(duration_s: float | None = None) -> dict:
    from audio_devices import (
        load_live_config,
        doctor_audio,
        find_cable_output,
        list_devices,
        pick_best_mic,
        pick_best_speaker,
    )

    _load_vault()
    TMP.mkdir(parents=True, exist_ok=True)
    cfg = load_live_config()
    devices = list_devices()
    output_mode = (cfg.get("output_mode") or "cable").lower()
    doc = doctor_audio(cfg)
    if not doc.get("ok") and not _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        _update_status(session="PREFLIGHT_FAIL", running=False, last_error=",".join(doc.get("codes") or []))
        _write_json(STATUS, {**_state, "preflight": doc})
        return {"ok": False, "error": "preflight_fail", "preflight": doc}

    cable = find_cable_output(devices.get("outputs") or [])
    mic = pick_best_mic(devices.get("mics") or [], cfg.get("mic_name") or devices.get("default_input_name") or "")
    hp_dev = pick_best_speaker(devices.get("outputs") or [], cfg.get("headphones_name") or devices.get("default_output_name") or "")
    mic_name = (mic or {}).get("name") or cfg.get("mic_name") or "MOCK_Mic"
    hp = (hp_dev or {}).get("name") or "MOCK_Headphones"

    if output_mode == "direct":
        # Local test: clone voice plays on laptop/USB speakers (not Zoom)
        out_device = hp
    else:
        out_device = cfg.get("cable_out_name") or (cable.get("name") if cable else "")
        if not out_device and _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
            out_device = "CABLE Input (VB-Audio Virtual Cable)"

    loop_name = cfg.get("loopback_name") or ""
    if not loop_name and devices.get("loopbacks"):
        loop_name = devices["loopbacks"][0].get("name") or ""
    listen_lang = cfg.get("listen_lang") or "ur"
    listen_enabled = bool(cfg.get("listen_enabled", True))
    use_clone = bool(cfg.get("use_clone", True))
    barge_in = bool(cfg.get("barge_in", True))

    if use_clone and not ENROLL.is_file() and not _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        _update_status(session="PREFLIGHT_FAIL", last_error="NO_ENROLL")
        return {"ok": False, "error": "NO_ENROLL"}

    out_q: queue.Queue = queue.Queue(maxsize=QUEUE_MAX + 1)
    in_q: queue.Queue = queue.Queue(maxsize=QUEUE_MAX + 1)

    _update_status(
        session="RUNNING",
        running=True,
        listen_enabled=listen_enabled,
        output_mode=output_mode,
        devices={
            "mic": mic_name,
            "mic_kind": (mic or {}).get("kind"),
            "cable_out": out_device if output_mode == "cable" else None,
            "out_device": out_device,
            "headphones": hp,
            "speaker_kind": (hp_dev or {}).get("kind"),
            "loopback": loop_name,
        },
        listen_lang=listen_lang,
    )
    _heartbeat()

    threads = [
        threading.Thread(target=_mic_capture_loop, args=(out_q, mic_name), name="mic", daemon=True),
        threading.Thread(target=_outbound_worker, args=(out_q, out_device, use_clone, barge_in), name="out", daemon=True),
        threading.Thread(target=_loopback_capture_loop, args=(in_q, loop_name, listen_enabled), name="loop", daemon=True),
        threading.Thread(target=_inbound_worker, args=(in_q, hp, listen_lang), name="in", daemon=True),
        threading.Thread(target=_watchdog_loop, name="wd", daemon=True),
    ]
    for t in threads:
        t.start()

    def _sig(*_a):
        _stop.set()

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    t0 = time.time()
    try:
        while not _stop.is_set():
            if duration_s is not None and (time.time() - t0) >= duration_s:
                _stop.set()
                break
            time.sleep(0.2)
    finally:
        _stop.set()
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if all(not t.is_alive() for t in threads[:4]):
                break
            time.sleep(0.05)
        _update_status(session="STOPPED", running=False)
        _write_json(HEARTBEAT, {"pid": os.getpid(), "utc": _utc(), "alive": False})

    return {"ok": True, "status": dict(_state)}


def main() -> int:
    ap = argparse.ArgumentParser(description="EchoVox live call session")
    ap.add_argument("--duration", type=float, default=None, help="Exit after N seconds (tests)")
    ap.add_argument("--mock", action="store_true", help="Force ECHOVOX_LIVE_MOCK=1")
    args = ap.parse_args()
    if args.mock:
        os.environ["ECHOVOX_LIVE_MOCK"] = "1"
    # Ensure ROOT for children
    os.environ["ECHOVOX_LIVE_ROOT"] = str(ROOT)
    result = run_session(duration_s=args.duration)
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
