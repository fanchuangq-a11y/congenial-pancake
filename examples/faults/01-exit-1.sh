#!/bin/bash
# Fault 1: exit 1 - 启动命令直接 exit
# 期望诊断: "exit 1 + 日志无关键字" -> 兜底分支 -> 明确说 exit 1
set -e
cleanup() { docker rm -f "$1" 2>/dev/null || true; }
cleanup fault-exit-1
docker run -d --name fault-exit-1 alpine:latest sh -c "echo starting; sleep 1; echo failing now; exit 1"
echo "✅ fault-exit-1 started"
