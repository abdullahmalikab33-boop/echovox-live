#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

ROOT = Path("/opt/echovox-live")
sys.path.insert(0, str(ROOT / "live"))
for line in (ROOT / ".env").read_text().splitlines():
    if not line.strip() or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    os.environ.setdefault(k.strip(), v.strip())

from normalize_openrouter import normalize
from tts_openrouter import synthesize

mix = "Main yesterday meeting mein late ho gaya because traffic bohot zyada thi."
r = normalize(mix)
print("norm_mix", {k: r.get(k) for k in ("ok", "skipped", "http_status", "norm_ms", "error", "openrouter_called")})
print("norm_preview", (r.get("text") or "")[:120])

ur = "میرا نام علی ہے اور میں سافٹ ویئر انجینئر کی نوکری کے لیے آیا ہوں۔"
r2 = normalize(ur)
print("norm_ur", {k: r2.get(k) for k in ("ok", "skipped", "http_status", "norm_ms", "error", "openrouter_called")})
print("norm_ur_preview", (r2.get("text") or "")[:120])

en = "I have five years of experience building scalable systems."
r3 = normalize(en)
print("norm_en_skip", r3.get("skipped"), r3.get("openrouter_called"))

models = [
    "openai/gpt-4o-mini-tts-2025-12-15",
    "fish-audio/s2.1-pro-free:free",
    "fish-audio/s2.1-pro",
    "mistralai/voxtral-mini-tts-2603",
]
for m in models:
    voice = "alloy" if "openai" in m else ("en_paul_neutral" if "voxtral" in m else "")
    out = ROOT / "out" / f"smoke_{m.replace('/', '_').replace(':', '_')}.wav"
    t = synthesize("Hello from smoke test number one.", out, model=m, voice=voice or None)
    print("tts", m, {k: t.get(k) for k in ("ok", "http_status", "tts_ttfa_ms", "bytes", "error")})
