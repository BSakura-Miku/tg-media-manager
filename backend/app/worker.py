"""Serial FIFO worker. OS releases the local database lease on process exit."""

import fcntl
import json
import os
import signal
import subprocess
import threading
from contextlib import contextmanager

from . import db, jobs


@contextmanager
def lease():
    with db.db_path().with_suffix(".worker.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def recover():
    """Only replay idempotent stages. Never replay a partially completed move."""
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for job in conn.execute("SELECT * FROM jobs WHERE status='running'").fetchall():
            plan = json.loads(job["plan_json"] or "[]")
            index = job["checkpoint"]
            phase = plan[index][0] if index < len(plan) else ""
            safe = phase.startswith("__") or phase in {
                "scan",
                "analyze-filenames",
                "refresh-state",
                "extract-frames",
                "face-scan",
                "vision-scan",
                "face-cluster",
                "face-cluster-report",
            }
            if job["cancel_requested"]:
                status = "cancelled"
            elif plan and (safe or index == len(plan)) and job["attempts"] < 3:
                status = "queued"
            else:
                status = "interrupted"
            conn.execute(
                """UPDATE jobs SET status=?, message=?,
                finished_at=CASE WHEN ?='queued' THEN NULL ELSE CURRENT_TIMESTAMP END WHERE id=?""",
                (status, f"worker restarted at step {index + 1}", status, job["id"]),
            )


def claim():
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone():
            return None
        job = conn.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
        if not job:
            return None
        conn.execute(
            """UPDATE jobs SET status='running',attempts=attempts+1,
                     heartbeat_at=CURRENT_TIMESTAMP,started_at=CURRENT_TIMESTAMP WHERE id=?""",
            (job["id"],),
        )
        return dict(job)


def run_next():
    try:
        with db.library_gate():
            return _execute_next()
    except db.LibraryBusy:
        return False


def _execute_next():
    job = claim()
    if not job:
        return False
    try:
        if not job["plan_json"]:
            raise ValueError("Legacy queued task; recreate after reviewing settings")
        jobs.run_job(job["id"], job["command"], json.loads(job["options_json"]))
    except Exception as exc:
        with db.connect() as conn:
            conn.execute(
                """UPDATE jobs SET status='failed',message=?,finished_at=CURRENT_TIMESTAMP
                         WHERE id=?""",
                (str(exc), job["id"]),
            )
    return True


def main():
    os.environ.setdefault("APP_DB", str(db.db_path()))
    db.init_db()
    with lease():
        recover()
        from .main import start_monitor_thread

        start_monitor_thread()
        stop = threading.Event()

        def shutdown(*_):
            stop.set()
            proc = jobs.active_process
            if proc is not None and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, shutdown)
        while not stop.is_set():
            if not run_next():
                stop.wait(0.75)


if __name__ == "__main__":
    main()
