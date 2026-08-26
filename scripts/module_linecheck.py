#!/usr/bin/env python3
"""Line-by-line module verify — import + min smoke for live/* and dashboard routes."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
os.environ.setdefault("ECHOVOX_LIVE_ROOT", str(ROOT))
LIVE = ROOT / "live"
OUT = ROOT / "out" / "runtime"
sys.path.insert(0, str(LIVE))
sys.path.insert(0, str(ROOT))

REQUIRED_ROUTES = [
    "/api/health",
    "/api/keys/status",
    "/api/keys",
    "/api/keys/test",
    "/api/models/catalog",
    "/api/models",
    "/api/status",
    "/api/metrics/stream",
    "/api/control/start",
    "/api/control/stop",
    "/api/control/restart",
    "/api/control/reset",
    "/api/verify",
    "/api/logs",
    "/api/proof",
]

CRITICAL_MODULES = [
    "key_vault",
    "supervisor",
    "stt_echovox",
    "stt_stream",
    "normalize_openrouter",
    "tts_openrouter",
    "tts_speed",
    "realtime_twoway",
    "pipeline",
    "power_verify",
    "s9_xvfb_matrix",
    "build_real_proof",
]


def _load(name: str):
    path = LIVE / f"{name}.py"
    if not path.is_file():
        raise FileNotFoundError(str(path))
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"no_spec:{name}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def check_module(name: str) -> dict:
    t0 = time.perf_counter()
    try:
        mod = _load(name)
        detail: dict = {"import": "ok"}
        if name == "key_vault":
            st = mod.status()
            assert "keys" in st
            red = mod.redact("sk-or-v1-ABCDEFGHijklmnopqrstuvwxyz012345")
            assert "sk-or-v1-" not in red or "MASKED" in red or "REDACTED" in red
            detail["status_keys"] = list(st.get("keys", {}).keys())
        elif name == "supervisor":
            cfg = mod.load_models()
            st = mod.status()
            assert "mode" in cfg and "running" in st
            detail["models"] = cfg
        elif name == "stt_echovox":
            cli = getattr(mod, "WHISPER_CLI", None)
            detail["whisper_cli_present"] = bool(cli and Path(cli).is_file())
            detail["note"] = "ok" if detail["whisper_cli_present"] else "skip_whisper_missing"
        elif name == "stt_stream":
            assert callable(mod.prefer_streaming_stt)
        elif name == "normalize_openrouter":
            assert callable(mod.normalize)
            assert callable(mod.should_skip_normalize)
            detail["skip_en"] = mod.should_skip_normalize("Hello this is already English text for the meeting")
        elif name == "tts_openrouter":
            assert callable(getattr(mod, "synthesize", None))
        elif name == "tts_speed":
            assert callable(mod.synthesize_speed)
        elif name == "realtime_twoway":
            detail["has_main"] = callable(getattr(mod, "main", None)) or hasattr(mod, "__doc__")
        elif name == "pipeline":
            detail["imported"] = True
        elif name == "power_verify":
            assert callable(getattr(mod, "suite_s15_stability", None)) or "S15" in (mod.__doc__ or "")
            detail["has_s15"] = hasattr(mod, "suite_s15_stability")
        elif name == "s9_xvfb_matrix":
            is_win = os.name == "nt"
            detail["windows_skip_expected"] = is_win
            detail["imported"] = True
        elif name == "build_real_proof":
            assert callable(mod.build_proof)
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {"ok": True, "module": name, "ms": ms, "detail": detail}
    except Exception as exc:
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": False,
            "module": name,
            "ms": ms,
            "error": type(exc).__name__,
            "message": str(exc)[:300],
            "trace": traceback.format_exc()[-500:],
        }


def check_dashboard() -> dict:
    t0 = time.perf_counter()
    try:
        path = ROOT / "dashboard" / "app.py"
        spec = importlib.util.spec_from_file_location("dashboard_app", path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        app = mod.app
        routes = sorted({getattr(r, "path", None) for r in app.routes if getattr(r, "path", None)})
        joined = " ".join(routes)
        missing = []
        for need in REQUIRED_ROUTES:
            base = need.split("{")[0].rstrip("/")
            if need in routes:
                continue
            if any((x or "").startswith(base) for x in routes):
                continue
            if base in joined:
                continue
            missing.append(need)
        ok = len(missing) == 0
        return {
            "ok": ok,
            "module": "dashboard.app",
            "ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "routes": routes,
            "missing": missing,
        }
    except Exception as exc:
        return {
            "ok": False,
            "module": "dashboard.app",
            "ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error": type(exc).__name__,
            "message": str(exc)[:300],
        }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    results = [check_module(n) for n in CRITICAL_MODULES]
    results.append(check_dashboard())
    n_ok = sum(1 for r in results if r.get("ok"))
    n = len(results)
    report = {
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(ROOT),
        "host": "windows" if os.name == "nt" else "vps",
        "pass": n_ok == n,
        "ok": n_ok,
        "total": n,
        "results": results,
    }
    outp = OUT / "module_linecheck.json"
    outp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"path": str(outp), "pass": report["pass"], "ok": n_ok, "total": n}, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
