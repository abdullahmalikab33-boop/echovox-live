#!/usr/bin/env python3
import json
from pathlib import Path

s = json.loads(Path("/opt/echovox-live/out/power_suite.json").read_text())
s1 = s["suites"]["S1"]["cases"][0]
s13 = s["suites"]["S13"]
s3 = s["suites"]["S3"]
s4 = s["suites"]["S4"]["metrics"]
s8 = s["suites"]["S8"]["S8c"]
print("stt_ms", s1.get("stt_ms"))
print("clone_tts_ttfa_ms", s13["timings"].get("clone_tts_ttfa_ms"))
print("clone_tts_total_ms", s13["timings"].get("clone_tts_total_ms"))
print("clone_roundtrip_stt_ms", s13["timings"].get("clone_roundtrip_stt_ms"))
print("clone_roundtrip_wer", s13["timings"].get("clone_roundtrip_wer"))
print("tts_ttfa_ms_s3", s3.get("tts_ttfa_ms"))
print("e2e_ms_s4", s4.get("e2e_ms"))
print("norm_ms_s4", s4.get("norm_ms"))
print("p50_e2e", s8.get("p50_e2e_ms"), "p95_e2e", s8.get("p95_e2e_ms"))
print("S13_pass", s13.get("pass"))
print("wav_sha", s13.get("wav_sha256"))
print("cloned_sha", s13.get("cloned_sha256"))
for k, v in s["suites"].items():
    print(k, "pass=", v.get("pass"), "status=", v.get("status"))
print("green_file", Path("/opt/echovox-live/out/green_verdict.json").read_text())
