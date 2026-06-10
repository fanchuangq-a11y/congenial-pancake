#!/bin/bash
# Fault 2: missing config - 启动时尝试读不存在的文件
# 期望诊断: "no such file" 关键字命中, 提到具体文件名
set -e
cleanup() { docker rm -f "$1" 2>/dev/null || true; }
cleanup fault-missing-config
docker run -d --name fault-missing-config alpine:latest \
    sh -c "echo trying to read config; cat /etc/myapp/config.yaml; echo done"
echo "✅ fault-missing-config started"
