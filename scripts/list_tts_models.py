#!/usr/bin/env python3
import json
import os
import urllib.request
from pathlib import Path

for line in Path("/opt/echovox-live/.env").read_text().splitlines():
    if line.startswith("OPENROUTER_API_KEY="):
        os.environ["OPENROUTER_API_KEY"] = line.split("=", 1)[1]

req = urllib.request.Request(
    "https://openrouter.ai/api/v1/models?output_modalities=speech",
    headers={"Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"]},
)
with urllib.request.urlopen(req, timeout=60) as r:
    data = json.loads(r.read().decode())
for m in sorted(data.get("data", []), key=lambda x: x.get("id", "")):
    print(m.get("id"), "| voices:", (m.get("supported_voices") or [])[:5])
