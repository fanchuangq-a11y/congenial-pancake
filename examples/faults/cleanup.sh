#!/bin/bash
# 一键清理 examples/faults/ 创建的所有故障容器
for n in fault-exit-1 fault-missing-config fault-port-conflict fault-unhealthy fault-restart-loop fault-oom; do
    docker rm -f "$n" 2>/dev/null && echo "removed $n" || true
done
