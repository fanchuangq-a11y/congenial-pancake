from fastapi import FastAPI, HTTPException
from app.models.schemas import WorkerRegisterRequest, HeartbeatRequest, FaultReport, DiagnosisResponse
from app.db.memory_store import workers, reports, now_iso, new_id
from app.ai.diagnoser import diagnose

app = FastAPI(title="AI Runtime Doctor Master", version="0.1.0")


@app.get("/health")
def health():
    return {"status": "ok", "role": "master"}


@app.post("/api/v1/workers/register")
def register_worker(req: WorkerRegisterRequest):
    workers[req.worker_id] = {
        "worker_id": req.worker_id,
        "hostname": req.hostname,
        "runtime": req.runtime,
        "capabilities": req.capabilities,
        "services": req.services,
        "status": "ONLINE",
        "registered_at": now_iso(),
        "last_heartbeat": now_iso(),
    }
    return {"ok": True, "worker": workers[req.worker_id]}


@app.post("/api/v1/workers/heartbeat")
def heartbeat(req: HeartbeatRequest):
    if req.worker_id not in workers:
        raise HTTPException(status_code=404, detail="worker not registered")
    workers[req.worker_id]["status"] = req.status
    workers[req.worker_id]["metrics"] = req.metrics
    workers[req.worker_id]["last_heartbeat"] = now_iso()
    return {"ok": True}


@app.get("/api/v1/workers")
def list_workers():
    return {"workers": list(workers.values())}


@app.post("/api/v1/telemetry/fault", response_model=DiagnosisResponse)
async def report_fault(req: FaultReport):
    if req.worker_id not in workers:
        workers[req.worker_id] = {
            "worker_id": req.worker_id,
            "status": "UNKNOWN",
            "registered_at": now_iso(),
            "last_heartbeat": now_iso(),
        }

    report_id = new_id("diag")
    report = req.model_dump()
    report["report_id"] = report_id
    report["created_at"] = now_iso()

    diagnosis = await diagnose(report)
    report["diagnosis"] = diagnosis
    reports[report_id] = report

    return DiagnosisResponse(report_id=report_id, **diagnosis)


@app.get("/api/v1/reports")
def list_reports():
    return {"reports": list(reports.values())}


@app.get("/api/v1/reports/{report_id}")
def get_report(report_id: str):
    if report_id not in reports:
        raise HTTPException(status_code=404, detail="report not found")
    return reports[report_id]
