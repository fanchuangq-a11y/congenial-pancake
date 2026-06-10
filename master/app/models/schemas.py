"""Pydantic schemas for master API."""
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class WorkerRegisterRequest(BaseModel):
    worker_id: str
    hostname: str
    runtime: str = "docker"
    capabilities: List[str] = []
    services: List[str] = []


class HeartbeatRequest(BaseModel):
    worker_id: str
    status: str = "ONLINE"
    metrics: Dict[str, Any] = {}


class FaultReport(BaseModel):
    worker_id: str
    event_type: str = "container_fault"
    container: Dict[str, Any]
    logs: str = ""
    evidence: Dict[str, Any] = {}
    service_manifest: Dict[str, Any] = {}


class DiagnosisResponse(BaseModel):
    report_id: str
    summary: str
    root_cause: str
    evidence: List[str]
    confidence: str = Field(default="MEDIUM")  # LOW/MEDIUM/HIGH
    fix_steps: List[str]
    related_service: Optional[str] = None
    risk_level: str = "MEDIUM"  # LOW/MEDIUM/HIGH
