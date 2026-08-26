#!/usr/bin/env python3
"""EchoVox Live localhost dashboard — FastAPI on 127.0.0.1:8787."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
os.environ.setdefault("ECHOVOX_LIVE_ROOT", str(ROOT))
LIVE = ROOT / "live"
sys.path.insert(0, str(LIVE))
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

SAMPLES_REAL = ROOT / "samples" / "real"
UPLOADS_DIR = SAMPLES_REAL / "uploads"
ENROLL_LONG = SAMPLES_REAL / "enroll_long.wav"
CLONE_ACTIVE = ROOT / "out" / "runtime" / "clone_active.json"
PREVIEW_WAV = ROOT / "out" / "clone" / "preview.wav"
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
ALLOWED_EXT = {".wav", ".webm", ".mp3", ".m4a", ".ogg", ".mpeg", ".mpga"}

app = FastAPI(title="EchoVox Live", docs_url=None, redoc_url=None)
STATIC = Path(__file__).resolve().parent / "static"
if STATIC.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

MODEL_CATALOG = {
    "stt": [
        {"id": "echovox-tiny", "label": "EchoVox tiny (quality/offline)"},
        {"id": "openrouter-whisper-turbo", "label": "OpenRouter Whisper large-v3-turbo"},
        {"id": "deepgram-nova-3", "label": "Deepgram Nova-3 (streaming)"},
        {"id": "deepgram-flux", "label": "Deepgram Flux (turn-aware)"},
    ],
    "llm": [
        {"id": "meta-llama/llama-3.1-8b-instruct", "label": "Llama 3.1 8B Instruct"},
        {"id": "openai/gpt-4o-mini", "label": "GPT-4o mini"},
        {"id": "google/gemini-2.0-flash-001", "label": "Gemini 2.0 Flash"},
    ],
    "tts": [
        {"id": "fish-audio/s2.1-pro", "label": "Fish S2.1 Pro (OpenRouter)"},
        {"id": "cartesia-sonic", "label": "Cartesia Sonic (speed)"},
        {"id": "eleven-flash", "label": "ElevenLabs Flash (speed)"},
    ],
    "clone": [
        {"id": "fish-audio/s2.1-pro", "label": "Fish S2.1 Pro clone"},
    ],
    "modes": [
        {"id": "live", "label": "Live (Zoom real call — clone + listen)"},
        {"id": "speed", "label": "Speed (lab dual-latch verify)"},
        {"id": "quality", "label": "Quality (batch pipeline)"},
    ],
    "listen_langs": [
        {"id": "ur", "label": "Urdu"},
        {"id": "en", "label": "English"},
        {"id": "hi", "label": "Hindi"},
        {"id": "ar", "label": "Arabic"},
        {"id": "es", "label": "Spanish"},
        {"id": "fr", "label": "French"},
    ],
}


class KeysBody(BaseModel):
    OPENROUTER_API_KEY: str | None = None
    DEEPGRAM_API_KEY: str | None = None
    CARTESIA_API_KEY: str | None = None
    ELEVENLABS_API_KEY: str | None = None
    FISH_API_KEY: str | None = None


class TestKeyBody(BaseModel):
    name: str


class ModelsBody(BaseModel):
    mode: str | None = None
    stt: str | None = None
    llm: str | None = None
    tts: str | None = None
    clone: str | None = None
    use_clone: bool | None = None


class StartBody(BaseModel):
    mode: str | None = None


class ResetBody(BaseModel):
    include_keys: bool = False


class VerifyBody(BaseModel):
    kind: str = Field(default="retest")


class ClonePreviewBody(BaseModel):
    text: str = Field(default="The quick brown fox jumps over the lazy dog during the interview.")


class LiveConfigBody(BaseModel):
    mic_name: str | None = None
    cable_out_name: str | None = None
    headphones_name: str | None = None
    loopback_name: str | None = None
    listen_lang: str | None = None
    listen_enabled: bool | None = None
    use_clone: bool | None = None
    barge_in: bool | None = None
    output_mode: str | None = None  # cable | direct


class DeviceProbeBody(BaseModel):
    mic_name: str | None = None
    speaker_name: str | None = None


class ChecklistBody(BaseModel):
    steps: dict | None = None
    notes: str | None = None
    signed: bool | None = None


def _read_clone_meta() -> dict:
    if not CLONE_ACTIVE.is_file():
        return {}
    try:
        return json.loads(CLONE_ACTIVE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_clone_meta(data: dict) -> None:
    CLONE_ACTIVE.parent.mkdir(parents=True, exist_ok=True)
    CLONE_ACTIVE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _audio_to_wav(src: Path, dest: Path) -> Path:
    """Convert arbitrary audio to WAV via ffmpeg (thin local helper; not inventing tts API)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    head = src.read_bytes()[:4] if src.is_file() else b""
    if head == b"RIFF":
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        return dest
    cmd = ["ffmpeg", "-y", "-i", str(src), "-ar", "16000", "-ac", "1", str(dest)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not dest.is_file():
        raise HTTPException(
            400,
            detail={"ok": False, "error": "ffmpeg_convert_failed", "stderr": (proc.stderr or "")[-400:]},
        )
    return dest


@app.get("/api/health")
def health():
    offline = (os.environ.get("ECHOVOX_OFFLINE") or "").strip() in ("1", "true", "True", "yes")
    return {
        "ok": True,
        "service": "echovox-live-dashboard",
        "root": str(ROOT),
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "bind": "127.0.0.1",
        "offline": offline,
        "product_claim": "local_windows_no_vps",
    }


@app.get("/api/keys/status")
def keys_status():
    from key_vault import status

    return status()


@app.put("/api/keys")
def keys_put(body: KeysBody):
    from key_vault import save_keys

    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    return save_keys(updates)


@app.post("/api/keys/test")
def keys_test(body: TestKeyBody):
    from key_vault import test_key

    return test_key(body.name)


@app.delete("/api/keys/{name}")
def keys_delete(name: str):
    from key_vault import KEY_NAMES, delete_key

    if name not in KEY_NAMES:
        raise HTTPException(400, "unknown_key")
    return delete_key(name)


@app.get("/api/models/catalog")
def models_catalog():
    cat = dict(MODEL_CATALOG)
    # Enrich LLM list from OpenRouter when key present (best-effort).
    try:
        from key_vault import load_keys

        keys = load_keys()
        or_key = (keys.get("OPENROUTER_API_KEY") or "").strip()
        if or_key:
            import json
            import urllib.request

            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {or_key}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            extra = []
            for m in (data.get("data") or [])[:40]:
                mid = m.get("id") or ""
                if "instruct" in mid or "flash" in mid or "mini" in mid:
                    extra.append({"id": mid, "label": mid})
            if extra:
                seen = {x["id"] for x in cat["llm"]}
                for e in extra:
                    if e["id"] not in seen:
                        cat["llm"].append(e)
                        seen.add(e["id"])
    except Exception:
        pass
    return cat


@app.get("/api/models")
def models_get():
    from supervisor import load_models

    return load_models()


@app.put("/api/models")
def models_put(body: ModelsBody):
    from supervisor import save_models

    return save_models(body.model_dump(exclude_none=True))


@app.get("/api/status")
def pipeline_status():
    from supervisor import status

    return status()


@app.get("/api/metrics/stream")
def metrics_stream():
    """SSE live HUD — status + ttfa without polling spam."""
    import json
    from supervisor import status

    def gen():
        while True:
            payload = json.dumps(status())
            yield f"data: {payload}\n\n"
            time.sleep(2.0)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/control/start")
def control_start(body: StartBody = StartBody()):
    from supervisor import start

    return start(body.mode)


@app.post("/api/control/stop")
def control_stop():
    from supervisor import stop

    return stop()


@app.post("/api/control/restart")
def control_restart():
    from supervisor import restart

    return restart()


@app.post("/api/control/reset")
def control_reset(body: ResetBody = ResetBody()):
    from supervisor import reset

    return reset(include_keys=body.include_keys)


@app.post("/api/verify")
def verify_run(body: VerifyBody = VerifyBody()):
    from supervisor import run_verify

    return run_verify(body.kind)


@app.get("/api/logs")
def logs(n: int = 100):
    from supervisor import tail_log

    return PlainTextResponse(tail_log(n))


@app.get("/api/proof")
def proof():
    path = ROOT / "docs" / "PROOF_PRO.md"
    if not path.is_file():
        return {"ok": False, "error": "missing_PROOF_PRO", "body": ""}
    return {"ok": True, "path": str(path), "body": path.read_text(encoding="utf-8", errors="replace")}


@app.get("/api/devices")
def api_devices():
    from audio_devices import list_devices

    return list_devices()


@app.get("/api/live/browser_preflight")
def api_browser_preflight():
    from browser_bridge import preflight_browser

    return preflight_browser()


@app.websocket("/api/live/browser_bridge")
async def ws_browser_bridge(websocket: WebSocket):
    from browser_bridge import handle_browser_ws

    await handle_browser_ws(websocket)


@app.post("/api/devices/probe")
def api_devices_probe(body: DeviceProbeBody = DeviceProbeBody()):
    """Open laptop/USB mic + play tone on laptop/USB speakers."""
    from audio_devices import probe_pair

    return probe_pair(body.mic_name, body.speaker_name)


@app.get("/api/live/preflight")
def api_live_preflight():
    from preflight import run_preflight
    from supervisor import load_models

    return run_preflight(load_models())


@app.get("/api/live/config")
def api_live_config_get():
    from audio_devices import load_live_config

    return load_live_config()


@app.put("/api/live/config")
def api_live_config_put(body: LiveConfigBody):
    from audio_devices import save_live_config
    from supervisor import save_models

    cfg = save_live_config(body.model_dump(exclude_none=True))
    if body.use_clone is not None:
        save_models({"use_clone": body.use_clone})
    return cfg


@app.get("/api/live/status")
def api_live_status():
    from supervisor import status

    st = status()
    return {
        "ok": True,
        "running": st.get("running"),
        "pid": st.get("pid"),
        "job_kind": st.get("job_kind"),
        "models": st.get("models"),
        "live": st.get("live") or {},
        "heartbeat": st.get("heartbeat"),
        "metrics": st.get("metrics"),
    }


@app.get("/api/live/checklist")
def api_checklist_get():
    path = ROOT / "out" / "runtime" / "live_call_checklist.json"
    if not path.is_file():
        return {
            "ok": True,
            "steps": {
                "preflight_green": None,
                "zoom_mic_cable": None,
                "ten_phrases_clone": None,
                "listen_translate": None,
                "cloud_down_recover": None,
                "stop_silence": None,
                "verify_latch_ok": None,
            },
            "signed": False,
            "notes": "",
        }
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "checklist_read_fail"}


