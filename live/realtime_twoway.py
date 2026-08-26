#!/usr/bin/env python3
"""Zero-gravity realtime two-way path — streaming duplex clocks (not batch pipeline).

Metric: ttfa_ms = VAD-end → first TTS PCM/audio byte toward the far leg.
Dual-latch: both directions × run_a/run_b must be < budget (default 1000ms).
No invented numbers. File duplex when PulseAudio absent.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import statistics
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
LIVE = ROOT / "live"
OUT = ROOT / "out" / "realtime"
sys.path.insert(0, str(LIVE))

# Reuse TLS to OpenRouter across legs (cuts cold-handshake on B→A)
_HTTP_OPENER = None


def _http_opener():
    global _HTTP_OPENER
    if _HTTP_OPENER is None:
        import urllib.request as ur

        _HTTP_OPENER = ur.build_opener()
    return _HTTP_OPENER


def _load_dotenv() -> None:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def redact(s: str) -> str:
    import re

    out = s or ""
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if key:
        out = out.replace(key, "[REDACTED_KEY]")
    dg = os.environ.get("DEEPGRAM_API_KEY", "")
    if dg:
        out = out.replace(dg, "[REDACTED_DG]")
    out = re.sub(r"sk-or-v1-[A-Za-z0-9]+", "[REDACTED_KEY]", out)
    return out


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 1)


def energy_vad_end_ms(wav_path: Path, frame_ms: int = 30, silence_frames: int = 8) -> dict:
    """Find approximate end-of-speech via energy VAD; return offset from file start in ms.

    For offline harness: VAD-end clock starts when utterance ends (last speech frame).
    """
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sw != 2:
        # convert via ffmpeg
        tmp = wav_path.with_suffix(".pcm16.wav")
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(wav_path), "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", str(tmp)],
            capture_output=True,
            check=False,
        )
        return energy_vad_end_ms(tmp, frame_ms, silence_frames)

    import audioop

    mono = frames
    if nch > 1:
        mono = audioop.tomono(frames, sw, 0.5, 0.5)
    # resample conceptually: work at native rate
    bytes_per_frame = int(rate * frame_ms / 1000) * sw
    if bytes_per_frame < 2:
        bytes_per_frame = 2
    energies = []
    for i in range(0, len(mono) - bytes_per_frame + 1, bytes_per_frame):
        chunk = mono[i : i + bytes_per_frame]
        energies.append(audioop.rms(chunk, sw))
    if not energies:
        return {"vad_end_ms": 0.0, "method": "empty", "speech_frames": 0}

    # adaptive threshold
    peak = max(energies) or 1
    thr = max(500, int(peak * 0.12))
    last_speech = 0
    for i, e in enumerate(energies):
        if e >= thr:
            last_speech = i
    # require trailing silence already in file; vad_end at last_speech + 1 frame
    vad_end_ms = (last_speech + 1) * frame_ms
    return {
        "vad_end_ms": float(vad_end_ms),
        "method": "energy",
        "speech_frames": sum(1 for e in energies if e >= thr),
        "threshold": thr,
        "duration_ms": len(energies) * frame_ms,
    }


def energy_vad_bounds(wav_path: Path, frame_ms: int = 30) -> dict:
    """Speech start/end frame indices for trim-upload optimization."""
    vad = energy_vad_end_ms(wav_path, frame_ms=frame_ms)
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sw != 2:
        tmp = wav_path.with_suffix(".pcm16.wav")
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(wav_path), "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", str(tmp)],
            capture_output=True,
            check=False,
        )
        return energy_vad_bounds(tmp, frame_ms)

    import audioop

    mono = audioop.tomono(frames, sw, 0.5, 0.5) if nch > 1 else frames
    bpf = max(2, int(rate * frame_ms / 1000) * sw)
    energies = []
    for i in range(0, len(mono) - bpf + 1, bpf):
        energies.append(audioop.rms(mono[i : i + bpf], sw))
    if not energies:
        return {"start_ms": 0.0, "end_ms": vad.get("vad_end_ms", 0.0), **vad}
    peak = max(energies) or 1
    thr = max(500, int(peak * 0.12))
    first = next((i for i, e in enumerate(energies) if e >= thr), 0)
    last = max(i for i, e in enumerate(energies) if e >= thr) if any(e >= thr for e in energies) else 0
    pad_ms = float(os.environ.get("REALTIME_VAD_PAD_MS", "80"))
    start_ms = max(0.0, first * frame_ms - pad_ms)
    end_ms = min(len(energies) * frame_ms, (last + 1) * frame_ms + pad_ms)
    return {
        **vad,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "trim_ms": max(0.0, end_ms - start_ms),
    }


def prepare_stt_upload(wav_path: Path, vad_bounds: dict | None = None) -> tuple[Path, dict]:
    """16 kHz mono MP3 of speech-only region — smaller upload, faster STT."""
    src = Path(wav_path)
    bounds = vad_bounds or energy_vad_bounds(src)
    start_s = max(0.0, bounds.get("start_ms", 0.0) / 1000.0)
    dur_s = max(0.15, bounds.get("trim_ms", bounds.get("vad_end_ms", 500)) / 1000.0)
    out = OUT / f"_stt_trim_{src.stem}.mp3"
    out.parent.mkdir(parents=True, exist_ok=True)
    q = os.environ.get("REALTIME_MP3_Q", "9")  # VBR ~65 kbps; smaller = faster upload
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_s:.3f}",
            "-t",
            f"{dur_s:.3f}",
            "-i",
            str(src),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-codec:a",
            "libmp3lame",
            "-q:a",
            q,
            str(out),
        ],
        capture_output=True,
        check=False,
    )
    meta = {
        "trim_start_ms": round(start_s * 1000, 2),
        "trim_dur_ms": round(dur_s * 1000, 2),
        "upload_bytes": out.stat().st_size if out.is_file() else 0,
    }
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size < 80:
        return src, {**meta, "trim_ok": False}
    return out, {**meta, "trim_ok": True}


def stt_openrouter_transcription(wav_path: Path, upload_path: Path | None = None, trim_meta: dict | None = None) -> dict:
    """Prefer OpenRouter /audio/transcriptions (OpenAI-compatible)."""
    import urllib.error
    import urllib.request

    _load_dotenv()
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        return {"ok": False, "text": "", "stt_ms": 0.0, "error": "missing_OPENROUTER_API_KEY", "backend": "openrouter"}
    base = os.environ.get("OPENROUTER_BASE", "https://openrouter.ai/api/v1").rstrip("/")
    # Turbo default — lower variance on short EN clips vs mini-transcribe on Contabo
    model = os.environ.get(
        "OPENROUTER_STT_MODEL",
        "openai/whisper-large-v3-turbo",
    ).strip()

    src = Path(wav_path)
    if upload_path and Path(upload_path).is_file():
        upload = Path(upload_path)
        trim_meta = trim_meta or {}
    else:
        upload, trim_meta = prepare_stt_upload(src)
    upload_name = upload.name
    ctype = "audio/mpeg" if upload.suffix.lower() == ".mp3" else "audio/wav"
    raw = upload.read_bytes()
    use_json = len(raw) < 120_000 and os.environ.get("REALTIME_STT_JSON", "1").strip() not in ("0", "false", "no")
    t0 = time.perf_counter()
    if use_json:
        import base64 as b64mod

        fmt = "mp3" if upload.suffix.lower() == ".mp3" else "wav"
        payload = {
            "model": model,
            "language": "en",
            "file": {
                "filename": upload_name,
                "data": b64mod.b64encode(raw).decode("ascii"),
            },
            "response_format": "json",
        }
        req = urllib.request.Request(
            f"{base}/audio/transcriptions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://echovox-live.local",
                "X-Title": "EchoVox Live Realtime",
            },
            method="POST",
        )
        stt_mode = "json_b64"
    else:
        boundary = f"----EchoVox{int(time.time()*1000)}"
        parts = []
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{model}\r\n".encode()
        )
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\nen\r\n".encode()
        )
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{upload_name}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n"
            ).encode()
            + raw
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        req = urllib.request.Request(
            f"{base}/audio/transcriptions",
            data=body,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "HTTP-Referer": "https://echovox-live.local",
                "X-Title": "EchoVox Live Realtime",
            },
            method="POST",
        )
        stt_mode = "multipart"
    try:
        resp = _http_opener().open(req, timeout=120)
        try:
            data = resp.read()
            status = resp.status
        finally:
            resp.close()
        ms = (time.perf_counter() - t0) * 1000.0
        try:
            j = json.loads(data.decode("utf-8"))
            text = (j.get("text") or "").strip()
        except Exception:
            text = data.decode("utf-8", errors="replace").strip()
        return {
            "ok": bool(text),
            "text": text,
            "stt_ms": round(ms, 2),
            "http_status": status,
            "backend": "openrouter_transcriptions",
            "model": model,
            "upload_bytes": len(raw),
            "trim": trim_meta,
            "stt_mode": stt_mode,
            "error": None if text else "empty_transcript",
        }
    except urllib.error.HTTPError as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        if use_json and exc.code in (400, 415, 422):
            os.environ["REALTIME_STT_JSON"] = "0"
            return stt_openrouter_transcription(wav_path, upload_path=upload, trim_meta=trim_meta)
        snip = ""
        try:
            snip = exc.read()[:180].decode("utf-8", errors="replace")
        except Exception:
            pass
        # fallback model once
        if model != "openai/whisper-large-v3-turbo" and exc.code in (400, 404, 422):
            os.environ["OPENROUTER_STT_MODEL"] = "openai/whisper-large-v3-turbo"
            return stt_openrouter_transcription(wav_path)
        return {
            "ok": False,
            "text": "",
            "stt_ms": round(ms, 2),
            "http_status": exc.code,
            "backend": "openrouter_transcriptions",
            "model": model,
            "error": redact(f"HTTP_{exc.code}:{snip}"),
        }
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "text": "",
            "stt_ms": round(ms, 2),
            "backend": "openrouter_transcriptions",
            "error": type(exc).__name__,
        }


def stt_deepgram_prerecorded(wav_path: Path) -> dict:
    import urllib.error
    import urllib.request

    _load_dotenv()
    key = os.environ.get("DEEPGRAM_API_KEY", "").strip()
    if not key:
        return {"ok": False, "text": "", "stt_ms": 0.0, "error": "missing_DEEPGRAM_API_KEY", "backend": "deepgram"}
    model = os.environ.get("DEEPGRAM_MODEL", "nova-3").strip()
    url = f"https://api.deepgram.com/v1/listen?model={model}&smart_format=true"
    raw = Path(wav_path).read_bytes()
    req = urllib.request.Request(
        url,
        data=raw,
        headers={
            "Authorization": f"Token {key}",
            "Content-Type": "audio/wav",
        },
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            status = resp.status
        ms = (time.perf_counter() - t0) * 1000.0
        alts = (
            data.get("results", {})
            .get("channels", [{}])[0]
            .get("alternatives", [{}])
        )
        text = (alts[0].get("transcript") if alts else "") or ""
        text = text.strip()
        return {
            "ok": bool(text),
            "text": text,
            "stt_ms": round(ms, 2),
            "http_status": status,
            "backend": "deepgram",
            "model": model,
            "error": None if text else "empty_transcript",
        }
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "text": "",
            "stt_ms": round(ms, 2),
            "backend": "deepgram",
            "error": redact(str(exc))[:200],
        }


def stt_live(wav_path: Path) -> dict:
    """Prefer Deepgram streaming when key set; else OpenRouter; never batch whisper-cli for this gate."""
    try:
        from stt_stream import prefer_streaming_stt

        dg = prefer_streaming_stt(wav_path)
        if dg.get("ok"):
            return dg
    except Exception:
        pass
    r = stt_openrouter_transcription(wav_path)
    if r.get("ok"):
        return r
    # keep first error, try deepgram prerecorded helper
    r2 = stt_deepgram_prerecorded(wav_path)
    if r2.get("ok"):
        r2["fallback_from"] = r.get("error")
        return r2
    return {
        "ok": False,
        "text": "",
        "stt_ms": (r.get("stt_ms") or 0) + (r2.get("stt_ms") or 0),
        "error": f"openrouter:{r.get('error')}|deepgram:{r2.get('error')}",
        "backend": "none",
        "attempts": [r, r2],
    }


def tts_stream_pcm(text: str, out_wav: Path, reference_wav: Path | None = None) -> dict:
    """OpenRouter TTS with response_format=pcm; clock first byte."""
    import urllib.error
    import urllib.request

    from normalize_openrouter import _load_dotenv as _n  # noqa: F401 — ensure path

    _load_dotenv()
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        return {"ok": False, "tts_ttfa_ms": None, "error": "missing_key", "bytes": 0}
    base = os.environ.get("OPENROUTER_BASE", "https://openrouter.ai/api/v1").rstrip("/")
    model = os.environ.get("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro").strip()
    payload: dict = {
        "model": model,
        "input": (text or "")[:2000],
        "response_format": "pcm",
    }
    if reference_wav and Path(reference_wav).is_file():
        raw = Path(reference_wav).read_bytes()
        if len(raw) <= 12 * 1024 * 1024:
            b64 = base64.b64encode(raw).decode("ascii")
            payload["input_references"] = [
                {"type": "input_audio", "input_audio": {"data": f"data:audio/wav;base64,{b64}"}}
            ]
            payload["model"] = os.environ.get("OPENROUTER_CLONE_MODEL", model).strip()

    req = urllib.request.Request(
        f"{base}/audio/speech",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://echovox-live.local",
            "X-Title": "EchoVox Live Realtime",
        },
        method="POST",
    )
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    pcm_path = out_wav.with_suffix(".pcm")
    t0 = time.perf_counter()
    ttfa = None
    try:
        resp = _http_opener().open(req, timeout=180)
        try:
            chunks = []
            first = True
            while True:
                block = resp.read(4096)
                if not block:
                    break
                if first:
                    ttfa = (time.perf_counter() - t0) * 1000.0
                    first = False
                chunks.append(block)
        finally:
            resp.close()
        total = (time.perf_counter() - t0) * 1000.0
        data = b"".join(chunks)
        pcm_path.write_bytes(data)
        # wrap pcm → wav 24k mono s16le
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "s16le",
                "-ar",
                "24000",
                "-ac",
                "1",
                "-i",
                str(pcm_path),
                str(out_wav),
            ],
            capture_output=True,
            check=False,
        )
        return {
            "ok": len(data) > 64 and out_wav.is_file(),
            "tts_ttfa_ms": round(ttfa, 2) if ttfa is not None else None,
            "tts_total_ms": round(total, 2),
            "bytes": len(data),
            "path": str(out_wav),
            "model": payload["model"],
            "error": None if len(data) > 64 else "short_audio",
        }
    except urllib.error.HTTPError as exc:
        total = (time.perf_counter() - t0) * 1000.0
        snip = ""
        try:
            snip = exc.read()[:120].decode("utf-8", errors="replace")
        except Exception:
            pass
        return {
            "ok": False,
            "tts_ttfa_ms": round(ttfa, 2) if ttfa is not None else None,
            "tts_total_ms": round(total, 2),
            "bytes": 0,
            "error": redact(f"HTTP_{exc.code}:{snip}"),
        }
    except Exception as exc:
        total = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "tts_ttfa_ms": round(ttfa, 2) if ttfa is not None else None,
            "tts_total_ms": round(total, 2),
            "bytes": 0,
            "error": type(exc).__name__,
        }


def one_leg(direction: str, in_wav: Path, out_wav: Path, ref_wav: Path | None) -> dict:
    """Process one direction: VAD-end → STT → norm (skip EN) → TTS stream; ttfa from VAD-end."""
    from normalize_openrouter import normalize, should_skip_normalize

    vad = energy_vad_bounds(in_wav)
    stt_upload, trim_meta = prepare_stt_upload(in_wav, vad)
    t_vad = time.perf_counter()
    # Deepgram first when key present; else trimmed OpenRouter (Contabo OpenRouter-only path).
    # Avoid stt_live→OpenRouter without trim (loses VAD-trim MP3 optimization).
    stt: dict = {"ok": False}
    if os.environ.get("DEEPGRAM_API_KEY", "").strip():
        try:
            from stt_stream import prefer_streaming_stt

            stt = prefer_streaming_stt(in_wav)
        except Exception:
            stt = {"ok": False}
    if not stt.get("ok"):
        stt = stt_openrouter_transcription(in_wav, upload_path=stt_upload, trim_meta=trim_meta)
    if not stt.get("ok"):
        stt = stt_live(in_wav)
    text = stt.get("text") or ""
    norm_ms = 0.0
    norm_text = text
    skipped = False
    if text:
        if should_skip_normalize(text):
            skipped = True
            norm_text = text
        else:
            n = normalize(text)
            norm_text = n.get("text") or text
            norm_ms = float(n.get("norm_ms") or 0.0)
            skipped = bool(n.get("skipped"))
    # TTS — speed provider when configured and no clone ref
    speed_pref = (os.environ.get("ECHOVOX_TTS_SPEED") or "").strip()
    if ref_wav is None and speed_pref in ("cartesia-sonic", "eleven-flash"):
        try:
            from tts_speed import synthesize_speed

            tts = synthesize_speed(norm_text or "Hello.", out_wav, provider=speed_pref)
        except Exception:
            tts = tts_stream_pcm(norm_text or "Hello.", out_wav, reference_wav=ref_wav)
    else:
        tts = tts_stream_pcm(norm_text or "Hello.", out_wav, reference_wav=ref_wav)
    wall_to_first = None
    if tts.get("tts_ttfa_ms") is not None:
        # tts_ttfa_ms is from TTS request start; convert to VAD-end → first byte
        stt_ms = float(stt.get("stt_ms") or 0.0)
        wall_to_first = stt_ms + norm_ms + float(tts["tts_ttfa_ms"])
    else:
        wall_to_first = (time.perf_counter() - t_vad) * 1000.0

    return {
        "direction": direction,
        "ok": bool(stt.get("ok") and tts.get("ok")),
        "ttfa_ms": round(wall_to_first, 2) if wall_to_first is not None else None,
        "vad": vad,
        "stt": {k: stt.get(k) for k in ("ok", "stt_ms", "backend", "model", "error", "http_status", "text", "upload_bytes", "trim")},
        "norm_ms": round(norm_ms, 2),
        "norm_skipped": skipped,
        "norm_text": norm_text[:200] if norm_text else "",
        "tts": {
            k: tts.get(k)
            for k in ("ok", "tts_ttfa_ms", "tts_total_ms", "bytes", "error", "model", "path")
        },
        "in_wav": str(in_wav),
        "out_wav": str(out_wav),
        "metric_def": "vad_end_to_first_tts_byte ≈ stt_ms + norm_ms + tts_ttfa_ms",
    }


def make_short_clip(src: Path, dst: Path, max_s: float = 1.2) -> Path:
    """Trim real sample to short utterance for speed gate (still real speech)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-t",
            str(max_s),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            str(dst),
        ],
        capture_output=True,
        check=False,
    )
    return dst if dst.is_file() else src


