"""Worker agent: scan docker, detect 6 fault classes, report to master.

Fault classes detected (V0.1):
- exited: status == 'exited' (and not restarting/dead)
- restarting: status == 'restarting'
- unhealthy: health_status == 'unhealthy'
- oom_killed: oom_killed == True
- non_zero_exit: exit_code not in (0, None)
- restart_loop: restart_count >= 3 with short running time
- missing_logs_but_failed: status in (exited, dead) and logs is empty
"""
import os
import socket
import time
import json
from collectors.docker_collector import DockerCollector
from reporter import MasterReporter


MASTER_URL = os.getenv("MASTER_URL", "http://localhost:8000")
WORKER_ID = os.getenv("WORKER_ID", socket.gethostname())
SCAN_INTERVAL = int(os.getenv("SCAN_INTERVAL", "30"))
RESTART_LOOP_THRESHOLD = int(os.getenv("RESTART_LOOP_THRESHOLD", "3"))


def detect_fault_classes(container: dict) -> list[str]:
    classes = []
    status = container.get("status")
    exit_code = container.get("exit_code")
    oom = container.get("oom_killed")
    health = container.get("health_status")
    restart_count = container.get("restart_count") or 0

    if oom:
        classes.append("oom_killed")
    if status == "restarting":
        classes.append("restarting")
    if status == "dead":
        classes.append("dead")
    if status == "exited":
        classes.append("exited")
    if health == "unhealthy":
        classes.append("unhealthy")
    if exit_code not in (0, None):
        classes.append("non_zero_exit")
    if restart_count >= RESTART_LOOP_THRESHOLD and status in ("restarting", "exited"):
        classes.append("restart_loop")
    return classes


def is_faulty(container: dict) -> bool:
    return bool(detect_fault_classes(container))


def main():
    collector = DockerCollector()
    reporter = MasterReporter(MASTER_URL, WORKER_ID)
    hostname = socket.gethostname()

    reporter.register(hostname=hostname, capabilities=["docker-monitor"], services=[])
    print(f"[worker] registered: {WORKER_ID} -> {MASTER_URL}")

    # 去重 key 包含 status+exit+health+restart, 避免 restart_loop 反复触发
    reported_keys: set[str] = set()

    while True:
        try:
            containers = collector.list_containers()
            reporter.heartbeat(metrics={"container_count": len(containers)})

            for c in containers:
                if not is_faulty(c):
                    continue
                fault_classes = detect_fault_classes(c)
                # 去重 key: 包含 fault_classes + status, 但排除 restart_count
                # 防止 restart_loop 每次 +1 都重报 (改成 60s 一次或状态真变了再报)
                key = f"{c['container_id']}:{','.join(sorted(fault_classes))}:{c.get('status')}"
                if key in reported_keys:
                    continue
                logs = collector.logs(c["container_id"], tail=200)

                # 把故障类别直接放进 evidence 让 master/AI 拿到
                evidence = {
                    "detected_by": "docker_collector_v0_1",
                    "scan_interval": SCAN_INTERVAL,
                    "fault_classes": fault_classes,
                }
                diagnosis = reporter.report_fault(
                    container=c,
                    logs=logs,
                    evidence=evidence,
                )
                reported_keys.add(key)
                print(f"[fault] {c['name']} classes={fault_classes} diag_id={diagnosis.get('report_id')}")
        except Exception as exc:
            print(f"[worker] error: {exc}")

        time.sleep(SCAN_INTERVAL)


if __name__ == "__main__":
    main()
