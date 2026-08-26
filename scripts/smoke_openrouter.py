#!/usr/bin/env python3
"""Smoke-test OpenRouter without printing secrets."""
import json
import os
import sys
from pathlib import Path

ROOT = Path("/opt/echovox-live")
sys.path.insert(0, str(ROOT / "live"))
os.environ.setdefault("ECHOVOX_LIVE_ROOT", str(ROOT))

# load dotenv
for line in (ROOT / ".env").read_text().splitlines():
    if not line.strip() or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    os.environ.setdefault(k.strip(), v.strip())

key = os.environ.get("OPENROUTER_API_KEY", "")
print("key_present", bool(key), "key_len", len(key))
print("base", os.environ.get("OPENROUTER_BASE"))
print("chat_model", os.environ.get("OPENROUTER_CHAT_MODEL"))
print("tts_model", os.environ.get("OPENROUTER_TTS_MODEL"))

from normalize_openrouter import normalize
from tts_openrouter import synthesize

r = normalize("Main yesterday meeting mein late ho gaya.")
print("norm", {k: r.get(k) for k in ("ok", "skipped", "http_status", "norm_ms", "error", "openrouter_called", "pass_through")})
print("norm_text_len", len(r.get("text") or ""))

out = ROOT / "out" / "smoke_tts.wav"
t = synthesize("Hello from smoke test.", out)
print("tts", {k: t.get(k) for k in ("ok", "http_status", "tts_ttfa_ms", "tts_total_ms", "bytes", "error", "pass_through", "model")})
print("tts_path_exists", out.exists(), "size", out.stat().st_size if out.exists() else 0)