@app.put("/api/live/checklist")
def api_checklist_put(body: ChecklistBody):
    path = ROOT / "out" / "runtime" / "live_call_checklist.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    cur = {}
    if path.is_file():
        try:
            cur = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            cur = {}
    if body.steps is not None:
        cur["steps"] = body.steps
    if body.notes is not None:
        cur["notes"] = body.notes
    if body.signed is not None:
        cur["signed"] = body.signed
    cur["ok"] = True
    cur["utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    path.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    return cur


@app.get("/api/clone/status")
def clone_status():
    from supervisor import load_models
    from tts_openrouter import enroll_qc

    cfg = load_models()
    meta = _read_clone_meta()
    qc = None
    if ENROLL_LONG.is_file():
        qc = enroll_qc(ENROLL_LONG)
    return {
        "ok": True,
        "use_clone": bool(cfg.get("use_clone")),
        "enroll_path": str(ENROLL_LONG) if ENROLL_LONG.is_file() else None,
        "enroll_exists": ENROLL_LONG.is_file(),
        "enroll_qc": qc,
        "active_meta": meta,
        "preview_exists": PREVIEW_WAV.is_file(),
        "preview_url": "/api/clone/preview.wav" if PREVIEW_WAV.is_file() else None,
        "realtime_use_clone_env": os.environ.get("REALTIME_USE_CLONE", "0"),
    }


@app.post("/api/clone/enroll")
async def clone_enroll(
    file: UploadFile = File(...),
    transcript: str | None = Form(default=None),
):
    from supervisor import save_models
    from tts_openrouter import enroll_qc

    name = Path(file.filename or "upload.bin").name
    ext = Path(name).suffix.lower() or ".bin"
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, detail={"ok": False, "error": "unsupported_type", "ext": ext})

    raw = await file.read()
    if not raw:
        raise HTTPException(400, detail={"ok": False, "error": "empty_upload"})
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, detail={"ok": False, "error": "reference_too_large", "bytes": len(raw)})

    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    raw_path = UPLOADS_DIR / f"{ts}{ext}"
    raw_path.write_bytes(raw)

    wav_path = UPLOADS_DIR / f"{ts}.wav"
    try:
        if ext == ".wav" and raw[:4] == b"RIFF":
            wav_path.write_bytes(raw)
        else:
            _audio_to_wav(raw_path, wav_path)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, detail={"ok": False, "error": f"convert_error:{type(exc).__name__}"}) from exc

    qc = enroll_qc(wav_path)
    if not qc.get("ok"):
        return {
            "ok": False,
            "error": f"enroll_qc:{qc.get('error')}",
            "enroll_qc": qc,
            "upload_path": str(raw_path),
        }

    SAMPLES_REAL.mkdir(parents=True, exist_ok=True)
    shutil.copy2(wav_path, ENROLL_LONG)
    transcript_clean = (transcript or "").strip() or None
    meta = {
        "ok": True,
        "activated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_upload": str(raw_path),
        "enroll_path": str(ENROLL_LONG),
        "duration_s": qc.get("duration_s"),
        "transcript": transcript_clean,
    }
    _write_clone_meta(meta)
    cfg = save_models({"use_clone": True})
    return {
        "ok": True,
        "enroll_qc": qc,
        "enroll_path": str(ENROLL_LONG),
        "use_clone": bool(cfg.get("use_clone")),
        "active_meta": meta,
        "realtime_use_clone_env": os.environ.get("REALTIME_USE_CLONE", "0"),
    }


