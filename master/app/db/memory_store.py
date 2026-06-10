from datetime import datetime, timezone
from typing import Dict, Any
from uuid import uuid4

workers: Dict[str, Dict[str, Any]] = {}
reports: Dict[str, Dict[str, Any]] = {}

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"
