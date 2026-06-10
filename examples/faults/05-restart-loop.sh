#!/bin/bash
# Fault 5: restart loop - 启动后立即崩, restart 策略 always
# 期望诊断: restart_count >= 3 + restart_loop 类命中
set -e
cleanup() { docker rm -f "$1" 2>/dev/null || true; }
cleanup fault-restart-loop
docker run -d --name fault-restart-loop --restart always alpine:latest \
    sh -c "echo starting up; sleep 2; echo crashing; exit 7"
echo "✅ fault-restart-loop started (等 30s 看 restart_count)"
