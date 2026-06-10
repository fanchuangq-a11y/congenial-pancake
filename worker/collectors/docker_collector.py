"""Docker collector: extract all diagnostic fields from docker inspect.

V0.1 contract (19 fields):
- container_id, name, image, status
- running, restarting, dead (三态标志)
- exit_code, error, oom_killed
- health_status, health_logs
- restart_count
- started_at, finished_at
- ports, networks, mounts, binds
- env_keys (注意: 只 keys 不 values, 避免泄漏)
- memory_limit
- recent_logs
"""
from typing import Any, Dict, List, Optional
import docker


class DockerCollector:
    def __init__(self):
        self.client = docker.from_env()

    def list_containers(self) -> List[Dict[str, Any]]:
        result = []
        for c in self.client.containers.list(all=True):
            result.append(self._inspect(c))
        return result

    def inspect_by_id(self, container_id_or_name: str) -> Dict[str, Any]:
        c = self.client.containers.get(container_id_or_name)
        return self._inspect(c)

    def _inspect(self, c) -> Dict[str, Any]:
        attrs = c.attrs or {}
        state = attrs.get("State", {}) or {}
        config = attrs.get("Config", {}) or {}
        host_cfg = attrs.get("HostConfig", {}) or {}
        net_settings = attrs.get("NetworkSettings", {}) or {}

        status = c.status  # running / exited / restarting / dead / paused / created

        # health
        health_obj = state.get("Health") or {}
        health_status = health_obj.get("Status")  # healthy / unhealthy / starting / None
        health_logs = []
        for entry in (health_obj.get("Log") or [])[-3:]:  # 最近 3 条
            health_logs.append({
                "start": entry.get("Start"),
                "end": entry.get("End"),
                "exit_code": entry.get("ExitCode"),
                "output": (entry.get("Output") or "")[:300],
            })

        # mounts / binds
        mounts_raw = attrs.get("Mounts") or []
        mounts = []
        binds = []
        for m in mounts_raw:
            mounts.append({
                "type": m.get("Type"),
                "source": m.get("Source"),
                "destination": m.get("Destination"),
                "mode": m.get("Mode"),
                "rw": m.get("RW"),
            })
            if m.get("Type") == "bind":
                binds.append({
                    "source": m.get("Source"),
                    "destination": m.get("Destination"),
                    "mode": m.get("Mode"),
                })

        # networks
        networks = {}
        nw_detail = net_settings.get("Networks") or {}
        for nw_name, nw in nw_detail.items():
            networks[nw_name] = {
                "ip": (nw or {}).get("IPAddress"),
                "gateway": (nw or {}).get("Gateway"),
            }

        # ports (published host:container)
        ports = net_settings.get("Ports") or {}

        # env keys (绝不暴露 values)
        env_keys = sorted(list((config.get("Env") or [])))

        return {
            "container_id": c.short_id,
            "name": c.name,
            "image": (c.image.tags or [c.image.short_id])[0],
            "status": status,
            "running": status == "running",
            "restarting": status == "restarting",
            "dead": status == "dead",
            "exit_code": state.get("ExitCode"),
            "error": state.get("Error"),
            "oom_killed": bool(state.get("OOMKilled", False)),
            "health_status": health_status,
            "health_logs": health_logs,
            "restart_count": attrs.get("RestartCount"),
            "started_at": state.get("StartedAt"),
            "finished_at": state.get("FinishedAt"),
            "ports": ports,
            "networks": networks,
            "mounts": mounts,
            "binds": binds,
            "env_keys": env_keys,
            "memory_limit": host_cfg.get("Memory") or 0,
        }

    def logs(self, container_id_or_name: str, tail: int = 200) -> str:
        try:
            container = self.client.containers.get(container_id_or_name)
            raw = container.logs(tail=tail, stderr=True, stdout=True, timestamps=False)
            return raw.decode("utf-8", errors="replace")
        except Exception as exc:
            return f"[logs_unavailable: {exc}]"