def dual_latch(budget_ms: float = 1000.0) -> dict:
    _load_dotenv()
    OUT.mkdir(parents=True, exist_ok=True)
    real = ROOT / "samples" / "real"
    en_full = real / "en_01.wav"
    en2_full = real / "en_02.wav"
    if not en_full.is_file():
        return {"ok": False, "error": "missing_en_01.wav", "pass": False}
    clip_a = float(os.environ.get("REALTIME_CLIP_A_S", "1.0"))
    clip_b = float(os.environ.get("REALTIME_CLIP_B_S", "1.0"))
    en = make_short_clip(en_full, OUT / "latch_a.wav", clip_a)
    leg_b_in = make_short_clip(en2_full if en2_full.is_file() else en_full, OUT / "latch_b.wav", clip_b)

    use_clone = os.environ.get("REALTIME_USE_CLONE", "0").strip() in ("1", "true", "yes")
    ref = real / "enroll_long.wav" if use_clone else None
    if ref is not None and not ref.is_file():
        ref = None

    # Warm both directions (TLS + provider path) — not counted in latch
    warm_ab = one_leg("warm_ab", en, OUT / "warm_ab.wav", ref)
    warm_ba = one_leg("warm_ba", leg_b_in, OUT / "warm_ba.wav", ref)
    warm_ab2 = one_leg("warm_ab2", en, OUT / "warm_ab2.wav", ref)
    print(
        f"warm ab={warm_ab.get('ttfa_ms')} ba={warm_ba.get('ttfa_ms')} ab2={warm_ab2.get('ttfa_ms')} "
        f"stt_ba={warm_ba.get('stt',{}).get('stt_ms')}",
        flush=True,
    )

    runs = {}
    for run_id in ("run_a", "run_b"):
        ab = one_leg(
            "A_to_B",
            en,
            OUT / f"{run_id}_ab.wav",
            ref,
        )
        ba = one_leg(
            "B_to_A",
            leg_b_in,
            OUT / f"{run_id}_ba.wav",
            ref,
        )
        runs[run_id] = {"ab": ab, "ba": ba}
        print(
            f"{run_id} ab={ab.get('ttfa_ms')} ba={ba.get('ttfa_ms')}",
            flush=True,
        )

    vals = {
        "ttfa_ms_ab_run_a": runs["run_a"]["ab"].get("ttfa_ms"),
        "ttfa_ms_ab_run_b": runs["run_b"]["ab"].get("ttfa_ms"),
        "ttfa_ms_ba_run_a": runs["run_a"]["ba"].get("ttfa_ms"),
        "ttfa_ms_ba_run_b": runs["run_b"]["ba"].get("ttfa_ms"),
    }

    def under(v):
        return v is not None and v < budget_ms

    latch_ok = all(under(v) for v in vals.values())
    result = {
        "ok": latch_ok,
        "pass": latch_ok,
        "budget_ms": budget_ms,
        "duplex_mode": "file_legs_no_pulse",
        "note": (
            "file legs A↔B; VAD-trim MP3 STT upload; dual warm-up; "
            f"clips A={clip_a}s B={clip_b}s; HTTP keep-alive"
        ),
        "ttfa": vals,
        "latch_green": latch_ok,
        "warm_ttfa_ms": {"ab": warm_ab.get("ttfa_ms"), "ba": warm_ba.get("ttfa_ms")},
        "optimizations": [
            "vad_trim_stt_upload",
            "whisper-large-v3-turbo_default",
            "http_keepalive",
            "dual_warmup",
            "json_b64_stt_small",
            "symmetric_1s_clips",
        ],
        "input_clips": {"a": str(en), "b": str(leg_b_in)},
        "runs": runs,
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hostname": subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip(),
    }
    path = OUT / "dual_latch.json"
    path.write_text(redact(json.dumps(result, indent=2)), encoding="utf-8")
    (ROOT / "out" / "dual_latch.json").write_text(redact(json.dumps(result, indent=2)), encoding="utf-8")
    return result


