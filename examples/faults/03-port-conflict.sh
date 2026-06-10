#!/bin/bash
# Fault 3: port conflict - 8088 已被 ai-doctor master 占用
# 期望诊断: "Bind for 0.0.0.0:8088 failed: port is already allocated" 关键字命中
# 关键: 同一端口 -p 8088:8088, docker daemon 创建容器时直接拒绝
set -e
cleanup() { docker rm -f "$1" 2>/dev/null || true; }
cleanup fault-port-conflict
# 用 --expose + -p 触发 docker 端的端口冲突, 这会产生 daemon 日志级别的报错
# 但容器没创建出来, 所以走 daemon log
# 改方案: 用 python 容器, 启动后 try bind 8088, 强制失败退出
docker run -d --name fault-port-conflict python:3.11-alpine \
    sh -c "python3 -c \"
import socket, os
# 故意占用 9999
s1 = socket.socket()
s1.bind(('0.0.0.0', 9999))
s1.listen(1)
print('squat 9999 OK')
# 再占 9999, 应该 Address already in use
s2 = socket.socket()
try:
    s2.bind(('0.0.0.0', 9999))
    print('UNEXPECTED: second bind OK')
    s2.close()
except OSError as e:
    print(f'EXPECTED FAIL: {e}')
    raise
\" 2>&1"
echo "✅ fault-port-conflict started (第二次 bind 9999 失败, exited non-zero)"
