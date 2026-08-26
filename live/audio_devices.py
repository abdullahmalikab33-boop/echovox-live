#!/usr/bin/env python3
"""Audio device enumeration + doctor for EchoVox (Windows-first).

Supports laptop built-in AND USB mics/speakers (and BT). Prefers WASAPI
shared + auto_convert per sounddevice docs. CABLE remains Zoom outbound path.
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
RUNTIME = ROOT / "out" / "runtime"
LIVE_CFG = RUNTIME / "live_config.json"

CABLE_MARKERS = ("cable", "vb-audio", "vb audio", "virtual cable")
USB_MARKERS = ("usb", "logitech", "blue yeti", "yeti", "snowball", "fifine", "samson", "hyperx", "rade")
BT_MARKERS = ("bluetooth", "hands-free", "headset earphone", "airpods", "buds")
BUILTIN_MARKERS = (
    "realtek", "conexant", "intel", "high definition", "microphone array",
    "internal", "built-in", "builtin", "speakers (", "speaker (",
)
MAPPER_MARKERS = ("mapper", "primary sound", "microsoft sound mapper", "stereo mix")
INTERNAL_RATE = 16000


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def mock_mode() -> bool:
    return _truthy(os.environ.get("ECHOVOX_LIVE_MOCK"))


def _norm_name(name: str) -> str:
    return (name or "").strip().lower()


def is_cable_name(name: str) -> bool:
    n = _norm_name(name)
    return any(m in n for m in CABLE_MARKERS)


def classify_device(name: str) -> str:
    """Return kind: cable | usb | bluetooth | builtin | virtual | other."""
    n = _norm_name(name)
    if any(m in n for m in CABLE_MARKERS):
        return "cable"
    if any(m in n for m in MAPPER_MARKERS):
        return "virtual"
    if any(m in n for m in BT_MARKERS):
        return "bluetooth"
    if any(m in n for m in USB_MARKERS):
        return "usb"
    if any(m in n for m in BUILTIN_MARKERS):
        return "builtin"
    # Heuristic: "Microphone (Something)" without USB often laptop array
    if "microphone" in n or "speakers" in n or "headphones" in n:
        return "builtin"
    return "other"


def load_live_config() -> dict:
    defaults = {
        "mic_name": "",
        "cable_out_name": "",
        "headphones_name": "",
        "loopback_name": "",
        "listen_lang": os.environ.get("ECHOVOX_LISTEN_LANG", "ur"),
        "listen_enabled": True,
        "use_clone": True,
        "barge_in": _truthy(os.environ.get("ECHOVOX_BARGE_IN", "1")),
        # cable = Zoom path; direct = play clone to selected speakers (local test)
        "output_mode": os.environ.get("ECHOVOX_OUTPUT_MODE", "cable"),
    }
    if LIVE_CFG.is_file():
        try:
            data = json.loads(LIVE_CFG.read_text(encoding="utf-8"))
            defaults.update({k: v for k, v in data.items() if v is not None})
        except Exception:
            pass
    for key, env in (
        ("mic_name", "ECHOVOX_MIC_NAME"),
        ("cable_out_name", "ECHOVOX_CABLE_OUT_NAME"),
        ("headphones_name", "ECHOVOX_HEADPHONES_NAME"),
        ("loopback_name", "ECHOVOX_LOOPBACK_NAME"),
        ("listen_lang", "ECHOVOX_LISTEN_LANG"),
        ("output_mode", "ECHOVOX_OUTPUT_MODE"),
    ):
        if os.environ.get(env):
            defaults[key] = os.environ[env]
    return defaults


def save_live_config(updates: dict) -> dict:
    cfg = load_live_config()
    cfg.update({k: v for k, v in updates.items() if v is not None})
    RUNTIME.mkdir(parents=True, exist_ok=True)
    LIVE_CFG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def _hostapi_name(sd, hostapi_idx) -> str:
    try:
        apis = sd.query_hostapis()
        if isinstance(hostapi_idx, int) and 0 <= hostapi_idx < len(apis):
            return str(apis[hostapi_idx].get("name") or "")
    except Exception:
        pass
    return ""


def _wasapi_extra():
    """Shared mode + auto_convert — required for USB/laptop rate mismatch."""
    try:
        import sounddevice as sd  # type: ignore

        return sd.WasapiSettings(exclusive=False, auto_convert=True)
    except Exception:
        return None


def _list_sounddevice() -> dict[str, Any]:
    mics: list[dict] = []
    outputs: list[dict] = []
    try:
        import sounddevice as sd  # type: ignore

        hostapis = []
        try:
            hostapis = list(sd.query_hostapis())
        except Exception:
            hostapis = []

        for i, d in enumerate(sd.query_devices()):
            name = str(d.get("name") or f"device_{i}")
            host_idx = d.get("hostapi")
            host_name = ""
            try:
                if isinstance(host_idx, int) and hostapis:
                    host_name = str(hostapis[host_idx].get("name") or "")
            except Exception:
                host_name = _hostapi_name(sd, host_idx)
            kind = classify_device(name)
            entry = {
                "id": i,
                "name": name,
                "label": f"[{kind}] {name}",
                "max_input_channels": int(d.get("max_input_channels") or 0),
                "max_output_channels": int(d.get("max_output_channels") or 0),
                "default_samplerate": float(d.get("default_samplerate") or 0),
                "hostapi": host_idx,
                "hostapi_name": host_name,
                "is_cable": kind == "cable",
                "kind": kind,
                "prefer": "WASAPI" in host_name.upper(),
                "backend": "sounddevice",
            }
            if entry["max_input_channels"] > 0 and kind != "virtual":
                mics.append(entry)
            if entry["max_output_channels"] > 0 and kind != "virtual":
                outputs.append(entry)

        # Prefer WASAPI entries when duplicates share base name
        mics = _dedupe_prefer_wasapi(mics)
        outputs = _dedupe_prefer_wasapi(outputs)

        default_in = None
        default_out = None
        try:
            default_in = sd.query_devices(kind="input")
            default_out = sd.query_devices(kind="output")
        except Exception:
            pass
        return {
            "mics": mics,
            "outputs": outputs,
            "default_input_name": (default_in or {}).get("name") if isinstance(default_in, dict) else None,
            "default_output_name": (default_out or {}).get("name") if isinstance(default_out, dict) else None,
            "backend": "sounddevice",
            "ok": True,
            "hostapis": [str(h.get("name") or "") for h in hostapis],
        }
    except Exception as exc:
        return {
            "mics": [],
            "outputs": [],
            "default_input_name": None,
            "default_output_name": None,
            "backend": "sounddevice",
            "ok": False,
            "error": f"{type(exc).__name__}:{exc}",
        }


def _base_name(name: str) -> str:
    """Strip hostapi suffixes for dedupe — 'Mic (Realtek), Windows WASAPI' → mic realtek."""
    n = _norm_name(name)
    for sep in (", windows", " windows ", " (mmes", " mme", " directsound", " wasapi", " wdm-ks"):
        if sep in n:
            n = n.split(sep)[0]
    return n.strip(" ,")


def _dedupe_prefer_wasapi(devices: list[dict]) -> list[dict]:
    """Collapse MME/DirectSound/WASAPI/WDM duplicates; keep best host API per device."""
    # Prefer WASAPI >> DirectSound >> MME >> WDM-KS
    def host_score(d: dict) -> int:
        h = str(d.get("hostapi_name") or "").upper()
        if "WASAPI" in h:
            return 40
        if "DIRECTSOUND" in h:
            return 20
        if "MME" in h:
            return 10
        if "WDM" in h:
            return 5
        return 0

    def kind_score(d: dict) -> int:
        return {"usb": 3, "builtin": 2, "other": 1, "bluetooth": 0}.get(str(d.get("kind") or ""), 0)

    best: dict[str, dict] = {}
    order: list[str] = []
    for d in devices:
        # Normalize truncated MME names vs full WASAPI names
        key = _base_name(str(d.get("name") or ""))
        key = key.replace("(", " ").replace(")", " ")
        key = " ".join(key.split())[:48]
        direction = "in" if int(d.get("max_input_channels") or 0) > 0 else "out"
        key = f"{key}|{direction}"
        if key not in best:
            best[key] = d
            order.append(key)
            continue
        cur = best[key]
        score_new = host_score(d) * 10 + kind_score(d)
        score_old = host_score(cur) * 10 + kind_score(cur)
        # Prefer longer (less truncated) names on tie
        if score_new > score_old or (score_new == score_old and len(str(d.get("name") or "")) > len(str(cur.get("name") or ""))):
            best[key] = d
    # If any WASAPI devices exist, drop pure MME/DS duplicates that still slipped through
    has_wasapi = any("WASAPI" in str(best[k].get("hostapi_name") or "").upper() for k in order)
    out = []
    for k in order:
        d = best[k]
        h = str(d.get("hostapi_name") or "").upper()
        if has_wasapi and ("MME" in h or "DIRECTSOUND" in h):
            # keep only if no WASAPI sibling — already collapsed by key
            continue
        out.append(d)
    # If filter removed everything, fall back
    return out or [best[k] for k in order]


def _list_loopbacks() -> list[dict]:
    loopbacks: list[dict] = []
    try:
        import pyaudiowpatch as pyaudio  # type: ignore

        p = pyaudio.PyAudio()
        try:
            for i in range(p.get_device_count()):
                try:
                    info = p.get_device_info_by_index(i)
                except Exception:
                    continue
                name = str(info.get("name") or f"loop_{i}")
                is_loop = bool(info.get("isLoopbackDevice")) or ("loopback" in _norm_name(name))
                if not is_loop or is_cable_name(name):
                    continue
                loopbacks.append(
                    {
                        "id": i,
                        "name": name,
                        "label": f"[loopback] {name}",
                        "max_input_channels": int(info.get("maxInputChannels") or 0),
                        "default_samplerate": float(info.get("defaultSampleRate") or 0),
                        "is_loopback": True,
                        "kind": classify_device(name),
                        "backend": "pyaudiowpatch",
                    }
                )
        finally:
            p.terminate()
        return loopbacks
    except Exception:
        return []


def list_devices() -> dict:
    if mock_mode():
        return {
            "ok": True,
            "mock": True,
            "mics": [
                {"id": 0, "name": "MOCK_Laptop_Mic", "label": "[builtin] MOCK_Laptop_Mic", "kind": "builtin", "is_cable": False, "backend": "mock", "max_input_channels": 1},
                {"id": 1, "name": "MOCK_USB_Mic", "label": "[usb] MOCK_USB_Mic", "kind": "usb", "is_cable": False, "backend": "mock", "max_input_channels": 1},
            ],
            "outputs": [
                {"id": 2, "name": "CABLE Input (VB-Audio Virtual Cable)", "label": "[cable] CABLE Input", "kind": "cable", "is_cable": True, "backend": "mock", "max_output_channels": 2},
                {"id": 3, "name": "MOCK_Laptop_Speakers", "label": "[builtin] MOCK_Laptop_Speakers", "kind": "builtin", "is_cable": False, "backend": "mock", "max_output_channels": 2},
                {"id": 4, "name": "MOCK_USB_Headset", "label": "[usb] MOCK_USB_Headset", "kind": "usb", "is_cable": False, "backend": "mock", "max_output_channels": 2},
            ],
            "loopbacks": [
                {"id": 5, "name": "MOCK_Laptop_Speakers (loopback)", "label": "[loopback] MOCK_Laptop_Speakers", "kind": "builtin", "is_loopback": True, "backend": "mock"},
            ],
            "default_input_name": "MOCK_Laptop_Mic",
            "default_output_name": "MOCK_Laptop_Speakers",
            "backend": "mock",
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    sd = _list_sounddevice()
    loopbacks = _list_loopbacks()
    if not loopbacks:
        for o in sd.get("outputs") or []:
            if o.get("is_cable") or o.get("kind") == "cable":
                continue
            loopbacks.append(
                {
                    "id": o.get("id"),
                    "name": f"{o.get('name')} (WASAPI loopback candidate)",
                    "label": f"[loopback] {o.get('name')}",
                    "is_loopback": True,
                    "kind": o.get("kind"),
                    "backend": "candidate",
                    "source_output_id": o.get("id"),
                }
            )
    return {
        "ok": bool(sd.get("ok")),
        "mock": False,
        "mics": sd.get("mics") or [],
        "outputs": sd.get("outputs") or [],
        "loopbacks": loopbacks,
        "default_input_name": sd.get("default_input_name"),
        "default_output_name": sd.get("default_output_name"),
        "backend": sd.get("backend"),
        "error": sd.get("error"),
        "hostapis": sd.get("hostapis"),
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def find_by_name(devices: list[dict], name: str) -> dict | None:
    want = _norm_name(name)
    if not want:
        return None
    for d in devices:
        if _norm_name(str(d.get("name") or "")) == want:
            return d
    for d in devices:
        if want in _norm_name(str(d.get("name") or "")):
            return d
    return None


def find_cable_output(outputs: list[dict]) -> dict | None:
    for d in outputs:
        n = _norm_name(str(d.get("name") or ""))
        if "cable input" in n or (is_cable_name(n) and "input" in n):
            return d
    for d in outputs:
        if d.get("is_cable") or is_cable_name(str(d.get("name") or "")):
            return d
    return None


def pick_best_mic(mics: list[dict], preferred_name: str = "") -> dict | None:
    if preferred_name:
        hit = find_by_name(mics, preferred_name)
        if hit:
            return hit
    # Prefer USB mic > builtin > bluetooth > other; skip cable
    real = [m for m in mics if m.get("kind") != "cable" and not m.get("is_cable")]
    for kind in ("usb", "builtin", "other", "bluetooth"):
        for m in real:
            if m.get("kind") == kind:
                return m
    return real[0] if real else None


def pick_best_speaker(outputs: list[dict], preferred_name: str = "") -> dict | None:
    """Any non-CABLE output: laptop speakers, USB headset, etc."""
    if preferred_name:
        hit = find_by_name(outputs, preferred_name)
        if hit and not (hit.get("is_cable") or hit.get("kind") == "cable"):
            return hit
    real = [o for o in outputs if not (o.get("is_cable") or o.get("kind") == "cable")]
    for kind in ("usb", "builtin", "other", "bluetooth"):
        for o in real:
            if o.get("kind") == kind:
                return o
    return real[0] if real else None


def doctor_audio(cfg: dict | None = None) -> dict:
    cfg = cfg or load_live_config()
    devices = list_devices()
    codes: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}

    outs = devices.get("outputs") or []
    mics = devices.get("mics") or []
    loopbacks = devices.get("loopbacks") or []
    default_out = devices.get("default_output_name") or ""
    output_mode = (cfg.get("output_mode") or "cable").lower()

    cable = find_cable_output(outs)
    checks["cable_present"] = cable is not None or mock_mode()
    if output_mode == "cable" and not checks["cable_present"]:
        codes.append("NO_CABLE")
    elif not checks["cable_present"]:
        warnings.append("NO_CABLE_DIRECT_MODE_OK")

    checks["default_playback_is_cable"] = is_cable_name(default_out) and not mock_mode()
    if checks["default_playback_is_cable"]:
        codes.append("DEFAULT_PLAYBACK_IS_CABLE")

    mic = pick_best_mic(mics, cfg.get("mic_name") or devices.get("default_input_name") or "")
    checks["mic_ok"] = mic is not None or mock_mode()
    if not checks["mic_ok"]:
        codes.append("NO_MIC")

    hp = pick_best_speaker(outs, cfg.get("headphones_name") or devices.get("default_output_name") or "")
    checks["headphones_ok"] = hp is not None or mock_mode()
    if not checks["headphones_ok"]:
        codes.append("NO_SPEAKER")  # laptop OR USB speaker/headphones

    if hp and (hp.get("is_cable") or hp.get("kind") == "cable"):
        codes.append("HEADPHONES_IS_CABLE")
        checks["headphones_ok"] = False

    cable_out_name = cfg.get("cable_out_name") or (cable.get("name") if cable else "")
    hp_name = (hp or {}).get("name") if hp else ""
    if cable_out_name and hp_name and _norm_name(cable_out_name) == _norm_name(str(hp_name)):
        codes.append("LISTEN_DEVICE_IS_CABLE")

    checks["loopback_candidates"] = len(loopbacks)
    if cfg.get("listen_enabled") and not loopbacks and not mock_mode() and output_mode == "cable":
        # Listen needs loopback of speakers — warn soft if missing PyAudioWPatch
        warnings.append("NO_LOOPBACK_LISTEN_LIMITED")

    checks["sounddevice"] = devices.get("ok") or mock_mode()
    if not mock_mode() and not devices.get("ok"):
        codes.append("AUDIO_BACKEND_MISSING")

    checks["output_mode"] = output_mode
    checks["mic_kind"] = (mic or {}).get("kind")
    checks["speaker_kind"] = (hp or {}).get("kind")

    return {
        "ok": len(codes) == 0,
        "codes": codes,
        "warnings": warnings,
        "checks": checks,
        "devices_summary": {
            "mics": len(mics),
            "outputs": len(outs),
            "loopbacks": len(loopbacks),
            "default_output_name": default_out,
            "default_input_name": devices.get("default_input_name"),
            "cable_name": cable.get("name") if cable else None,
            "resolved_mic": (mic or {}).get("name") if mic else None,
            "resolved_mic_kind": (mic or {}).get("kind") if mic else None,
            "resolved_headphones": hp_name or None,
            "resolved_speaker_kind": (hp or {}).get("kind") if hp else None,
            "resolved_cable_out": cable_out_name or None,
            "output_mode": output_mode,
        },
        "mock": mock_mode(),
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def probe_mic(device_name: str | None = None, seconds: float = 0.6) -> dict:
    """Open laptop/USB mic briefly via RawInputStream (no numpy required)."""
    if mock_mode():
        return {"ok": True, "mock": True, "device": device_name or "MOCK_Laptop_Mic", "rms": 100.0, "kind": "builtin"}
    try:
        import audioop
        import sounddevice as sd  # type: ignore

        devices = list_devices()
        mic = pick_best_mic(devices.get("mics") or [], device_name or "")
        if not mic:
            return {"ok": False, "error": "no_mic"}
        rate = 16000
        frames = int(rate * seconds)
        extra = _wasapi_extra() if "WASAPI" in str(mic.get("hostapi_name") or "").upper() else None
        kwargs = dict(samplerate=rate, channels=1, dtype="int16", device=mic["id"], blocksize=0)
        if extra is not None:
            try:
                kwargs["extra_settings"] = extra
            except Exception:
                pass
        chunks: list[bytes] = []
        with sd.RawInputStream(**kwargs) as stream:
            # read in ~100ms blocks
            block = max(1, int(rate * 0.1))
            got = 0
            while got < frames:
                data, overflow = stream.read(min(block, frames - got))
                chunks.append(bytes(data))
                got += block
                if overflow:
                    break
        pcm = b"".join(chunks)
        rms = (audioop.rms(pcm, 2) / 32768.0) if pcm else 0.0
        return {
            "ok": True,
            "device": mic.get("name"),
            "kind": mic.get("kind"),
            "hostapi_name": mic.get("hostapi_name"),
            "rms": round(rms, 6),
            "seconds": seconds,
            "heard_signal": rms > 0.001,
            "bytes": len(pcm),
        }
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "msg": str(exc)[:200]}


def probe_speaker(device_name: str | None = None, seconds: float = 0.35) -> dict:
    """Play short tone via RawOutputStream (no numpy)."""
    if mock_mode():
        sink = RUNTIME / "live_tmp" / "probe_speaker.wav"
        write_wav_pcm16(sink, b"\x00\x00" * 800, 16000)
        return {"ok": True, "mock": True, "device": device_name or "MOCK_Laptop_Speakers", "path": str(sink), "kind": "builtin"}
    try:
        import array
        import sounddevice as sd  # type: ignore

        devices = list_devices()
        spk = pick_best_speaker(devices.get("outputs") or [], device_name or "")
        if not spk:
            return {"ok": False, "error": "no_speaker"}
        if spk.get("is_cable") or spk.get("kind") == "cable":
            return {"ok": False, "error": "refused_cable_for_speaker_probe"}
        rate = 16000
        n = int(rate * seconds)
        samples = array.array("h", (int(0.2 * 32767 * math.sin(2 * math.pi * 880 * (i / rate))) for i in range(n)))
        extra = _wasapi_extra() if "WASAPI" in str(spk.get("hostapi_name") or "").upper() else None
        kwargs = dict(samplerate=rate, channels=1, dtype="int16", device=spk["id"])
        if extra is not None:
            try:
                kwargs["extra_settings"] = extra
            except Exception:
                pass
        with sd.RawOutputStream(**kwargs) as stream:
            stream.write(samples.tobytes())
            # drain
            time.sleep(seconds + 0.05)
        return {
            "ok": True,
            "device": spk.get("name"),
            "kind": spk.get("kind"),
            "hostapi_name": spk.get("hostapi_name"),
            "seconds": seconds,
            "freq_hz": 880,
        }
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "msg": str(exc)[:200]}


def probe_pair(mic_name: str | None = None, speaker_name: str | None = None) -> dict:
    """Full hardware sanity: list + mic open + speaker tone."""
    devices = list_devices()
    mic_r = probe_mic(mic_name)
    spk_r = probe_speaker(speaker_name)
    return {
        "ok": bool(mic_r.get("ok") and spk_r.get("ok")),
        "devices_ok": bool(devices.get("ok")),
        "mic_count": len(devices.get("mics") or []),
        "speaker_count": len([o for o in (devices.get("outputs") or []) if not o.get("is_cable")]),
        "cable_count": len([o for o in (devices.get("outputs") or []) if o.get("is_cable")]),
        "mics": [
            {"name": m.get("name"), "kind": m.get("kind"), "hostapi_name": m.get("hostapi_name")}
            for m in (devices.get("mics") or [])[:12]
        ],
        "speakers": [
            {"name": o.get("name"), "kind": o.get("kind"), "hostapi_name": o.get("hostapi_name")}
            for o in (devices.get("outputs") or [])
            if not o.get("is_cable")
        ][:12],
        "mic_probe": mic_r,
        "speaker_probe": spk_r,
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def write_wav_pcm16(path: Path, pcm: bytes, rate: int = INTERNAL_RATE) -> Path:
    import wave

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return path


def read_wav_pcm16(path: Path) -> tuple[bytes, int]:
    import wave

    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sw != 2 or nch != 1 or rate != INTERNAL_RATE:
        import subprocess
        import tempfile

        tmp = Path(tempfile.mkstemp(suffix=".wav")[1])
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(path), "-ac", "1", "-ar", str(INTERNAL_RATE), "-sample_fmt", "s16", str(tmp)],
            capture_output=True,
            check=False,
        )
        if tmp.is_file():
            with wave.open(str(tmp), "rb") as wf:
                frames = wf.readframes(wf.getnframes())
            tmp.unlink(missing_ok=True)
            return frames, INTERNAL_RATE
    return frames, rate


def play_wav_to_device(path: Path, device_name: str | None, *, pad_ms: float = 100.0) -> dict:
    path = Path(path)
    if not path.is_file():
        return {"ok": False, "error": "missing_wav"}
    pcm, rate = read_wav_pcm16(path)
    pad_bytes = int(rate * (pad_ms / 1000.0)) * 2
    pcm_out = (b"\x00" * pad_bytes) + pcm

    use_mock = mock_mode() or not device_name or str(device_name).startswith("MOCK")
    if use_mock:
        (RUNTIME / "live_tmp").mkdir(parents=True, exist_ok=True)
        name = device_name or "CABLE Input"
        sink = RUNTIME / "live_tmp" / ("cable_sink.wav" if is_cable_name(name) else "headphones_sink.wav")
        write_wav_pcm16(sink, pcm_out, rate)
        return {"ok": True, "mock": True, "path": str(sink), "bytes": len(pcm_out), "rate": rate}

    try:
        import sounddevice as sd  # type: ignore

        devices = list_devices()
        pool = devices.get("outputs") or []
        dev = find_by_name(pool, device_name or "")
        if not dev:
            return {"ok": False, "error": "device_not_found", "device_name": device_name}
        extra = _wasapi_extra() if "WASAPI" in str(dev.get("hostapi_name") or "").upper() else None
        kwargs = dict(samplerate=rate, channels=1, dtype="int16", device=dev["id"])
        if extra is not None:
            try:
                kwargs["extra_settings"] = extra
            except Exception:
                pass
        with sd.RawOutputStream(**kwargs) as stream:
            stream.write(pcm_out)
            time.sleep(max(0.05, len(pcm_out) / (rate * 2) + 0.05))
        return {"ok": True, "device": device_name, "kind": dev.get("kind"), "bytes": len(pcm_out), "rate": rate}
    except Exception as exc:
        sink = RUNTIME / "live_tmp" / "play_fail_sink.wav"
        write_wav_pcm16(sink, pcm_out, rate)
        return {"ok": False, "error": type(exc).__name__, "fallback_sink": str(sink), "msg": str(exc)[:160]}


def play_wav_headphones(path: Path, device_name: str | None) -> dict:
    if device_name and is_cable_name(device_name):
        return {"ok": False, "error": "LISTEN_DEVICE_IS_CABLE"}
    return play_wav_to_device(path, device_name, pad_ms=40.0)
