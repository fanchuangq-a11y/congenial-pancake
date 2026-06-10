from typing import Any, Dict
import requests


class MasterReporter:
    def __init__(self, master_url: str, worker_id: str):
        self.master_url = master_url.rstrip("/")
        self.worker_id = worker_id

    def register(self, hostname: str, runtime: str = "docker", capabilities=None, services=None):
        payload = {
            "worker_id": self.worker_id,
            "hostname": hostname,
            "runtime": runtime,
            "capabilities": capabilities or [],
            "services": services or [],
        }
        r = requests.post(f"{self.master_url}/api/v1/workers/register", json=payload, timeout=10)
        r.raise_for_status()
        return r.json()

    def heartbeat(self, status: str = "ONLINE", metrics: Dict[str, Any] | None = None):
        payload = {"worker_id": self.worker_id, "status": status, "metrics": metrics or {}}
        r = requests.post(f"{self.master_url}/api/v1/workers/heartbeat", json=payload, timeout=10)
        r.raise_for_status()
        return r.json()

    def report_fault(self, container: Dict[str, Any], logs: str, evidence=None, service_manifest=None):
        payload = {
            "worker_id": self.worker_id,
            "event_type": "container_fault",
            "container": container,
            "logs": logs,
            "evidence": evidence or {},
            "service_manifest": service_manifest or {},
        }
        r = requests.post(f"{self.master_url}/api/v1/telemetry/fault", json=payload, timeout=60)
        r.raise_for_status()
        return r.json()