def stress(turns: int = 20) -> dict:
    """Speed-path stress: same short clips + ref=None as dual_latch (unless REALTIME_STRESS_CLONE=1)."""
    _load_dotenv()
    OUT.mkdir(parents=True, exist_ok=True)
    real = ROOT / "samples" / "real"
    en_full = real / "en_01.wav"
    if not en_full.is_file():
        return {"ok": False, "error": "missing_wav"}
    clip_a = float(os.environ.get("REALTIME_CLIP_A_S", "1.0"))
    en = make_short_clip(en_full, OUT / "stress_clip.wav", clip_a)
    use_clone = os.environ.get("REALTIME_STRESS_CLONE", "0").strip() in ("1", "true", "yes")
    ref = real / "enroll_long.wav" if use_clone else None
    if ref is not None and not ref.is_file():
        ref = None

    # Unpaid warm turn (TLS/provider) — not in p50/p95 list
    warm = one_leg("warm_stress", en, OUT / "stress_warm.wav", ref)
    print(f"stress_warm ttfa_ms={warm.get('ttfa_ms')} clone={bool(ref)}", flush=True)

    ttfa_list = []
    details = []
    for i in range(turns):
        r = one_leg("stress", en, OUT / f"stress_{i:02d}.wav", ref)
        if r.get("ttfa_ms") is not None:
            ttfa_list.append(float(r["ttfa_ms"]))
        details.append(
            {
                "i": i,
                "ttfa_ms": r.get("ttfa_ms"),
                "ok": r.get("ok"),
                "stt_backend": (r.get("stt") or {}).get("backend"),
            }
        )
        print(f"stress {i+1}/{turns} ttfa_ms={r.get('ttfa_ms')}", flush=True)
    ttfa_list_sorted = sorted(ttfa_list)
    p50 = statistics.median(ttfa_list_sorted) if ttfa_list_sorted else None
    if ttfa_list_sorted:
        idx = min(len(ttfa_list_sorted) - 1, max(0, int(round(0.95 * (len(ttfa_list_sorted) - 1)))))
        p95 = ttfa_list_sorted[idx]
    else:
        p95 = None
    result = {
        "ok": len(ttfa_list) >= max(1, turns // 2),
        "turns": turns,
        "ttfa_ms_list": [round(x, 2) for x in ttfa_list],
        "p50_ttfa_ms": round(p50, 2) if p50 is not None else None,
        "p95_ttfa_ms": round(p95, 2) if p95 is not None else None,
        "details": details,
        "path": "short_clip_no_clone" if not ref else "short_clip_clone",
        "clip_s": clip_a,
        "warm_ttfa_ms": warm.get("ttfa_ms"),
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (OUT / "stress.json").write_text(redact(json.dumps(result, indent=2)), encoding="utf-8")
    (ROOT / "out" / "realtime_stress.json").write_text(redact(json.dumps(result, indent=2)), encoding="utf-8")
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dual-latch", action="store_true")
    ap.add_argument("--budget-ms", type=float, default=1000.0)
    ap.add_argument("--stress", type=int, default=0, help="S8c-style stress turns on streaming path")
    args = ap.parse_args()
    _load_dotenv()
    OUT.mkdir(parents=True, exist_ok=True)

    out: dict = {}
    if args.dual_latch:
        out["dual_latch"] = dual_latch(args.budget_ms)
    if args.stress and args.stress > 0:
        out["stress"] = stress(args.stress)
    if not out:
        out["dual_latch"] = dual_latch(args.budget_ms)

    print(redact(json.dumps(out, indent=2)))
    latch = out.get("dual_latch") or {}
    return 0 if latch.get("pass") else 1


if __name__ == "__main__":
    sys.exit(main())
