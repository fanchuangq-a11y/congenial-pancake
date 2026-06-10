# Validation Suite — 15 Real Business Fault Cases

This directory contains the reproducibility suite for AI Runtime Doctor V0.1's
accuracy & hallucination claims.

## Quick start

```bash
# 1. Master + worker must be running on localhost:8088
docker compose up -d

# 2. Run the 15 cases
python3 run_validation.py

# 3. Score them
python3 score.py
```

## What's inside

| File | Purpose |
|---|---|
| `run_validation.py` | Builds 15 fault `report` payloads, posts each to `POST /api/v1/telemetry/fault`, captures the diagnosis. |
| `score.py` | Reads `validation_results.json`, scores each case against `expected_fault_class` + `expected_keywords`, prints a summary. |
| `validation_results.json` | Raw doctor output for all 15 cases (what `run_validation.py` wrote). |
| `validation_scored.json` | Per-case scoring detail (what `score.py` wrote). |
| `FINAL_REPORT.md` | Human-readable validation report. |

## What the 15 cases cover

These are **not** laboratory `alpine exit 1` style faults. They are
production-style container states, env vars, mounts and logs modelled
after real incidents:

| ID | Fault class | Scenario |
|---|---|---|
| R1 | redis_auth | Redis password wrong (env) |
| R2 | dns_resolution | Redis host DNS fails (Python musl errno format) |
| R3 | connection_refused | Postgres port 5433 wrong (Node ECONNREFUSED) |
| R4 | postgres_auth | Postgres password wrong |
| R5 | missing_file | Config path wrong (volume not mounted to expected path) |
| R6 | missing_file | Sqlite database unwritable (path/perm) |
| R7 | port_conflict | Nginx port 80 conflict |
| R8 | oom | Python data analysis OOM (exit 137, 1GB limit) |
| R9 | command_not_found | Node spawn npm ENOENT (exit 127) |
| R10 | healthcheck_failed | /healthz returns 500 (DB conn issue) |
| R11 | restart_loop | App restart-loops 5 times |
| R12 | permission_denied | bind mount perm wrong (USER=1000 vs root:root 700) |
| R13 | postgres_other | Postgres DB name typo |
| R14 | no_fault_or_redis_degraded | App runs in degraded cache mode (no real fault) |
| R15 | exited_clean_or_wrong_cmd | Cron container exits 0 but didn't run job (entrypoint = echo) |

## Scoring

A case is **CORRECT** if:
1. The doctor identifies the right fault class (one of the expected
   keywords from `EXPECTED_FAULT_TO_KEYWORDS` in `score.py` appears in
   the diagnosis summary or root_cause).
2. The diagnosis is not a hallucination (HIGH confidence with 0
   keyword hits = HALLUCINATION).
3. The diagnosis includes ≥ 2 `fix_steps` (actionable).

A case is **HALLUCINATION** if confidence is HIGH but zero expected
keywords are matched.

## V0.1 published result

```
✅ 准确率 (CORRECT + PARTIAL): 100.0%  [15/15]
✅ 严格准确率 (仅 CORRECT):    100.0%  [15/15]
⚠️  幻觉率 (HALLU / total):   0.0%  [0/15]
HIGH 信心校准: 14/14 = 100%
```

Reproducible on any host with `docker compose up` running.
