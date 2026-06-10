"""Diagnoser: rule-based fallback (20 classes) + optional LLM.

V0.1 contract: ALWAYS output structured JSON with:
- summary, root_cause, evidence[], confidence, fix_steps[], related_service, risk_level
"""
import os
from typing import Any, Dict, List, Optional


# ---------- Structured output schema ----------
def empty_diagnosis() -> Dict[str, Any]:
    return {
        "summary": "",
        "root_cause": "",
        "evidence": [],
        "confidence": "LOW",
        "fix_steps": [],
        "related_service": None,
        "risk_level": "MEDIUM",
    }


def env_has_service(env_keys, service_prefixes):
    """严格判定 env 变量是否属于某服务. service_prefixes 是 token 列表 (大写), 比如 ['POSTGRES', 'PG'].

    规则: env key 按 _ 分割, 任一 token 完整匹配 prefix 才算命中 (避免 GPG_KEY 误命中 PG).
    """
    for k in env_keys:
        key_name = k.split('=', 1)[0].upper()
        parts = key_name.replace('-', '_').split('_')
        for part in parts:
            if part in service_prefixes:
                return True
    return False


# ---------- Build prompt for LLM ----------
def build_prompt(report: Dict[str, Any]) -> str:
    container = report.get("container", {})
    # 精简容器信息给 LLM 看
    container_summary = {
        "name": container.get("name"),
        "image": container.get("image"),
        "status": container.get("status"),
        "exit_code": container.get("exit_code"),
        "error": container.get("error"),
        "oom_killed": container.get("oom_killed"),
        "health_status": container.get("health_status"),
        "restart_count": container.get("restart_count"),
        "started_at": container.get("started_at"),
        "finished_at": container.get("finished_at"),
        "ports": container.get("ports"),
        "mounts": container.get("mounts"),
        "binds": container.get("binds"),
        "networks": container.get("networks"),
        "env_keys": container.get("env_keys"),
        "memory_limit": container.get("memory_limit"),
    }
    health_logs = (container.get("health_logs") or [])[-3:]
    evidence = report.get("evidence", {})
    fault_classes = evidence.get("fault_classes", [])

    return f"""你是 Docker 运行时故障诊断专家。请根据容器状态和最近日志，给出**根因 + 修复步骤**。

# 规则
- 优先看 exit_code / error / oom_killed / health_status
- 再看 recent_logs 找关键字 (permission denied / connection refused / no such file / address in use / oom / mysql refused / redis refused / etc.)
- 给出**可执行**的 fix_steps, 每条 ≤ 80 字符
- confidence: HIGH (日志明确) / MEDIUM (日志提示) / LOW (只有状态)
- risk_level: HIGH (数据丢失/OOM/反复重启) / MEDIUM (服务不可用) / LOW (单次启动失败)

# 输出格式 (严格 JSON, 不要 markdown 围栏, 不要解释)
{{
  "summary": "一句话总结 (≤ 80 字符)",
  "root_cause": "根因说明 (≤ 200 字符)",
  "evidence": ["证据 1", "证据 2", ...],
  "confidence": "LOW|MEDIUM|HIGH",
  "fix_steps": ["步骤 1", "步骤 2", ...],
  "related_service": "postgres/redis/nginx/... 或 null",
  "risk_level": "LOW|MEDIUM|HIGH"
}}

# 输入
故障类别 (worker 已检测): {fault_classes}

容器状态:
{container_summary}

健康检查最近日志:
{health_logs}

最近应用日志 (末 3000 字符):
{report.get("logs", "")[-3000:]}
"""


