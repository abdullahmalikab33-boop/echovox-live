#!/bin/bash
set -euo pipefail
cd /opt/echovox-live
# GUARD: never leave this directory for destructive ops
test -d /opt/elite

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/python -c 'import wave; print("venv_ok")'

export DEBIAN_FRONTEND=noninteractive
command -v espeak-ng >/dev/null || apt-get install -y -qq espeak-ng

mkdir -p samples out docs
espeak-ng -v en -w /tmp/ev_speech.wav "Hello this is a speed test for EchoVox Live"
ffmpeg -y -i /tmp/ev_speech.wav -ar 16000 -ac 1 samples/urdu_sample.wav

espeak-ng -v en -w /tmp/ev_short.wav "hi"
ffmpeg -y -i /tmp/ev_short.wav -ar 16000 -ac 1 samples/ref_short.wav

espeak-ng -v en -w /tmp/ev_long.wav "This is a longer enrollment sample for voice clone quality control testing one two three four five six seven eight nine ten."
ffmpeg -y -i /tmp/ev_long.wav -ar 16000 -ac 1 samples/ref_long.wav

echo "DUR_SHORT=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 samples/ref_short.wav)"
echo "DUR_LONG=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 samples/ref_long.wav)"
ls -lh samples/

chmod 600 .env 2>/dev/null || true
test -f .env || cp .env.example .env
chmod 600 .env

echo SETUP_OK
