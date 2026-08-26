#!/usr/bin/env python3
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

from tts_openrouter import synthesize

ref = ROOT / "samples/real/internet_human_ref.wav"
meta = json_load = __import__("json").loads((ROOT / "samples/real/internet_human_ref.meta.json").read_text())
out = ROOT / "out/clone/smoke_clone.wav"
t = synthesize(
    "The quick brown fox jumps over the lazy dog during the interview.",
    out,
    reference_wav=ref,
    reference_transcript=meta.get("transcript"),
    model="fish-audio/s2.1-pro",
    voice="",
)
print({k: t.get(k) for k in ("ok", "http_status", "tts_ttfa_ms", "tts_total_ms", "bytes", "error", "clone", "model")})
print("size", out.stat().st_size if out.exists() else 0)
