# examples/faults/

5 类典型 Docker 故障注入脚本, 每个脚本跑后会创建一个故障容器, 供 ai-runtime-doctor worker 扫描诊断。

## 用法

```bash
# 注入单个故障
./01-exit-1.sh
./02-missing-config.sh
./03-port-conflict.sh
./04-unhealthy.sh
./05-restart-loop.sh
./06-oom-demo.sh        # 可选, 需要先 docker pull python:3.11-alpine

# 等 30s (worker 扫描周期), 查 master 报告
curl -fsS http://localhost:8088/api/v1/reports | python3 -m json.tool

# 一键清理
./cleanup.sh
```

## 期望诊断 (V0.1 fallback)

| 脚本 | 故障 | 期望命中的 fallback 规则 |
|---|---|---|
| 01-exit-1 | 启动 exit 1 | "ExitCode=1, 日志无关键字" → 兜底分支, 给出人工排查步骤 |
| 02-missing-config | cat 不存在文件 | "No such file or directory" 关键字 + 文件名提取 |
| 03-port-conflict | 端口已被占 | "Address already in use" 关键字 + 端口列表 |
| 04-unhealthy | 健康检查 fail | health_status=unhealthy 字段直接命中 |
| 05-restart-loop | 反复重启 | restart_count >= 3 + restart_loop 类命中 |
| 06-oom-demo | OOM Killed | oom_killed=true 字段直接命中 |

**V0.1 验收**: 每个故障的诊断文字**不能相同**, 6 个故障应得 6 份不同 root_cause。
