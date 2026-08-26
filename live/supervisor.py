#!/usr/bin/env python3
"""Pipeline supervisor — start/stop/restart/reset child jobs; keys untouched on reset."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
LIVE = ROOT / "live"
OUT = ROOT / "out"
RUNTIME = OUT / "runtime"
LOG = RUNTIME / "supervisor.log"
STATE = RUNTIME / "state.json"
CFG = RUNTIME / "models.json"
PID_FILE = RUNTIME / "pipeline.pid"
HEARTBEAT = RUNTIME / "live_heartbeat.json"
LIVE_STATUS = RUNTIME / "live_status.json"
JOB_KIND = RUNTIME / "job_kind.txt"

sys.path.insert(0, str(LIVE))

# Live auto-restart: ≤3 within 60s
_live_restarts: list[float] = []
_watchdog_thread: threading.Thread | None = None
_watchdog_stop = threading.Event()


def _py() -> str:
    venv = ROOT / ".venv" / "bin" / "python"
    if venv.is_file():
        return str(venv)
    venv_w = ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_w.is_file():
        return str(venv_w)
    return sys.executable


def _redact(s: str) -> str:
    try:
        from key_vault import redact

        return redact(s)
    except Exception:
        return s or ""


def _log(msg: str) -> None:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {_redact(msg)}\n"
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line)


def _write_state(data: dict) -> None:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def load_models() -> dict:
    defaults = {
        "mode": "speed",
        "stt": "openrouter-whisper-turbo",
        "llm": "meta-llama/llama-3.1-8b-instruct",
        "tts": "fish-audio/s2.1-pro",
        "clone": "fish-audio/s2.1-pro",
        "use_clone": False,
    }
    if CFG.is_file():
        try:
            data = json.loads(CFG.read_text(encoding="utf-8"))
            defaults.update({k: v for k, v in data.items() if v is not None})
        except Exception:
            pass
    return defaults


def save_models(updates: dict) -> dict:
    cfg = load_models()
    cfg.update({k: v for k, v in updates.items() if v is not None})
    RUNTIME.mkdir(parents=True, exist_ok=True)
    CFG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    # Mirror into env for engines
    if cfg.get("llm"):
        os.environ["OPENROUTER_CHAT_MODEL"] = str(cfg["llm"])
    if cfg.get("tts"):
        os.environ["OPENROUTER_TTS_MODEL"] = str(cfg["tts"])
        if str(cfg["tts"]) in ("cartesia-sonic", "eleven-flash"):
            os.environ["ECHOVOX_TTS_SPEED"] = str(cfg["tts"])
        else:
            os.environ.pop("ECHOVOX_TTS_SPEED", None)
    if cfg.get("clone"):
        os.environ["OPENROUTER_CLONE_MODEL"] = str(cfg["clone"])
    # Dual-latch / realtime reads REALTIME_USE_CLONE (realtime_twoway.py)
    if cfg.get("use_clone"):
        os.environ["REALTIME_USE_CLONE"] = "1"
    else:
        os.environ["REALTIME_USE_CLONE"] = "0"
    stt = cfg.get("stt") or ""
    if stt == "openrouter-whisper-turbo":
        os.environ["OPENROUTER_STT_MODEL"] = "openai/whisper-large-v3-turbo"
    elif stt == "deepgram-nova-3":
        os.environ["DEEPGRAM_MODEL"] = "nova-3"
    elif stt == "deepgram-flux":
        os.environ["DEEPGRAM_MODEL"] = "flux-general-en"
    return cfg


def _job_kind() -> str | None:
    if JOB_KIND.is_file():
        try:
            return JOB_KIND.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return None


def _set_job_kind(kind: str | None) -> None:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if not kind:
        JOB_KIND.unlink(missing_ok=True)
        return
    JOB_KIND.write_text(kind, encoding="utf-8")


def status() -> dict:
    running = False
    pid = None
    if PID_FILE.is_file():
        try:
            pid = int(PID_FILE.read_text(encoding="utf-8").strip())
            os.kill(pid, 0)
            running = True
        except (ValueError, OSError, ProcessLookupError):
            running = False
            pid = None
            PID_FILE.unlink(missing_ok=True)
    st = {}
    if STATE.is_file():
        try:
            st = json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            st = {}
    metrics = {}
    latch = OUT / "dual_latch.json"
    if latch.is_file():
        try:
            metrics["dual_latch"] = json.loads(latch.read_text(encoding="utf-8")).get("ttfa")
        except Exception:
            pass
    stress = OUT / "realtime_stress.json"
    if stress.is_file():
        try:
            s = json.loads(stress.read_text(encoding="utf-8"))
            metrics["stress"] = {"p50_ttfa_ms": s.get("p50_ttfa_ms"), "p95_ttfa_ms": s.get("p95_ttfa_ms")}
        except Exception:
            pass
    live = {}
    if LIVE_STATUS.is_file():
        for _ in range(3):
            try:
                live = json.loads(LIVE_STATUS.read_text(encoding="utf-8"))
                metrics["live"] = {
                    "ttfa_ms": live.get("ttfa_ms"),
                    "ttfa_p50_ms": live.get("ttfa_p50_ms"),
                    "queue_out": live.get("queue_out"),
                    "queue_in": live.get("queue_in"),
                    "dropped_utterances": live.get("dropped_utterances"),
                    "reconnects": live.get("reconnects"),
                    "session": live.get("session"),
                    "latency_degraded": live.get("latency_degraded"),
                    "cloud_down": live.get("cloud_down"),
                    "last_outbound_text": live.get("last_outbound_text"),
                    "last_inbound_text": live.get("last_inbound_text"),
                    "last_listen_text": live.get("last_listen_text"),
                    "last_error": live.get("last_error"),
                    "underruns": live.get("underruns"),
                }
                break
            except Exception:
                time.sleep(0.05)
                live = {}
    hb = {}
    if HEARTBEAT.is_file():
        try:
            hb = json.loads(HEARTBEAT.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "running": running,
        "pid": pid,
        "job_kind": _job_kind(),
        "models": load_models(),
        "state": st,
        "metrics": metrics,
        "live": live,
        "heartbeat": hb,
        "log_path": str(LOG),
    }


def _apply_env_from_vault() -> None:
    try:
        from key_vault import load_keys

        load_keys()
    except Exception as exc:
        _log(f"vault_load_error:{type(exc).__name__}")


def _warm_providers() -> None:
    """Cheap TLS/HTTP keep-alive warm before first utterance path."""
    if (os.environ.get("ECHOVOX_OFFLINE") or "").strip() in ("1", "true", "True", "yes"):
        _log("warm_skip:ECHOVOX_OFFLINE")
        return
    import urllib.request

    targets = [
        "https://openrouter.ai/api/v1/models",
        "https://api.deepgram.com",
    ]
    headers = {}
    or_key = os.environ.get("OPENROUTER_API_KEY", "")
    if or_key:
        headers["Authorization"] = f"Bearer {or_key}"
    for url in targets:
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=8) as resp:
                _ = resp.read(64)
            _log(f"warm_ok:{url}")
        except Exception as exc:
            _log(f"warm_skip:{url}:{type(exc).__name__}")


def _stop_watchdog() -> None:
    global _watchdog_thread
    _watchdog_stop.set()
    _watchdog_thread = None


def _start_live_watchdog() -> None:
    """Poll live heartbeat; auto-restart ≤3 / 60s on silent death."""
    global _watchdog_thread
    _stop_watchdog()
    _watchdog_stop.clear()

    def _loop():
        # Allow child to boot before first death check
        time.sleep(2.0)
        while not _watchdog_stop.is_set():
            time.sleep(1.0)
            if _watchdog_stop.is_set():
                break
            kind = _job_kind()
            if kind != "live":
                continue
            st = status()
            if st.get("running"):
                continue
            # process died while still marked live
            now = time.time()
            while _live_restarts and now - _live_restarts[0] > 60.0:
                _live_restarts.pop(0)
            if len(_live_restarts) >= 3:
                _log("watchdog:restart_budget_exhausted")
                _write_state(
                    {
                        "label": "live_call",
                        "pid": None,
                        "session": "RECOVERING_FAILED",
                        "ended_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    }
                )
                _set_job_kind(None)
                break
            _live_restarts.append(now)
            _log(f"watchdog:auto_restart n={len(_live_restarts)}")
            _write_state(
                {
                    "label": "live_call",
                    "session": "RECOVERING",
                    "restart_n": len(_live_restarts),
                    "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            )
            _set_job_kind(None)
            py = _py()
            cmd = [py, str(LIVE / "live_call.py")]
            _run_job(cmd, "live_call", kind="live", warm=True, start_watchdog=False)
        _log("watchdog:exit")

    _watchdog_thread = threading.Thread(target=_loop, name="live_watchdog", daemon=True)
    _watchdog_thread.start()


def _run_job(
    cmd: list[str],
    label: str,
    *,
    kind: str = "latch",
    warm: bool = True,
    start_watchdog: bool = False,
) -> dict:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    _apply_env_from_vault()
    save_models({})  # refresh env mirrors
    if warm:
        try:
            _warm_providers()
        except Exception as exc:
            _log(f"warm_error:{type(exc).__name__}")
    # Force live session root + mock flags after vault (vault/.env must not win)
    env = os.environ.copy()
    env["ECHOVOX_LIVE_ROOT"] = str(ROOT)
    if os.environ.get("ECHOVOX_LIVE_MOCK"):
        env["ECHOVOX_LIVE_MOCK"] = os.environ["ECHOVOX_LIVE_MOCK"]
    # Live always forces clone env when models say so
    cfg = load_models()
    if kind == "live" and cfg.get("use_clone"):
        env["REALTIME_USE_CLONE"] = "1"
    _log(f"start_job:{label} kind={kind} cmd={' '.join(cmd)}")
    # Live sessions can run for hours — log file avoids PIPE deadlock; latch keeps PIPE for pump
    popen_kwargs: dict = {
        "cwd": str(ROOT),
        "env": env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
    }
    if kind == "live":
        live_log = RUNTIME / "live_call.out.log"
        log_fh = open(live_log, "a", encoding="utf-8")
        popen_kwargs["stdout"] = log_fh
        popen_kwargs["stderr"] = log_fh
        popen_kwargs.pop("text", None)
    proc = subprocess.Popen(cmd, **popen_kwargs)
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    _set_job_kind(kind)
    _write_state(
        {
            "label": label,
            "kind": kind,
            "pid": proc.pid,
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )

    def _pump():
        if kind == "live":
            code = proc.wait()
            _log(f"exit_job:{label} code={code}")
            try:
                if proc.stdout and hasattr(proc.stdout, "close"):
                    proc.stdout.close()
            except Exception:
                pass
            PID_FILE.unlink(missing_ok=True)
            ended = {
                "label": label,
                "kind": kind,
                "pid": None,
                "exit_code": code,
                "ended_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            _write_state(ended)
            return
        assert proc.stdout is not None
        for line in proc.stdout:
            _log(f"[{label}] {line.rstrip()}")
        code = proc.wait()
        _log(f"exit_job:{label} code={code}")
        PID_FILE.unlink(missing_ok=True)
        # Keep kind briefly so watchdog can see death for live
        ended = {
            "label": label,
            "kind": kind,
            "pid": None,
            "exit_code": code,
            "ended_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _write_state(ended)
        if kind != "live":
            _set_job_kind(None)

    threading.Thread(target=_pump, daemon=True).start()
    if start_watchdog and kind == "live":
        _start_live_watchdog()
    return {"ok": True, "pid": proc.pid, "label": label, "kind": kind}


def start(mode: str | None = None) -> dict:
    if status()["running"]:
        return {"ok": False, "error": "already_running", **status()}
    cfg = load_models()
    m = (mode or cfg.get("mode") or "speed").lower()
    save_models({"mode": m})
    py = _py()

    if m == "live":
        # Hard preflight gate
        try:
            from preflight import run_preflight

            pf = run_preflight(load_models())
        except Exception as exc:
            pf = {"ok": False, "codes": [f"preflight_exc:{type(exc).__name__}"]}
        if not pf.get("ok"):
            _log(f"live_preflight_fail:{pf.get('codes')}")
            return {"ok": False, "error": "preflight_fail", "preflight": pf, **status()}
        # Force use_clone for live
        save_models({"use_clone": True, "mode": "live"})
        cmd = [py, str(LIVE / "live_call.py")]
        return _run_job(cmd, "live_call", kind="live", warm=True, start_watchdog=True)

    if m == "quality":
        wav = ROOT / "samples" / "real" / "en_01.wav"
        if not wav.is_file():
            wav = ROOT / "samples" / "urdu_sample.wav"
        cmd = [py, str(LIVE / "run_speed_test.py"), "--stage", "e2e", "--wav", str(wav), "--lang", "en"]
        return _run_job(cmd, "quality_e2e", kind="quality")

    # speed: dual-latch once as active verify run (measurable) — NOT live call
    cmd = [py, str(LIVE / "realtime_twoway.py"), "--dual-latch", "--budget-ms", "1000"]
    return _run_job(cmd, "speed_dual_latch", kind="latch")


def stop() -> dict:
    _stop_watchdog()
    st = status()
    if not st["running"] or not st["pid"]:
        PID_FILE.unlink(missing_ok=True)
        _set_job_kind(None)
        return {"ok": True, "stopped": False, "note": "not_running"}
    pid = st["pid"]
    try:
        os.kill(pid, signal.SIGTERM)
        time.sleep(0.4)
        try:
            os.kill(pid, 0)
            if hasattr(signal, "SIGKILL"):
                os.kill(pid, signal.SIGKILL)
            else:
                # Windows
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
        except OSError:
            pass
    except OSError as exc:
        _log(f"stop_error:{exc}")
        # Windows fallback
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
        except Exception:
            pass
    PID_FILE.unlink(missing_ok=True)
    _set_job_kind(None)
    HEARTBEAT.unlink(missing_ok=True)
    _write_state(
        {
            "label": st.get("state", {}).get("label"),
            "pid": None,
            "stopped_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )
    _log(f"stopped:{pid}")
    return {"ok": True, "stopped": True, "pid": pid}


def restart() -> dict:
    st = status()
    mode = (st.get("models") or {}).get("mode") or load_models().get("mode")
    stop()
    time.sleep(0.3)
    return start(mode)


def reset(include_keys: bool = False) -> dict:
    stop()
    # clear runtime session artifacts only — keep models + livetest reports
    keep = {
        "models.json",
        "live_config.json",
        "module_linecheck.json",
        "offline_gate.json",
        "livetest_report.json",
        "livetest_user_flow.json",
        "dashboard.pid",
        "dashboard.log",
        "clone_active.json",
        "live_call_checklist.json",
    }
    for p in RUNTIME.glob("*"):
        if p.name in keep:
            continue
        try:
            if p.is_file():
                p.unlink()
        except OSError:
            pass
    if include_keys:
        try:
            from key_vault import wipe_all_keys

            wipe_all_keys()
            _log("keys_wiped")
        except Exception as exc:
            _log(f"keys_wipe_error:{type(exc).__name__}")
    _log(f"reset:include_keys={include_keys}")
    return {"ok": True, "include_keys": include_keys, "models": load_models()}


def run_verify(kind: str = "retest") -> dict:
    st = status()
    if st["running"]:
        # Mutex: refuse verify while live (or any) running
        return {"ok": False, "error": "stop_pipeline_first", "job_kind": st.get("job_kind")}
    if _job_kind() == "live":
        return {"ok": False, "error": "stop_live_first"}
    py = _py()
    if kind == "dual-latch":
        cmd = [py, str(LIVE / "realtime_twoway.py"), "--dual-latch", "--budget-ms", "1000"]
        return _run_job(cmd, "verify_dual_latch", kind="latch")
    if kind == "stress":
        cmd = [py, str(LIVE / "realtime_twoway.py"), "--stress", "20"]
        return _run_job(cmd, "verify_stress", kind="latch")
    if kind == "proof":
        cmd = [py, str(LIVE / "build_real_proof.py")]
        return _run_job(cmd, "verify_proof", kind="latch")
    if kind == "s9":
        cmd = [py, str(LIVE / "s9_xvfb_matrix.py")]
        return _run_job(cmd, "verify_s9", kind="latch")
    cmd = [py, str(LIVE / "power_verify.py"), "--retest"]
    return _run_job(cmd, "verify_retest", kind="latch")


def tail_log(n: int = 80) -> str:
    if not LOG.is_file():
        return ""
    lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-n:])
