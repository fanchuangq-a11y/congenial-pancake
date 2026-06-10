#!/bin/bash
# Fault 4: unhealthy - 进程在跑, 但 health check 永远 fail
# 期望诊断: health_status=unhealthy 命中
# 关键: docker run 不支持 --health-cmd, 必须 image 自带 HEALTHCHECK
# 用 examples/faults/Dockerfile.unhealthy 预先 build 的 fault-unhealthy-img
set -e
cleanup() { docker rm -f "$1" 2>/dev/null || true; }
cleanup fault-unhealthy

# 先确保 image 在 (没在就 build 一次)
if ! docker image inspect fault-unhealthy-img:latest >/dev/null 2>&1; then
    cd "$(dirname "$0")"
    docker build -t fault-unhealthy-img:latest -f Dockerfile.unhealthy . >/dev/null
    cd - >/dev/null
fi

docker run -d --name fault-unhealthy fault-unhealthy-img:latest
echo "✅ fault-unhealthy started (等 ~6s 后 health check 累积失败, worker 应能检测到 unhealthy)"
echo "   tip: docker inspect fault-unhealthy | grep -A3 Health"