@app.post("/api/clone/preview")
def clone_preview(body: ClonePreviewBody):
    from tts_openrouter import enroll_qc, synthesize

    if not ENROLL_LONG.is_file():
        raise HTTPException(400, detail={"ok": False, "error": "no_active_enroll"})
    qc = enroll_qc(ENROLL_LONG)
    if not qc.get("ok"):
        raise HTTPException(400, detail={"ok": False, "error": f"enroll_qc:{qc.get('error')}", "enroll_qc": qc})

    meta = _read_clone_meta()
    transcript = meta.get("transcript")
    PREVIEW_WAV.parent.mkdir(parents=True, exist_ok=True)
    result = synthesize(
        body.text,
        PREVIEW_WAV,
        reference_wav=ENROLL_LONG,
        reference_transcript=transcript,
    )
    return {
        "ok": bool(result.get("ok")),
        "tts_ttfa_ms": result.get("tts_ttfa_ms"),
        "tts_total_ms": result.get("tts_total_ms"),
        "http_status": result.get("http_status"),
        "error": result.get("error"),
        "bytes": result.get("bytes"),
        "enroll_qc": result.get("enroll_qc") or qc,
        "preview_url": "/api/clone/preview.wav" if PREVIEW_WAV.is_file() else None,
        "preview_exists": PREVIEW_WAV.is_file(),
    }


