#!/bin/bash
set -euo pipefail
cd /opt/echovox-live
# strip CRLF from python if uploaded from Windows
sed -i 's/\r$//' live/*.py

# pad enrollment wav to >= 8s
ffmpeg -y -i samples/ref_long.wav -af apad=pad_dur=9 -t 9 samples/ref_enroll_ok.wav
ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 samples/ref_enroll_ok.wav

export ECHOVOX_LIVE_ROOT=/opt/echovox-live
export LD_LIBRARY_PATH=/opt/echovox-live/EchoVox/whisper.cpp/build/bin:${LD_LIBRARY_PATH:-}

echo '=== STT ==='
.venv/bin/python live/run_speed_test.py --stage stt --wav samples/urdu_sample.wav --lang en

echo '=== ENROLL QC short (expect fail) ==='
.venv/bin/python live/run_speed_test.py --stage enroll-qc --ref samples/ref_short.wav || true

echo '=== ENROLL QC long (expect ok) ==='
.venv/bin/python live/run_speed_test.py --stage enroll-qc --ref samples/ref_enroll_ok.wav

echo '=== E2E ==='
.venv/bin/python live/run_speed_test.py --stage e2e --wav samples/urdu_sample.wav --lang en --ref samples/ref_enroll_ok.wav

echo '=== METRICS FILE ==='
cat docs/SPEED_METRICS.md
echo '=== last_run.json metrics ==='
.venv/bin/python -c 'import json; print(json.dumps(json.load(open("out/last_run.json"))["metrics"], indent=2))'
