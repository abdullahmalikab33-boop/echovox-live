#!/bin/bash
pkill -f 'live/power_verify.py' 2>/dev/null || true
sleep 1
cd /opt/echovox-live
rm -f out/logs/power_verify.log
nohup ./run_power_verify.sh > out/logs/nohup_wrapper.log 2>&1 &
echo "STARTED_PID=$!"
sleep 2
pgrep -af power_verify || echo "NOT_RUNNING"