@app.get("/api/clone/preview.wav")
def clone_preview_wav():
    if not PREVIEW_WAV.is_file():
        raise HTTPException(404, detail={"ok": False, "error": "preview_missing"})
    return FileResponse(PREVIEW_WAV, media_type="audio/wav", filename="preview.wav")


@app.delete("/api/clone/active")
def clone_deactivate():
    from supervisor import save_models

    aside = None
    if ENROLL_LONG.is_file():
        aside = SAMPLES_REAL / f"enroll_long_aside_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.wav"
        SAMPLES_REAL.mkdir(parents=True, exist_ok=True)
        ENROLL_LONG.replace(aside)
    if PREVIEW_WAV.is_file():
        PREVIEW_WAV.unlink(missing_ok=True)
    cfg = save_models({"use_clone": False})
    meta = _read_clone_meta()
    meta.update(
        {
            "ok": False,
            "deactivated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "aside_path": str(aside) if aside else None,
            "preview_cleared": True,
        }
    )
    _write_clone_meta(meta)
    return {
        "ok": True,
        "use_clone": bool(cfg.get("use_clone")),
        "aside_path": str(aside) if aside else None,
        "preview_exists": PREVIEW_WAV.is_file(),
        "realtime_use_clone_env": os.environ.get("REALTIME_USE_CLONE", "0"),
    }