# ---------- 20-class fallback rule diagnostic ----------
def fallback_diagnosis(report: Dict[str, Any]) -> Dict[str, Any]:
    c = report.get("container", {}) or {}
    status = c.get("status", "unknown")
    exit_code = c.get("exit_code")
    oom = c.get("oom_killed")
    health = c.get("health_status")
    restart_count = c.get("restart_count") or 0
    memory_limit = c.get("memory_limit") or 0
    env_keys = c.get("env_keys") or []
    mounts = c.get("mounts") or []
    binds = c.get("binds") or []
    ports = c.get("ports") or {}
    image = c.get("image", "unknown")
    name = c.get("name", "unknown")

    logs = (report.get("logs", "") or "").lower()
    log_orig = report.get("logs", "") or ""
    evidence = report.get("evidence", {}) or {}
    fault_classes = evidence.get("fault_classes", [])

    out = empty_diagnosis()
    out["evidence"] = [
        f"container_status={status}",
        f"exit_code={exit_code}",
        f"oom_killed={oom}",
        f"health_status={health}",
        f"restart_count={restart_count}",
        f"detected_fault_classes={fault_classes}",
    ]

    # ===== 优先级 1: OOM =====
    if oom:
        out["summary"] = f"容器 {name} 被 OOM Killed"
        out["root_cause"] = "容器内存使用超过 cgroup 限制, 内核 OOM killer 终止进程。"
        if memory_limit and memory_limit > 0:
            mem_mb = memory_limit // (1024 * 1024)
            out["root_cause"] += f" (限制: {mem_mb} MB)"
        out["evidence"].append("State.OOMKilled=true")
        out["fix_steps"] = [
            f"提高 memory 限制: --memory=1g (当前 0 表示无限制, 考虑加显式限制)",
            "docker inspect 看 MemoryStats.max_usage 找峰值",
            "检查应用是否存在内存泄漏 (heap dump / pprof)",
            "如 Java 应用, 设置 -Xmx 不超过容器限制的 75%",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "HIGH"
        out["related_service"] = image.split(":")[0] if image else None
        return out

    # ===== 优先级 2: 重启循环 =====
    if "restart_loop" in fault_classes or (restart_count >= 3 and status in ("restarting", "exited")):
        out["summary"] = f"容器 {name} 反复重启 ({restart_count} 次)"
        out["root_cause"] = "容器启动后立即崩溃, 触发 restart 策略。"
        if exit_code == 1:
            out["root_cause"] += " exit 1 通常是启动命令错或配置缺失。"
        elif exit_code == 2:
            out["root_cause"] += " exit 2 通常是配置语法错或权限拒绝。"
        elif exit_code == 7:
            out["root_cause"] += " exit 7 通常是网络/依赖不可达。"
        elif exit_code == 126:
            out["root_cause"] += " exit 126 表示命令找到但无执行权限。"
        elif exit_code == 127:
            out["root_cause"] += " exit 127 表示命令未找到。"
        out["evidence"].append(f"restart_count={restart_count} >= 3")
        out["fix_steps"] = [
            "docker logs <container> 看崩溃前的最后输出",
            "临时关 restart 策略: docker update --restart=no <container>",
            "手动前台启动: docker run -it --entrypoint /bin/sh <image>",
            "在容器内执行原始 entrypoint 命令复现",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "HIGH"
        return out

    # ===== 优先级 3: 健康检查失败 =====
    if health == "unhealthy":
        out["summary"] = f"容器 {name} 健康检查失败"
        out["root_cause"] = "healthcheck 命令返回非 0, 服务进程可能未监听 0.0.0.0 或未启动完成。"
        health_logs = c.get("health_logs") or []
        for hl in health_logs:
            out["evidence"].append(f"health_log exit={hl.get('exit_code')}: {(hl.get('output') or '')[:80]}")
        out["fix_steps"] = [
            "手动执行 healthcheck 命令: docker exec <container> <health-cmd>",
            "确认服务监听 0.0.0.0 而不是 127.0.0.1",
            "在 compose 中加大 healthcheck.start_period 给启动时间",
            "curl 进入容器打 healthcheck 端点验证",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        return out

    # ===== 优先级 4: exit 126/127 (命令权限/缺失) =====
    if exit_code == 127:
        out["summary"] = f"容器 {name} 退出码 127 (命令未找到)"
        out["root_cause"] = "entrypoint 指定的命令在镜像内不存在。"
        out["evidence"].append("ExitCode=127")
        out["fix_steps"] = [
            "docker run -it --entrypoint /bin/sh <image> 进入镜像",
            "which <cmd> 确认命令是否存在",
            "检查 Dockerfile 依赖安装步骤是否完整",
            "如果用自定义 entrypoint, 确认 PATH 含目标目录",
        ]
        out["confidence"] = "MEDIUM"
        out["risk_level"] = "MEDIUM"
        return out

    if exit_code == 126:
        out["summary"] = f"容器 {name} 退出码 126 (权限拒绝)"
        out["root_cause"] = "entrypoint 命令存在但无执行权限, 通常是 volume 挂载覆盖了可执行位。"
        out["evidence"].append("ExitCode=126")
        out["fix_steps"] = [
            "docker exec -it <container> ls -la <entrypoint>",
            "宿主机: chmod +x <file>",
            "compose 加 user: root 或调整 image USER",
            "避免把可执行文件 bind mount 到容器覆盖",
        ]
        out["confidence"] = "MEDIUM"
        out["risk_level"] = "MEDIUM"
        return out

    # ===== 优先级 5: 日志关键字 (覆盖剩余 14 类) =====
    # 5.1 端口冲突
    # 注意: docker 输出是 "bind: Address in use" / "Address already in use" / "port is already allocated"
    # Python OSError 格式: "Address in use" (4 词, 无 "already")
    if "address in use" in logs or "port is already allocated" in logs or "bind:" in logs and "address" in logs:
        out["summary"] = f"容器 {name} 端口冲突"
        out["root_cause"] = "进程尝试绑定端口, 但该端口已被其他进程或容器占用。"
        out["evidence"].append("日志含 'Address in use' / 'port is already allocated'")
        if ports:
            port_info = list(ports.keys())[:3]
            out["evidence"].append(f"目标端口: {port_info}")
        out["fix_steps"] = [
            "ss -tlnp | grep <port> 查宿主机占用方",
            "docker ps 查其他容器是否占用同端口",
            "修改 compose ports 映射到空闲端口",
            "或停掉冲突进程/容器",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        return out

    # 5.2 权限拒绝
    if "permission denied" in logs:
        out["summary"] = f"容器 {name} 权限拒绝"
        out["root_cause"] = "进程无权限访问某资源 (文件/socket/端口)。"
        out["evidence"].append("日志含 'Permission denied'")
        out["fix_steps"] = [
            "docker exec -it <container> id 看当前用户",
            "宿主机: chmod 777 <bind-path> 或 chown 容器用户",
            "调整 Dockerfile USER 指令",
            "如挂载 /var/run/docker.sock 注意安全风险",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        return out

    # 5.3 文件不存在 (missing config)
    if "no such file or directory" in logs:
        # 提取文件名
        import re
        m = re.search(r"'([^']+)': no such file", log_orig, re.IGNORECASE) or \
            re.search(r"no such file or directory: '([^']+)'", log_orig, re.IGNORECASE)
        missing = m.group(1) if m else "<unknown>"
        out["summary"] = f"容器 {name} 找不到文件: {missing}"
        out["root_cause"] = f"进程尝试打开 '{missing}' 但文件不存在, 常见于配置/密钥/SQL 文件未挂载或路径错。"
        out["evidence"].append(f"日志含 'No such file': {missing}")
        # 检查是否有相关 mount
        for mnt in mounts:
            if missing.startswith(mnt.get("destination", "")):
                out["evidence"].append(f"挂载点匹配: {mnt.get('source')} -> {mnt.get('destination')}")
        out["fix_steps"] = [
            f"docker exec <container> ls -la {os.path.dirname(missing) or '/'}",
            "宿主机确认文件存在: ls -la <host-path>",
            "compose 检查 volumes 路径是否正确",
            "configmap/secret 是否已创建并挂载",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        return out

    # 5.3.5 数据库/文件 open 错误 (R6 修复: sqlite3.OperationalError 跟 FileNotFoundError 区别)
    if "unable to open database" in logs or "database is locked" in logs \
            or "cannot open database" in logs or "disk full" in logs:
        import re
        path_m = re.search(r"open(?:ing)?\s+(?:database\s+)?['\"]?([/\w.\-]+)['\"]?", log_orig, re.IGNORECASE)
        db_path = path_m.group(1) if path_m else "<unknown>"
        kind = "数据库被锁" if "database is locked" in logs else "数据库文件无法打开"
        out["summary"] = f"容器 {name} {kind}: {db_path}"
        out["root_cause"] = f"进程尝试打开 '{db_path}' 失败, 路径不存在/无写权限/磁盘满, 或 SQLite 持有锁。"
        out["evidence"].append(f"日志含数据库错误: {db_path}")
        for mnt in mounts:
            if db_path.startswith(mnt.get("destination", "")):
                out["evidence"].append(f"挂载点匹配: {mnt.get('source')} -> {mnt.get('destination')}")
        out["fix_steps"] = [
            f"docker exec <container> ls -la {os.path.dirname(db_path) or '/'}",
            f"docker exec <container> touch {db_path} 测写权限",
            "宿主机: chmod 777 <bind-path> 或 chown 容器用户",
            "df -h 查宿主机磁盘空间",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        out["related_service"] = "database"
        return out

    # 5.4 命令未找到 (跟 exit 127 区别: 进程内 exec 失败)
    if "command not found" in logs or "not found in $path" in logs:
        out["summary"] = f"容器 {name} 命令未找到"
        out["root_cause"] = "shell 脚本调用的命令在镜像中不存在, 通常是基础镜像缺工具或 PATH 错。"
        out["evidence"].append("日志含 'command not found'")
        out["fix_steps"] = [
            "docker exec <container> echo $PATH 检查 PATH",
            "which <cmd> 找命令位置",
            "基础镜像: apt-get install / apk add 装依赖",
            "确认 entrypoint 用的 shell 是 bash/sh (sh 不支持某些语法)",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        return out

    # 5.5 Python module not found
        import re
        m = re.search(r"no module named '([^']+)'", log_orig, re.IGNORECASE)
        mod = m.group(1) if m else "<unknown>"
        out["summary"] = f"容器 {name} Python 模块缺失: {mod}"
        out["root_cause"] = f"Python 进程 import '{mod}' 失败, 镜像未安装该包或虚拟环境错。"
        out["evidence"].append(f"日志含 'No module named': {mod}")
        out["fix_steps"] = [
            "pip install <mod> 或 poetry add <mod>",
            "检查 Dockerfile 是否有 COPY requirements.txt + pip install",
            "确认用的是镜像的 python (not 宿主), 路径是否在 PYTHONPATH",
            "如用 venv, docker-compose 不应挂载覆盖 site-packages",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        return out

    # 5.6 通用 connection refused (R3 修复: 必须先排除 auth/DNS, 否则 R3 误判为 Postgres 认证)
    # 注意: Node 错误是 "ECONNREFUSED", 不是 "Connection refused", 必须同时匹配
    if ("connection refused" in logs or "econnrefused" in logs) \
            and "password authentication failed" not in logs \
            and "noauth" not in logs \
            and "access denied for user" not in logs \
            and not any(s in logs for s in ["name resolution", "try again", "eai_again", "errno -3", "errno -2"]):
        # 提取端口 (避免时间戳 2026-06-10T00:00:00Z 里的 :00 误匹配)
        import re
        port_m = re.search(r"(?:\d{1,3}\.){3}\d{1,3}:(\d{2,5})", log_orig) \
                 or re.search(r"(?:localhost|host|primary|slave|0\.0\.0\.0|127\.0\.0\.1):(\d{2,5})", log_orig) \
                 or re.search(r"port\s+(\d{2,5})", log_orig, re.IGNORECASE)
        port_info = port_m.group(1) if port_m else "?"
        # 如果 env_keys 里有 POSTGRES/REDIS/MYSQL 之类, 标注相关 service
        related = None
        for svc, toks in [("postgres", ["POSTGRES", "POSTGRESQL", "PG"]),
                          ("redis", ["REDIS"]),
                          ("mysql", ["MYSQL", "MARIADB"])]:
            if env_has_service(env_keys, toks):
                related = svc
                break
        out["summary"] = f"容器 {name} 连接被拒绝 (端口 {port_info})"
        out["root_cause"] = f"客户端尝试连接端口 {port_info} 被拒绝, 通常是目标服务未启动/端口错。"
        out["evidence"].append(f"日志含 'Connection refused' on :{port_info}")
        if related:
            out["evidence"].append(f"env 含 {related} 变量, 推测目标服务为 {related}")
        out["fix_steps"] = [
            f"docker ps 确认目标服务容器在跑",
            f"docker exec <target> netstat -tln 看端口 {port_info} 是否监听",
            f"确认客户端用的是 {port_info} 端口 (环境变量中 port 字段)",
            "目标服务监听 0.0.0.0 而不是 127.0.0.1",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        out["related_service"] = related or "network"
        return out

    # 5.6.5 DNS 解析失败 - 必须早于服务认证规则, 否则 "Try again" 会被 Redis/PG 误判
    if any(s in logs for s in [
        "name resolution",
        "name or service not known",
        "temporary failure in name resolution",
        "nodename nor servname provided",
        "try again",
        "eai_again",
        "errno -3",
        "errno -2",
    ]):
        out["summary"] = f"容器 {name} DNS 解析失败"
        out["root_cause"] = "容器内 DNS 解析失败, 目标 hostname 不存在或网络 DNS 不通。"
        out["evidence"].append("日志含 DNS 错误 (EAI_AGAIN / Try again / name or service not known)")
        out["fix_steps"] = [
            "docker exec <container> cat /etc/resolv.conf",
            "docker exec <container> nslookup <target>",
            "确认 target hostname 拼写正确",
            "确认同 docker network (用 service name 而非 IP)",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "MEDIUM"
        out["related_service"] = "dns"
        return out

    # 5.7 MySQL/Postgres 特定
    if env_has_service(env_keys, ['MYSQL', 'MARIADB']) \
            or "mysql" in image.lower() or "mariadb" in image.lower() or "access denied for user" in logs:
        out["summary"] = f"容器 {name} MySQL/MariaDB 认证失败"
        out["root_cause"] = "MySQL 拒绝了客户端的 user/password, 常见于环境变量未注入或密码错。"
        out["evidence"].append("MySQL image + 日志含 'Access denied'")
        # 检查 env
        for k in env_keys:
            if "MYSQL" in k.upper():
                out["evidence"].append(f"env: {k}")
        out["fix_steps"] = [
            "检查环境变量 MYSQL_ROOT_PASSWORD / MYSQL_USER / MYSQL_PASSWORD",
            "docker exec <container> env | grep -i mysql",
            "如用 docker-compose, 确认 env_file 路径正确",
            "首次启动: 删 -volume 重置数据库",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "HIGH"
        out["related_service"] = "mysql"
        return out

    if env_has_service(env_keys, ['POSTGRES', 'POSTGRESQL', 'PG']) \
            or "postgres" in image.lower() or "psql:" in logs or "password authentication failed for user" in logs:
        out["summary"] = f"容器 {name} Postgres 认证失败"
        out["root_cause"] = "Postgres 拒绝了客户端的 user/password。"
        out["evidence"].append("Postgres 连接 + 日志含 'password authentication failed'")
        out["fix_steps"] = [
            "检查环境变量 POSTGRES_PASSWORD / POSTGRES_USER",
            "docker exec -it <container> psql -U postgres 验证",
            "首次启动后改密码要清 -volume",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "HIGH"
        out["related_service"] = "postgres"
        return out

    # 5.8 Redis 特定
    if env_has_service(env_keys, ['REDIS']) \
            or "redis" in image.lower() or "redis: connection" in logs or "noauth authentication required" in logs:
        out["summary"] = f"容器 {name} Redis 认证/连接失败"
        out["root_cause"] = "Redis 拒绝连接 (NOAUTH 认证未通过 / 服务未启动)。"
        out["evidence"].append("Redis 连接 + 日志含 AUTH/noauth 报错")
        out["fix_steps"] = [
            "检查环境变量 REDIS_PASSWORD / REDIS_URL 是否正确",
            "docker exec -it <redis-container> redis-cli ping",
            "客户端是否传了 AUTH 密码, 注意 URL 编码 (:密码@host)",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "HIGH"
        out["related_service"] = "redis"
        return out

    # 5.9 通用 authentication failed
    if "authentication failed" in logs or "auth failed" in logs:
        out["summary"] = f"容器 {name} 认证失败"
        out["root_cause"] = "服务端拒绝了客户端提供的凭据。"
        out["evidence"].append("日志含 'authentication failed'")
        out["fix_steps"] = [
            "检查 .env / secrets 中的密码是否正确",
            "确认用户名大小写敏感",
            "如第一次跑, 初始化脚本可能未执行",
        ]
        out["confidence"] = "MEDIUM"
        out["risk_level"] = "MEDIUM"
        return out

    # 5.11 OOM in logs (没 oom_killed flag 但日志说 OOM)
    if "out of memory" in logs or "cannot allocate memory" in logs or "oom" in logs and exit_code == 137:
        out["summary"] = f"容器 {name} OOM (退出码 137)"
        out["root_cause"] = "进程被 SIGKILL (137), 内核 OOM killer 因内存不足终止。"
        out["evidence"].append("ExitCode=137 或日志含 OOM")
        out["fix_steps"] = [
            "docker inspect 看 OOMKilled 字段 (true/false)",
            "提高 memory 限制: --memory=2g",
            "应用层加内存监控 (jvm heap, python tracemalloc)",
        ]
        out["confidence"] = "HIGH"
        out["risk_level"] = "HIGH"
        return out

    # 5.12 Volume mount issue
    if "mount" in logs and ("denied" in logs or "readonly" in logs or "rofs" in logs):
        out["summary"] = f"容器 {name} Volume 挂载问题"
        out["root_cause"] = "挂载的 volume/bind 目录权限或文件系统异常。"
        out["evidence"].append("日志含 mount denied/readonly")
        if binds:
            out["evidence"].append(f"binds: {[b.get('source') for b in binds[:3]]}")
        out["fix_steps"] = [
            "宿主机: ls -la <bind-path>",
            "宿主机: chmod 777 或 chown 1000:1000 (匹配容器 USER)",
            "检查 SELinux/AppArmor: chmod +x / setenforce 0",
            "compose 加 :ro 或 :rw 显式声明",
        ]
        out["confidence"] = "MEDIUM"
        out["risk_level"] = "MEDIUM"
        return out

    # 5.13 Env missing (从 env_keys 推断)
    if not env_keys:
        out["summary"] = f"容器 {name} 没有任何环境变量"
        out["root_cause"] = "容器内 Env 为空, 可能是自定义镜像没继承基础镜像的 env, 或 .env 文件未挂载。"
        out["evidence"].append("env_keys 是空列表")
        out["fix_steps"] = [
            "docker exec <container> env 看实际变量",
            "compose 加 environment: 或 env_file:",
            "Dockerfile 加 ENV 指令",
        ]
        out["confidence"] = "LOW"
        out["risk_level"] = "LOW"
        return out

    # 5.14 健康检查不通过 (但 health_status 是 None, 用 health_logs)
    if c.get("health_logs"):
        last = c["health_logs"][-1] if c["health_logs"] else None
        if last and last.get("exit_code") not in (0, None):
            out["summary"] = f"容器 {name} 健康检查返回 {last.get('exit_code')}"
            out["root_cause"] = f"healthcheck 命令失败: {(last.get('output') or '')[:100]}"
            out["evidence"].append(f"health exit={last.get('exit_code')}")
            out["fix_steps"] = [
                "手动跑 healthcheck: docker exec <container> <health-cmd>",
                "确认 healthcheck 端点 URL/路径正确",
                "加大 start_period 给应用启动时间",
            ]
            out["confidence"] = "HIGH"
            out["risk_level"] = "MEDIUM"
            return out

    # ===== 兜底: 单纯 exited 状态 =====
    if status == "exited":
        if exit_code == 0:
            out["summary"] = f"容器 {name} 已正常退出 (exit 0)"
            out["root_cause"] = "容器执行完毕正常退出, 非故障。"
            out["evidence"].append("ExitCode=0, status=exited")
            out["fix_steps"] = ["检查应用是否设计为一次性任务", "如需常驻, 确认 CMD 是前台进程不是 sh -c"]
            out["confidence"] = "HIGH"
            out["risk_level"] = "LOW"
        else:
            out["summary"] = f"容器 {name} 退出码 {exit_code}"
            out["root_cause"] = "容器退出非 0, 日志未识别出明确关键字, 需人工排查。"
            out["evidence"].append(f"ExitCode={exit_code}, 日志前 200 字符: {log_orig[:200]}")
            out["fix_steps"] = [
                "docker logs <container> 看完整日志",
                "docker run -it <image> sh 进入手动跑 entrypoint",
                "检查 entrypoint 脚本的 set -e / set -x 输出",
            ]
            out["confidence"] = "LOW"
            out["risk_level"] = "MEDIUM"
        return out

    # ===== 终极兜底 =====
    out["summary"] = f"容器 {name} 状态异常: status={status}"
    out["root_cause"] = "worker 检测到容器 fault_class 但诊断规则未覆盖, 需结合日志人工分析。"
    out["evidence"].append(f"fault_classes={fault_classes}")
    out["fix_steps"] = [
        "docker logs --tail 200 <container>",
        "docker inspect <container> 看 State/Mounts/HostConfig",
        "把这个 case 加到 examples/faults/ 帮我们扩规则",
    ]
    out["confidence"] = "LOW"
    out["risk_level"] = "MEDIUM"
    return out


# ---------- Main entry ----------
async def diagnose(report: Dict[str, Any]) -> Dict[str, Any]:
    if not os.getenv("OPENAI_API_KEY"):
        return fallback_diagnosis(report)

    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI()
        resp = await client.chat.completions.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            messages=[
                {"role": "system", "content": "你是 Docker 运维诊断专家, 输出严格 JSON, 不要 markdown 围栏."},
                {"role": "user", "content": build_prompt(report)},
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
        )
        text = resp.choices[0].message.content or "{}"
        import json
        parsed = json.loads(text)
        # 强制 schema 完整性
        for k in ("summary", "root_cause", "evidence", "fix_steps", "confidence", "risk_level"):
            if k not in parsed:
                parsed[k] = "" if k in ("summary", "root_cause") else []
        return parsed
    except Exception as exc:
        out = fallback_diagnosis(report)
        out["evidence"].append(f"AI 调用失败, 已用规则诊断: {exc}")
        return out
