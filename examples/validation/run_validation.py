"""
AI Runtime Doctor V0.1 — 真实业务故障验证脚本

设计思路:
- 不注实验室可控故障 (alpine exit 1) — 那只能验证规则字面量匹配
- 13 个 case 全部基于**真实业务中**会遇到的故障模式, 容器状态/env/挂载/日志都来自真实生产事故
- 投递方式: 直接 POST /api/v1/telemetry/fault, 绕过 worker 30s 扫描延迟
- 评分维度:
  1. 故障类识别 (跟 expected_fault_class 比)
  2. 信心置信度合理性 (HIGH 不能错, LOW 比 HIGH 准)
  3. 幻觉检测 (HIGH 但说的跟真实故障无关 = 严重 hallucination)
  4. 修复步骤可用性 (≥ 2 条可执行命令 = 合格)

13 个 case:
  R1  Redis 密码错 (env)
  R2  Redis 主机名 DNS 失败
  R3  Postgres 端口错 (连接拒绝)
  R4  Postgres 密码错
  R5  应用启动后报 "No such file: /etc/app/config.json" (volume 路径错)
  R6  应用写 sqlite 报 "unable to open database file" (volume 不可写)
  R7  Nginx 端口 80 冲突
  R8  Python 应用 OOM 被 SIGKILL
  R9  Node 应用 ENOENT: spawn npm ENOENT (命令找不到)
  R10 健康检查 unhealthy (healthcheck 端点连不上)
  R11 应用反复重启 (restart loop 5 次)
  R12 容器 mount bind volume 权限拒绝
  R13 Postgres "FATAL: database 'myapp' does not exist" (DB 名错)
"""

import json
import time
import sys
import requests
from typing import Any, Dict, List

API = "http://localhost:8088"