@app.get("/")
def index():
    index_path = STATIC / "index.html"
    if index_path.is_file():
        return FileResponse(index_path)
    return HTMLResponse("<h1>EchoVox Live</h1><p>static/index.html missing</p>")


def doctor() -> int:
    print("ECHOVOX_DOCTOR")
    print(f"ROOT={ROOT}")
    ok = True
    for label, path in (
        ("ffmpeg", shutil.which("ffmpeg")),
        ("python", sys.executable),
    ):
        print(f"  {label}: {path or 'MISSING'}")
        if not path:
            ok = False
    venv = ROOT / ".venv"
    print(f"  venv: {venv.is_dir()}")
    secrets = ROOT / ".secrets"
    print(f"  secrets_dir: {secrets.is_dir()}")
    print(f"  live: {(ROOT / 'live').is_dir()}")
    print(f"  dashboard_static: {STATIC.is_dir()}")
    print(f"  enroll_long: {ENROLL_LONG.is_file()}")
    try:
        from audio_devices import doctor_audio, list_devices

        devs = list_devices()
        print(f"  audio_backend: {devs.get('backend')} ok={devs.get('ok')} mock={devs.get('mock')}")
        print(f"  mics={len(devs.get('mics') or [])} outs={len(devs.get('outputs') or [])} loops={len(devs.get('loopbacks') or [])}")
        ad = doctor_audio()
        print(f"  audio_doctor_ok: {ad.get('ok')} codes={ad.get('codes')}")
        if not ad.get("ok") and not ad.get("mock"):
            ok = False
    except Exception as exc:
        print(f"  audio_doctor_error: {type(exc).__name__}")
    try:
        from preflight import run_preflight

        pf = run_preflight()
        print(f"  live_preflight_ok: {pf.get('ok')} codes={pf.get('codes')}")
    except Exception as exc:
        print(f"  live_preflight_error: {type(exc).__name__}")
    print("  port: 8787 (bind 127.0.0.1)")
    print("  zoom_hint: set Zoom Mic = CABLE Output")
    print("DOCTOR_" + ("OK" if ok else "ISSUES"))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="?", default="serve", choices=["serve", "doctor"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    args = ap.parse_args()
    if args.command == "doctor":
        return doctor()
    if args.host not in ("127.0.0.1", "localhost") and args.host != "::1":
        print("WARNING: binding non-localhost exposes the key vault. Prefer 127.0.0.1", file=sys.stderr)
    import uvicorn

    # Ensure vault can load existing .env
    try:
        from key_vault import load_keys

        load_keys()
    except Exception:
        pass
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
