#!/bin/bash
cd "$(dirname "$0")"
nohup python3 main.py > /tmp/backend.log 2>&1 &
echo "Backend PID: $!"
sleep 2
cat /tmp/backend.log
