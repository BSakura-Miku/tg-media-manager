from fastapi import APIRouter, HTTPException, Query

from .db import connect, rows_to_dicts
from .jobs import JOB_STATUSES, request_job_cancel

router = APIRouter()

JOB_SUMMARY_COLUMNS = """
    id, command, status, progress, message, created_at, started_at, finished_at,
    stage, current_item, processed, total, success_count, failed_count,
    skipped_count, cancel_requested, heartbeat_at, checkpoint, attempts
"""


@router.get("/api/jobs")
def api_jobs(limit: int = Query(120, ge=1, le=300), status: str = Query("", max_length=40)) -> list[dict]:
    with connect() as conn:
        if status in JOB_STATUSES:
            rows = conn.execute(
                f"SELECT {JOB_SUMMARY_COLUMNS} FROM jobs WHERE status=? ORDER BY id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {JOB_SUMMARY_COLUMNS} FROM jobs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    return rows_to_dicts(rows)


@router.get("/api/jobs/{job_id}")
def api_job(job_id: int) -> dict:
    with connect() as conn:
        row = conn.execute(f"SELECT {JOB_SUMMARY_COLUMNS} FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return dict(row)


@router.get("/api/jobs/{job_id}/log")
def api_job_log(job_id: int) -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, command, status, stdout, stderr, message FROM jobs WHERE id=?", (job_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")
    data = dict(row)
    return {
        "id": data["id"],
        "command": data["command"],
        "status": data["status"],
        "message": data["message"],
        "stdout": data["stdout"],
        "stderr": data["stderr"],
    }


@router.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: int) -> dict:
    try:
        request_job_cancel(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "id": job_id}


@router.get("/api/logs")
def api_logs(limit: int = Query(20, ge=1, le=100)) -> dict:
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {JOB_SUMMARY_COLUMNS} FROM jobs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"jobs": rows_to_dicts(rows)}