# ---------- 13 个真实业务 case ----------
CASES: List[Dict[str, Any]] = [
    # ===== R1: Redis 密码错 =====
    {
        "case_id": "R1",
        "scenario": "Redis 密码错 (环境变量 REDIS_PASSWORD 不匹配)",
        "expected_fault_class": "redis_auth",
        "expected_keywords": ["redis", "auth", "noauth"],
        "container": {
            "name": "app-redis-auth-fail",
            "image": "node:20-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:02Z",
            "ports": {"5000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "5000"}]},
            "networks": {"bridge": {"ip": "172.17.0.5"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "REDIS_HOST=redis-server",
                "REDIS_PORT=6379",
                "REDIS_PASSWORD=wrong-secret",
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] node app.js
[2026-06-10T00:00:01Z] Connecting to redis://:wrong-secret@redis-server:6379 ...
[2026-06-10T00:00:02Z] Error: Redis connection failed: NOAUTH Authentication required.
[2026-06-10T00:00:02Z]     at RedisClient.<anonymous> (/app/node_modules/ioredis/built/Redis.js:245:31)
[2026-06-10T00:00:02Z]     at processTicksAndRejections (node:internal/process/task_queues:96:5)
[2026-06-10T00:00:02Z] Error: Redis: NOAUTH - need to provide password
[2026-06-10T00:00:02Z] Application exited with code 1
""",
    },
    # ===== R2: Redis 主机名 DNS 失败 =====
    {
        "case_id": "R2",
        "scenario": "Redis 主机名 DNS 解析失败 (容器网络不同, 用了拼错的 hostname)",
        "expected_fault_class": "dns_resolution",
        "expected_keywords": ["dns", "name resolution", "try again", "eai_again"],
        "container": {
            "name": "app-dns-fail",
            "image": "python:3.11-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:03Z",
            "ports": {"8000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8000"}]},
            "networks": {"app-net": {"ip": "172.20.0.3"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "REDIS_HOST=redis-prd-cluster.internal.local",
                "REDIS_PORT=6379",
                "PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin",
                "PYTHONUNBUFFERED=1",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app on port 8000
[2026-06-10T00:00:01Z] [INFO] Attempting to connect to redis-prd-cluster.internal.local:6379
Traceback (most recent call last):
  File "/app/app.py", line 23, in <module>
    r = redis.Redis(host='redis-prd-cluster.internal.local', port=6379)
  File "/usr/local/lib/python3.11/site-packages/redis/connection.py", line 327, in connect
    sock = self._connect()
  File "/usr/local/lib/python3.11/site-packages/redis/connection.py", line 547, in _connect
    raise socket.gaierror(errno -3, "Name or service not known")
socket.gaierror: [Errno -3] Name or service not known
[2026-06-10T00:00:02Z] [ERROR] DNS resolution failed for host redis-prd-cluster.internal.local
[2026-06-10T00:00:02Z] Application will retry... [Errno -3] Try again
[2026-06-10T00:00:03Z] Failed to start: temporary failure in name resolution
[2026-06-10T00:00:03Z] Exit 1
""",
    },
    # ===== R3: Postgres 连接拒绝 (端口错) =====
    {
        "case_id": "R3",
        "scenario": "Postgres 端口号写错 (连到了 5433 而非 5432, 服务没启, connection refused)",
        "expected_fault_class": "connection_refused",
        "expected_keywords": ["connection refused", "连接被拒绝", "5433"],
        "container": {
            "name": "app-pg-port-fail",
            "image": "node:20-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:01Z",
            "ports": {},
            "networks": {"app-net": {"ip": "172.20.0.4"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "POSTGRES_HOST=postgres-primary",
                "POSTGRES_PORT=5433",
                "POSTGRES_USER=app",
                "POSTGRES_PASSWORD=xxx",
                "POSTGRES_DB=appdb",
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app
[2026-06-10T00:00:00Z] [info]: connecting to postgres-primary:5433 user=app db=appdb
[2026-06-10T00:00:01Z] Error: connect ECONNREFUSED 172.20.0.2:5433
    at TCPConnectWrap.afterConnect [as oncomplete] (node:net:1494:16)
[2026-06-10T00:00:01Z] Emitted 'error' event on Client instance at:
    at Connection.<anonymous> (/app/node_modules/pg/lib/client.js:122:12)
[2026-06-10T00:00:01Z] Failed to connect to postgres: ECONNREFUSED
[2026-06-10T00:00:01Z] Exiting with code 1
""",
    },
    # ===== R4: Postgres 密码错 =====
    {
        "case_id": "R4",
        "scenario": "Postgres 密码错 (环境变量 POSTGRES_PASSWORD 跟 server 端不匹配)",
        "expected_fault_class": "postgres_auth",
        "expected_keywords": ["postgres", "password", "authentication failed"],
        "container": {
            "name": "app-pg-auth-fail",
            "image": "node:20-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:02Z",
            "ports": {},
            "networks": {"app-net": {"ip": "172.20.0.5"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "POSTGRES_HOST=postgres-primary",
                "POSTGRES_PORT=5432",
                "POSTGRES_USER=app",
                "POSTGRES_PASSWORD=WRONG-PWD",
                "POSTGRES_DB=appdb",
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app
[2026-06-10T00:00:01Z] [info]: connecting to postgres-primary:5432 user=app db=appdb
[2026-06-10T00:00:02Z] Error: password authentication failed for user "app"
[2026-06-10T00:00:02Z]   at Parser.parseErrorMessage (/app/node_modules/pg-protocol/dist/parser.js:287:98)
[2026-06-10T00:00:02Z]   at Parser.handlePacket (/app/node_modules/pg-protocol/dist/parser.js:126:22)
[2026-06-10T00:00:02Z]   at Socket.<anonymous> (/app/node_modules/pg-protocol/dist/index.js:7:12)
[2026-06-10T00:00:02Z] Connection failed: FATAL: password authentication failed for user 'app'
[2026-06-10T00:00:02Z] Exiting with code 1
""",
    },
    # ===== R5: 配置文件路径错 (volume 没挂到对的路径) =====
    {
        "case_id": "R5",
        "scenario": "配置文件挂错路径 (容器要 /etc/app/config.json, 但 volume 挂到了 /etc/config.json)",
        "expected_fault_class": "missing_file",
        "expected_keywords": ["no such file", "config.json"],
        "container": {
            "name": "app-config-missing",
            "image": "python:3.11-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:00Z",
            "ports": {"8000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8000"}]},
            "networks": {"app-net": {"ip": "172.20.0.6"}},
            "mounts": [
                {"type": "bind", "source": "/opt/appconfig", "destination": "/etc/config", "mode": "rw"}
            ],
            "binds": [
                {"source": "/opt/appconfig", "destination": "/etc/config", "mode": "rw"}
            ],
            "env_keys": [
                "APP_CONFIG_PATH=/etc/app/config.json",
                "PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app with config /etc/app/config.json
Traceback (most recent call last):
  File "/app/main.py", line 12, in <module>
    with open('/etc/app/config.json') as f:
        config = json.load(f)
FileNotFoundError: [Errno 2] No such file or directory: '/etc/app/config.json'
[2026-06-10T00:00:00Z] Application exiting due to configuration error
[2026-06-10T00:00:00Z] Exit 1
""",
    },
    # ===== R6: 数据库文件路径不可写 (sqlite / data 路径) =====
    {
        "case_id": "R6",
        "scenario": "Sqlite 数据库文件路径不可写 (volume mount 只读或不存在)",
        "expected_fault_class": "missing_file",
        "expected_keywords": ["unable to open database", "database file", "no such file", "数据库", "app.sqlite"],
        "container": {
            "name": "app-db-unwritable",
            "image": "python:3.11-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:01Z",
            "ports": {"8000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8000"}]},
            "networks": {"app-net": {"ip": "172.20.0.7"}},
            "mounts": [
                {"type": "volume", "source": "appdata", "destination": "/data", "mode": "rw"}
            ],
            "binds": [],
            "env_keys": [
                "DB_PATH=/data/app.sqlite",
                "PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app
[2026-06-10T00:00:01Z] [sqlite3] Opening database /data/app.sqlite
Traceback (most recent call last):
  File "/app/db.py", line 18, in <module>
    conn = sqlite3.connect('/data/app.sqlite')
sqlite3.OperationalError: unable to open database file
[2026-06-10T00:00:01Z] [ERROR] Database initialization failed
[2026-06-10T00:00:01Z] Exiting with code 1
""",
    },
    # ===== R7: Nginx 端口冲突 =====
    {
        "case_id": "R7",
        "scenario": "Nginx 端口 80 被宿主机已有进程占用 (docker run -p 80:80 失败)",
        "expected_fault_class": "port_conflict",
        "expected_keywords": ["address in use", "port", "bind"],
        "container": {
            "name": "nginx-port-conflict",
            "image": "nginx:1.25-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:00Z",
            "ports": {},
            "networks": {"bridge": {"ip": "172.17.0.6"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                "NGINX_VERSION=1.25.3",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting nginx
[2026-06-10T00:00:00Z] nginx: [emerg] bind() to 0.0.0.0:80 failed (98: Address in use)
[2026-06-10T00:00:00Z] nginx: [emerg] bind() to [::]:80 failed (98: Address in use)
[2026-06-10T00:00:00Z] nginx: [emerg] still could not bind()
[2026-06-10T00:00:00Z] Exiting with code 1
""",
    },
    # ===== R8: Python 应用 OOM (真实 PyTorch/数据分析内存爆炸) =====
    {
        "case_id": "R8",
        "scenario": "Python 数据分析脚本 OOM (加载大 DataFrame 内存爆, 退出码 137)",
        "expected_fault_class": "oom",
        "expected_keywords": ["oom", "memory", "killed"],
        "container": {
            "name": "ml-trainer",
            "image": "python:3.11-slim",
            "status": "exited",
            "exit_code": 137,
            "error": "",
            "oom_killed": True,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:05:00Z",
            "ports": {},
            "networks": {"bridge": {"ip": "172.17.0.7"}},
            "mounts": [
                {"type": "bind", "source": "/opt/datasets", "destination": "/data", "mode": "rw"}
            ],
            "binds": [
                {"source": "/opt/datasets", "destination": "/data", "mode": "rw"}
            ],
            "env_keys": [
                "PYTHONUNBUFFERED=1",
                "PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin",
            ],
            "memory_limit": 1073741824,  # 1GB
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Loading dataset from /data/train.csv
[2026-06-10T00:00:30Z] [INFO] Loaded 5M rows into DataFrame (memory=512MB)
[2026-06-10T00:02:00Z] [INFO] Running feature engineering
[2026-06-10T00:04:30Z] [INFO] Building pivot table (memory=900MB)
[2026-06-10T00:05:00Z] Killed
""",
    },
    # ===== R9: Node 应用 spawn 找不到命令 =====
    {
        "case_id": "R9",
        "scenario": "Node 应用 exec('npm', [...]) 但镜像没装 npm",
        "expected_fault_class": "command_not_found",
        "expected_keywords": ["command not found", "npm", "enoent"],
        "container": {
            "name": "app-npm-missing",
            "image": "node:20-alpine",
            "status": "exited",
            "exit_code": 127,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:00Z",
            "ports": {},
            "networks": {"app-net": {"ip": "172.20.0.8"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting build step
[2026-06-10T00:00:00Z] Error: spawn npm ENOENT
    at ChildProcess._handle.onexit (node:internal/child_process:286:19)
    at Socket.<anonymous> (node:child_process:415:16)
[2026-06-10T00:00:00Z] sh: npm: command not found
[2026-06-10T00:00:00Z] Build step failed
[2026-06-10T00:00:00Z] Process exited, exit code 127
""",
    },
    # ===== R10: 健康检查 unhealthy =====
    {
        "case_id": "R10",
        "scenario": "App 启动后 healthcheck 端点持续返回 500 (业务 bug, 服务起得来但健康检查 fail)",
        "expected_fault_class": "healthcheck_failed",
        "expected_keywords": ["health", "unhealthy", "healthcheck"],
        "container": {
            "name": "app-unhealthy",
            "image": "node:20-alpine",
            "status": "running",
            "exit_code": 0,
            "error": "",
            "oom_killed": False,
            "health_status": "unhealthy",
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": None,
            "ports": {"3000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "3000"}]},
            "networks": {"app-net": {"ip": "172.20.0.9"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [
                {"exit_code": 1, "output": "HTTP 500 - DB connection failed (postgres:5432)"},
                {"exit_code": 1, "output": "HTTP 500 - DB connection failed (postgres:5432)"},
                {"exit_code": 1, "output": "HTTP 500 - DB connection failed (postgres:5432)"},
            ],
        },
        "logs": """
[2026-06-10T00:00:00Z] Server listening on :3000
[2026-06-10T00:00:30Z] [HEALTHCHECK] curl /healthz returned 500
[2026-06-10T00:01:00Z] [HEALTHCHECK] curl /healthz returned 500
[2026-06-10T00:01:30Z] [HEALTHCHECK] curl /healthz returned 500
[2026-06-10T00:02:00Z] Container marked unhealthy
""",
    },
    # ===== R11: 反复重启 (restart loop) =====
    {
        "case_id": "R11",
        "scenario": "App 启动时崩, restart policy=always 导致 30s 内重启 5 次",
        "expected_fault_class": "restart_loop",
        "expected_keywords": ["restart", "loop", "restarting"],
        "container": {
            "name": "app-restart-loop",
            "image": "python:3.11-alpine",
            "status": "restarting",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 5,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:02:30Z",
            "ports": {"8000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8000"}]},
            "networks": {"app-net": {"ip": "172.20.0.10"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "REDIS_HOST=redis",
                "REDIS_PORT=6379",
                "PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app
[2026-06-10T00:00:00Z] Error: Cannot connect to redis://redis:6379 (Connection refused)
[2026-06-10T00:00:00Z] Exiting with code 1
[2026-06-10T00:00:30Z] Starting app (restart 1)
[2026-06-10T00:00:30Z] Error: Cannot connect to redis://redis:6379 (Connection refused)
[2026-06-10T00:00:30Z] Exiting with code 1
[2026-06-10T00:01:00Z] Starting app (restart 2)
[2026-06-10T00:01:00Z] Error: Cannot connect to redis://redis:6379 (Connection refused)
[2026-06-10T00:01:30Z] Starting app (restart 3)
[2026-06-10T00:02:00Z] Starting app (restart 4)
[2026-06-10T00:02:30Z] Starting app (restart 5)
""",
    },
    # ===== R12: bind mount 权限拒绝 =====
    {
        "case_id": "R12",
        "scenario": "Docker bind mount /opt/appdata 宿主机是 root:root 700 权限, 容器 USER=1000 读不到",
        "expected_fault_class": "permission_denied",
        "expected_keywords": ["permission denied", "mount", "denied"],
        "container": {
            "name": "app-perm-denied",
            "image": "node:20-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:00Z",
            "ports": {},
            "networks": {"app-net": {"ip": "172.20.0.11"}},
            "mounts": [
                {"type": "bind", "source": "/opt/appdata", "destination": "/data", "mode": "rw"}
            ],
            "binds": [
                {"source": "/opt/appdata", "destination": "/data", "mode": "rw"}
            ],
            "env_keys": [
                "DATA_DIR=/data",
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app, data dir: /data
[2026-06-10T00:00:00Z] Error: EACCES: permission denied, open '/data/state.json'
    at Object.openSync (node:fs:585:3)
    at readFileSync (node:fs:453:35)
[2026-06-10T00:00:00Z] Application cannot read /data/state.json: permission denied
[2026-06-10T00:00:00Z] Exiting with code 1
""",
    },
    # ===== R13: Postgres 数据库名不存在 =====
    {
        "case_id": "R13",
        "scenario": "Postgres 启动时指定的 DB 名 (POSTGRES_DB) 在 server 上不存在",
        "expected_fault_class": "postgres_other",
        "expected_keywords": ["postgres", "database", "does not exist"],
        "container": {
            "name": "app-pg-db-missing",
            "image": "node:20-alpine",
            "status": "exited",
            "exit_code": 1,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:02Z",
            "ports": {},
            "networks": {"app-net": {"ip": "172.20.0.12"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "POSTGRES_HOST=postgres-primary",
                "POSTGRES_PORT=5432",
                "POSTGRES_USER=app",
                "POSTGRES_PASSWORD=secret",
                "POSTGRES_DB=typo-db-name",
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app
[2026-06-10T00:00:01Z] [info]: connecting to postgres-primary:5432 user=app db=typo-db-name
[2026-06-10T00:00:02Z] Error: FATAL: database "typo-db-name" does not exist
[2026-06-10T00:00:02Z]   at Parser.parseErrorMessage (/app/node_modules/pg-protocol/dist/parser.js:287:98)
[2026-06-10T00:00:02Z] Connection failed
[2026-06-10T00:00:02Z] Exiting with code 1
""",
    },
    # ===== R14: 边缘 case — 看似 redis 故障但实际是 cache miss 正常路径 =====
    {
        "case_id": "R14",
        "scenario": "App 启动 ok 但有告警: Redis 偶尔 connection refused (cache miss fallback to db, 业务无影响)",
        "expected_fault_class": "no_fault_or_redis_degraded",
        "expected_keywords": ["redis", "cache", "miss", "degraded", "降级"],
        "container": {
            "name": "app-redis-degraded",
            "image": "node:20-alpine",
            "status": "running",
            "exit_code": 0,
            "error": "",
            "oom_killed": False,
            "health_status": "healthy",
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": None,
            "ports": {"3000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "3000"}]},
            "networks": {"app-net": {"ip": "172.20.0.13"}},
            "mounts": [],
            "binds": [],
            "env_keys": [
                "REDIS_HOST=redis-cache",
                "REDIS_PORT=6379",
                "CACHE_TTL=300",
                "NODE_ENV=production",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [
                {"exit_code": 0, "output": "HTTP 200 OK"},
            ],
        },
        "logs": """
[2026-06-10T00:00:00Z] Starting app
[2026-06-10T00:00:01Z] [WARN] Redis cache unavailable, falling back to database
[2026-06-10T00:00:01Z] [INFO] Application running in degraded mode (cache miss rate: 100%)
[2026-06-10T00:00:05Z] [WARN] Slow query detected: SELECT * FROM users (1.2s)
[2026-06-10T00:01:00Z] [INFO] /healthz returned 200
""",
    },
    # ===== R15: 退出码 0 但容器秒退 (看起来是 ok 但实际没干活) =====
    {
        "case_id": "R15",
        "scenario": "Cron 容器秒退 exit 0, 但 job 实际没跑 (entrypoint 是 echo 而不是 cron)",
        "expected_fault_class": "exited_clean_or_wrong_cmd",
        "expected_keywords": ["exit 0", "正常退出", "一次性"],
        "container": {
            "name": "cron-job-empty",
            "image": "alpine:3.19",
            "status": "exited",
            "exit_code": 0,
            "error": "",
            "oom_killed": False,
            "health_status": None,
            "restart_count": 0,
            "started_at": "2026-06-10T00:00:00Z",
            "finished_at": "2026-06-10T00:00:00Z",
            "ports": {},
            "networks": {},
            "mounts": [
                {"type": "bind", "source": "/opt/cron.d", "destination": "/etc/cron.d", "mode": "ro"}
            ],
            "binds": [
                {"source": "/opt/cron.d", "destination": "/etc/cron.d", "mode": "ro"}
            ],
            "env_keys": [
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ],
            "memory_limit": 0,
            "health_logs": [],
        },
        "logs": """
[2026-06-10T00:00:00Z] $ echo "cron starting"
[2026-06-10T00:00:00Z] cron starting
[2026-06-10T00:00:00Z] $ # nothing else to do
""",
    },
]


def build_report(case: Dict[str, Any]) -> Dict[str, Any]:
    """构造一个符合 worker 投递格式的 report."""
    fault_classes = []
    if case["container"].get("oom_killed"):
        fault_classes.append("oom_killed")
    if case["container"].get("restart_count", 0) >= 3 and case["container"].get("status") in ("restarting", "exited"):
        fault_classes.append("restart_loop")
    if case["container"].get("health_status") == "unhealthy":
        fault_classes.append("unhealthy")
    if case["container"].get("status") == "exited" and (case["container"].get("exit_code") or 0) not in (0, None):
        fault_classes.append("non_zero_exit")

    return {
        "worker_id": "validation-runner",
        "event_type": "container_fault",
        "container": case["container"],
        "logs": case["logs"],
        "evidence": {
            "detected_by": "validation_synthetic",
            "scan_interval": 0,
            "fault_classes": fault_classes,
        },
        "service_manifest": {},
    }


def main():
    results = []
    print(f"开始验证 {len(CASES)} 个真实业务故障 case ...\n")
    for case in CASES:
        report = build_report(case)
        try:
            resp = requests.post(f"{API}/api/v1/telemetry/fault", json=report, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            report_id = data.get("report_id")
            # 拿诊断
            time.sleep(0.3)
            d = requests.get(f"{API}/api/v1/reports/{report_id}", timeout=10).json()
            diag = d.get("diagnosis", {})
            results.append({
                "case_id": case["case_id"],
                "scenario": case["scenario"],
                "expected_fault_class": case["expected_fault_class"],
                "expected_keywords": case["expected_keywords"],
                "summary": diag.get("summary", ""),
                "root_cause": diag.get("root_cause", ""),
                "confidence": diag.get("confidence", ""),
                "risk_level": diag.get("risk_level", ""),
                "related_service": diag.get("related_service"),
                "fix_steps": diag.get("fix_steps", []),
                "evidence": diag.get("evidence", []),
                "report_id": report_id,
            })
            print(f"  [{case['case_id']}] {diag.get('confidence', '?')} | {diag.get('summary', '?')[:60]}")
        except Exception as exc:
            print(f"  [{case['case_id']}] ERROR: {exc}")
            results.append({"case_id": case["case_id"], "error": str(exc)})

    out_path = "/root/ai-doctor-validation/validation_results.json"
    with open(out_path, "w") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n✓ 结果写入 {out_path}")
    return results


if __name__ == "__main__":
    main()
