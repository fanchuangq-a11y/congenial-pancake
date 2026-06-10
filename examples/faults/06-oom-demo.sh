#!/bin/bash
# Fault 6 (可选): OOM - 用 --memory 严格限制, 进程尝试分配超过限制
# 期望诊断: oom_killed=true
set -e
cleanup() { docker rm -f "$1" 2>/dev/null || true; }
cleanup fault-oom
# alpine 跑一个会吃内存的 python 容器, 限制 32MB, 它会 OOM
docker run -d --name fault-oom --memory 32m --memory-swap 32m python:3.11-alpine \
    sh -c "python -c 'a=[]; [a.append(bytearray(1024*1024)) for _ in range(200)]' 2>&1 || true"
echo "✅ fault-oom started (Python 会尝试分配 200MB 内存, 32MB 限制下 OOM)"
echo "   tip: docker inspect fault-oom | grep -E '(OOMKilled|ExitCode|Status)'"
