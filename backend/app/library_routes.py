from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StrictBool

from .catalog import restore_media, soft_delete_media
from .db import connect, get_settings, rows_to_dicts
from .fulltext import enabled
from .jobs import create_job
from .sources import output_root

router = APIRouter()


class ForceRebuildRequest(BaseModel):
    confirm: StrictBool = False


@router.get("/api/library/status")
def library_status():
    root = output_root()
    settings = get_settings()
    identity = settings.get(f"library_id:{root}")
    try:
        mounted = root.is_dir() and (
            not identity or (root / "_MANIFESTS/.tgmm-library").read_text().strip() == identity
        )
    except OSError:
        mounted = False
    with connect() as conn:
        counts = conn.execute(
            """SELECT COUNT(*) AS total, COUNT(missing_since) AS missing,
            COUNT(CASE WHEN risk_state='review' THEN 1 END) AS review,
            COUNT(CASE WHEN risk_state='deleted' THEN 1 END) AS deleted
            FROM media_items WHERE root=?""",
            (str(root),),
        ).fetchone()
        history = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='file_moves'").fetchone():
            history = rows_to_dicts(
                conn.execute(
                    """SELECT batch,kind,state,COUNT(*) AS count,MAX(created_at) AS stamp
                FROM file_moves WHERE library=? GROUP BY batch,kind,state ORDER BY MAX(id) DESC LIMIT 40""",
                    (str(root.resolve()),),
                )
            )
        queued = conn.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[0]
        return {
            **dict(counts),
            "mounted": bool(mounted),
            "verified": bool(identity and mounted),
            "history": history,
            "backup": settings.get("snapshot_day"),
            "fulltext": enabled(conn),
            "queued": queued,
        }


@router.post("/api/library/force-rebuild", status_code=202)
def api_force_rebuild(req: ForceRebuildRequest) -> dict:
    if not req.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation required to force rebuild metadata index")
    try:
        job_id = create_job("index-metadata", options={"allow_shrink": True})
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "queued": True, "id": job_id, "command": "index-metadata", "allow_shrink": True}


@router.get("/api/recycle-bin")
def recycle_bin():
    with connect() as conn:
        rows = conn.execute(
            """SELECT id,filename,updated_at FROM media_items
            WHERE root=? AND risk_state='deleted' ORDER BY updated_at DESC""",
            (str(output_root()),),
        ).fetchall()
        verified = set()
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='file_moves'").fetchone():
            verified = {
                r[0] for r in conn.execute("SELECT media_id FROM file_moves WHERE kind='delete' AND state='done'")
            }
    return [{**dict(row), "restorable": row["id"] in verified} for row in rows]


@router.post("/api/media/{media_id}/restore")
def api_restore_media(media_id: int):
    try:
        return restore_media(media_id)
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/api/media/{media_id}")
def api_media_delete(media_id: int, exact_group: int | None = None) -> dict:
    try:
        return soft_delete_media(media_id, exact_group=exact_group)
    except KeyError:
        raise HTTPException(status_code=404, detail="Media not found")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc
