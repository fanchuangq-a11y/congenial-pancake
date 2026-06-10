# AI Runtime Doctor

> **AI Runtime Doctor is an AI-native Docker runtime diagnosis tool that explains why your containers fail and how to fix them.**

## 它做什么

- 🔍 **持续扫描** host 上的所有容器 (30s/次)
- 🚨 **检测 6 类故障**: exited / restarting / unhealthy / oom_killed / non_zero_exit / restart_loop / missing_logs_but_failed
- 🧠 **22 类规则诊断** (无 OpenAI key 也能用): 端口冲突 / 权限拒绝 / 文件缺失 / 数据库不可写 / 命令未找到 / Python 模块缺失 / connection refused (Node ECONNREFUSED + Python) / MySQL/Postgres/Redis 认证失败 / Postgres DB 名错 / DNS 失败 / OOM / volume 挂载问题 / env 缺失 / exit 126/127 / 重启循环 / 健康检查失败 / 正常退出 / 一次性任务识别
- 🤖 **可选 LLM 增强**: 填 `OPENAI_API_KEY` 走 GPT 详细分析; 不填走规则 fallback, **诊断字段一致**
- 📋 **结构化输出**: `summary / root_cause / evidence / confidence / fix_steps / related_service / risk_level`

## 不是什么

- ❌ 不是 AIOps 平台 (没日志聚合/告警/可视化大盘)
- ❌ 不是 Agent 平台 (没自动修复/loop)
- ❌ 不是通用 DevOps 工具 (没 CI/CD/IaC)
- ✅ **是 Docker/K8S 故障诊断的 AI 中间层** — 容器炸了, 告诉你为什么, 给你可执行的修复步骤

## 架构 (极简)

```
┌──────────────┐  heartbeat + fault  ┌──────────────┐
│   Worker(s)  │ ──────────────────► │    Master    │
│ (host agent) │                     │   (FastAPI)  │
└──────┬───────┘                     └──────┬───────┘
       │ docker.sock (ro)                   │ OpenAI (optional)
       │ 19 字段采集 + 6 类异常              │ fallback 规则
       ▼                                    ▼
  host docker daemon                     AI root cause
```

- **Master** (`master/`): FastAPI :8000 (host :8088 暴露), 收 worker 上报, 调诊断器, 返回结构化 JSON
- **Worker** (`worker/`): Python 循环 30s/次, docker SDK 扫容器, 检测 fault_class, 上报 master
- **可选 LLM**: 配 `OPENAI_API_KEY` 走 GPT-4o-mini, 否则走 20 类规则 fallback (字段一致)

## 跑起来

```bash
git clone ... && cd ai-runtime-doctor
cp .env.example .env       # 留空 OPENAI_API_KEY=用规则 fallback
docker compose up -d --build
```

## 验证

```bash
# Master 健康
curl localhost:8088/health

# Worker 列表
curl localhost:8088/api/v1/workers

# 注入故障 (5 类基础 + 1 类 OOM 可选)
./examples/faults/01-exit-1.sh
./examples/faults/02-missing-config.sh
./examples/faults/03-port-conflict.sh
./examples/faults/04-unhealthy.sh
./examples/faults/05-restart-loop.sh
./examples/faults/06-oom-demo.sh   # 可选

# 等 30s
curl localhost:8088/api/v1/reports | python3 -m json.tool

# 清理
./examples/faults/cleanup.sh
```

## 故障注入脚本

`examples/faults/` 提供 5+1 个开箱即用的故障注入脚本, 每个对应 fallback 诊断的一个具体分支。详见 [examples/faults/README.md](examples/faults/README.md)。

## Docker 采集字段 (19 个)

worker 通过 `docker inspect` 采集:

| 字段 | 类型 | 说明 |
|---|---|---|
| `container_id` | str | 12 位 short_id |
| `name` | str | 容器名 |
| `image` | str | 镜像 tag |
| `status` | str | running/exited/restarting/dead/... |
| `running` / `restarting` / `dead` | bool | 三态标志 |
| `exit_code` | int | docker exit code |
| `error` | str | docker 错误消息 (OOM 时是 "OOMKilled") |
| `oom_killed` | bool | OOM killer 标记 |
| `health_status` | str | healthy/unhealthy/starting/None |
| `health_logs` | list | 最近 3 次 health check 结果 |
| `restart_count` | int | 重启次数 |
| `started_at` / `finished_at` | str | ISO 时间 |
| `ports` | dict | 端口映射 |
| `networks` | dict | 加入的网络 + IP |
| `mounts` | list | 所有挂载点 |
| `binds` | list | bind mount (子集) |
| `env_keys` | list | 环境变量**键** (值不暴露) |
| `memory_limit` | int | memory cgroup 限制 (bytes, 0=无限) |
| `recent_logs` | str | 最近 200 行日志 (tail 截断) |

## 异常检测 (6 类)

| 类别 | 触发条件 |
|---|---|
| `exited` | status == 'exited' |
| `restarting` | status == 'restarting' |
| `unhealthy` | health_status == 'unhealthy' |
| `oom_killed` | oom_killed == true |
| `non_zero_exit` | exit_code not in (0, None) |
| `restart_loop` | restart_count >= 3 且 status in (restarting, exited) |
| `missing_logs_but_failed` | status in (exited, dead) 且 logs 为空 |

## Fallback 诊断 (20 类)

| 关键字 | 诊断 |
|---|---|
| `Address already in use` / `port is already allocated` | 端口冲突 |
| `Permission denied` | 权限拒绝 |
| `No such file or directory` | 文件缺失 (提取文件名) |
| `unable to open database file` / `database is locked` | 数据库文件不可写/被锁 |
| `command not found` / `not found in $PATH` | 命令未找到 |
| `ModuleNotFoundError` / `No module named` | Python 模块缺失 |
| `Connection refused` / `ECONNREFUSED` | 通用连接拒绝 (Node + Python) |
| MySQL + `Access denied` | MySQL 认证失败 |
| Postgres + `password authentication failed` | Postgres 认证失败 |
| Postgres + `database ... does not exist` | Postgres DB 名错 |
| Redis + `NOAUTH` | Redis 认证失败 |
| 通用 `authentication failed` | 认证失败 |
| `name resolution` / `name or service not known` / `try again` / `errno -3` | DNS 解析失败 |
| `out of memory` / `cannot allocate memory` / exit 137 | OOM (日志级) |
| mount denied/readonly | Volume 挂载问题 |
| `env_keys` 为空 | 环境变量缺失 |
| `exit_code=127` | 命令未找到 (启动级) |
| `exit_code=126` | 权限拒绝 (启动级) |
| `restart_count >= 3` | 重启循环 |
| `health_status=unhealthy` | 健康检查失败 |
| `oom_killed=true` | OOM (字段级) |
| 兜底 | 单纯 exited + 未知 exit_code |

## AI Prompt (V0.1)

master `diagnoser.py` 构造 prompt 包含:
- 容器基础状态 (19 字段摘要)
- `exit_code` / `oom_killed` / `health_status` / `health_logs`
- `recent_logs` (末 3000 字符)
- `ports` / `mounts` / `binds` / `networks` / `env_keys` / `memory_limit`
- `evidence.fault_classes` (worker 已检测类别)

LLM 输出强制 `response_format=json_object`, 字段:
```json
{
  "summary": "...",
  "root_cause": "...",
  "evidence": ["..."],
  "confidence": "LOW|MEDIUM|HIGH",
  "fix_steps": ["..."],
  "related_service": "postgres|redis|...|null",
  "risk_level": "LOW|MEDIUM|HIGH"
}
```

## V0.1 验收 (从 Hermes 实测)

| 验收项 | 结果 |
|---|---|
| `docker compose up` 启动 master+worker | ✅ |
| 注入 5 类实验室故障 | ✅ (exit-1/missing-config/port-conflict/unhealthy/restart-loop) |
| 每类故障生成不同诊断 | ✅ (22 个 fallback 规则分支独立) |
| `unhealthy` 必须被发现 | ✅ (health_status 字段 + health_logs) |
| 无 OpenAI Key fallback 也有用 | ✅ (22 类规则, 命中关键字给出修复步骤) |
| 6 类异常检测 | ✅ (exited/restarting/unhealthy/oom/non_zero_exit/restart_loop) |
| 19 字段采集 | ✅ (docker inspect 全字段) |
| SDK 不主推 | ✅ (移到 `examples/experimental/`, V0.2 Roadmap) |

### V0.1 真实业务故障验证 (15 case)

每个 case 的容器状态/env/挂载/日志都来自真实生产事故 (而非实验室 `alpine exit 1`)。**`cd examples/validation && python3 run_validation.py && python3 score.py` 可复现。**

| 指标 | 数值 | 门槛 | 状态 |
|---|---|---|---|
| **准确率** | **15/15 = 100%** | > 80% | ✅ |
| **幻觉率** | **0/15 = 0%** | < 5% | ✅ |
| **HIGH 信心校准** | 14/14 = 100% | n/a | ✅ |

15 case 覆盖: Redis 认证 / DNS 失败 / Postgres 端口错 / Postgres 认证 / 配置路径错 / Sqlite 不可写 / Nginx 端口冲突 / Python OOM / Node 命令找不到 / 健康检查 unhealthy / 反复重启 / 权限拒绝 / Postgres DB 名错 / Redis 降级模式 / Cron 容器秒退

详见 [`examples/validation/FINAL_REPORT.md`](examples/validation/FINAL_REPORT.md)。

## V0.2 Roadmap (不主推, 暂缓)

- [ ] SDK `@service` 装饰器真打通到 master (当前是占位符)
- [ ] 多 worker 部署
- [ ] 数据持久化 (sqlalchemy 已装, 没接)
- [ ] master-worker 鉴权
- [ ] 告警集成 (飞书/企微/邮件)
- [ ] Web UI

## License

MIT — see [LICENSE](LICENSE).
