from __future__ import annotations

import json
import threading
import time
import urllib.parse
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from .db import connect
from .details import tag_graph
from .diagnostics import DIAGNOSTICS_BUCKETS, diagnostics_bucket_media, media_index_diagnostics
from .sources import output_root, read_csv

router = APIRouter()

_TAG_GRAPH_CACHE: dict[str, object] = {"expires": 0.0, "key": None, "data": None}
_TAG_GRAPH_LOCK = threading.Lock()


class SavedSearchRequest(BaseModel):
    name: str
    filters: dict = {}


def safe_actor_name(name: str) -> str:
    cleaned = name.replace("/", "_").replace("\\", "_").replace(":", "_").strip(" ._-")
    if not cleaned or cleaned in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid actor name")
    return cleaned[:80]


def actor_counts(actor_dir: Path) -> tuple[int, int]:
    photos = sum(1 for path in (actor_dir / "Photos").rglob("*") if path.is_file()) if (actor_dir / "Photos").exists() else 0
    videos = sum(1 for path in (actor_dir / "Videos").rglob("*") if path.is_file()) if (actor_dir / "Videos").exists() else 0
    return photos, videos


def actor_has_thumbnail(root: Path, actor: str, *, photos_hint: int | None = None) -> bool:
    cache = root / "_MANIFESTS" / "author_thumbs" / f"{actor}.jpg"
    if cache.exists():
        return True
    if photos_hint is not None:
        return photos_hint > 0
    actor_dir = root / "Actors" / actor
    photo_exts = {".jpg", ".jpeg", ".png", ".webp"}
    if (actor_dir / "Photos").exists() and any(
        path.is_file() and path.suffix.lower() in photo_exts for path in (actor_dir / "Photos").rglob("*")
    ):
        return True
    return False


@router.get("/api/diagnostics")
def api_diagnostics(refresh: bool = Query(False)) -> dict:
    return media_index_diagnostics(output_root(), bypass_cache=refresh)


@router.get("/api/diagnostics/bucket/{bucket}")
def api_diagnostics_bucket(
    bucket: str,
    limit: int = Query(80, ge=1, le=300),
    offset: int = Query(0, ge=0),
) -> dict:
    if bucket not in DIAGNOSTICS_BUCKETS:
        raise HTTPException(status_code=400, detail=f"Unknown diagnostics bucket: {bucket}")
    return diagnostics_bucket_media(bucket, output_root(), limit=limit, offset=offset)


@router.get("/api/saved-searches")
def api_saved_searches() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, name, filters_json, created_at, updated_at
            FROM saved_searches
            ORDER BY updated_at DESC, id DESC
            LIMIT 100
            """
        ).fetchall()
    searches = []
    for row in rows:
        item = dict(row)
        try:
            item["filters"] = json.loads(item.pop("filters_json") or "{}")
        except json.JSONDecodeError:
            item["filters"] = {}
        searches.append(item)
    return searches


@router.post("/api/saved-searches")
def api_save_search(req: SavedSearchRequest) -> dict:
    name = req.name.strip()[:80]
    if not name:
        raise HTTPException(status_code=400, detail="Saved search needs a name")
    allowed = {
        "q",
        "media_type",
        "tag",
        "author",
        "face_group",
        "favorite",
        "has_subtitles",
        "min_duration",
        "max_duration",
        "resolution",
        "semantic",
    }
    filters = {key: value for key, value in (req.filters or {}).items() if key in allowed and value not in (None, "")}
    with connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO saved_searches (name, filters_json, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            """,
            (name, json.dumps(filters, ensure_ascii=False, sort_keys=True)),
        )
        row = conn.execute(
            "SELECT id, name, filters_json, created_at, updated_at FROM saved_searches WHERE id=?",
            (cursor.lastrowid,),
        ).fetchone()
    item = dict(row)
    item["filters"] = json.loads(item.pop("filters_json") or "{}")
    return item


@router.delete("/api/saved-searches/{search_id}")
def api_delete_saved_search(search_id: int) -> dict:
    with connect() as conn:
        conn.execute("DELETE FROM saved_searches WHERE id=?", (search_id,))
    return {"ok": True, "id": search_id}


@router.get("/api/tags/graph")
def api_tag_graph(
    limit_nodes: int = Query(80, ge=5, le=180),
    limit_edges: int = Query(180, ge=0, le=500),
    min_edge: int = Query(2, ge=1, le=50),
) -> dict:
    key = (str(output_root()), limit_nodes, limit_edges, min_edge)
    now = time.time()
    with _TAG_GRAPH_LOCK:
        if _TAG_GRAPH_CACHE.get("key") == key and float(_TAG_GRAPH_CACHE.get("expires") or 0) > now:
            return dict(_TAG_GRAPH_CACHE.get("data") or {})
    data = tag_graph(limit_nodes=limit_nodes, limit_edges=limit_edges, min_edge=min_edge)
    with _TAG_GRAPH_LOCK:
        _TAG_GRAPH_CACHE["key"] = key
        _TAG_GRAPH_CACHE["data"] = data
        _TAG_GRAPH_CACHE["expires"] = time.time() + 120
    return data


@router.get("/api/face-author-suggestions")
def api_face_author_suggestions(limit: int = Query(300, ge=1, le=1000)) -> list[dict]:
    root = output_root()
    rows = read_csv(root / "_MANIFESTS" / "face_author_suggestions.csv")
    named = {r.get("face_group") for r in read_csv(root / "_MANIFESTS" / "face_aliases.csv") if r.get("actor_name")}
    return [r for r in rows if r.get("face_group") not in named][:limit]


@router.get("/api/authors")
def api_authors() -> list[dict]:
    root = output_root()
    aliases = read_csv(root / "_MANIFESTS" / "face_aliases.csv")
    face_counts: dict[str, int] = {}
    for row in aliases:
        actor = row.get("actor_name", "")
        if actor:
            face_counts[actor] = face_counts.get(actor, 0) + 1
    rows: list[dict] = []
    with connect() as conn:
        root_has_indexed_media = bool(
            conn.execute(
                "SELECT 1 FROM media_items WHERE root=? LIMIT 1",
                (str(root),),
            ).fetchone()
        )
        if root_has_indexed_media:
            db_rows = conn.execute(
                """
                SELECT
                    author,
                    SUM(CASE WHEN media_type='photo' THEN 1 ELSE 0 END) AS photos,
                    SUM(CASE WHEN media_type='video' THEN 1 ELSE 0 END) AS videos,
                    COUNT(*) AS files
                FROM media_items
                WHERE root=? AND missing_since IS NULL AND risk_state='normal' AND author != ''
                GROUP BY author
                ORDER BY files DESC, author ASC
                LIMIT 1000
                """,
                (str(root),),
            ).fetchall()
            for row in db_rows:
                name = str(row["author"] or "")
                photos = int(row["photos"] or 0)
                videos = int(row["videos"] or 0)
                total = int(row["files"] or (photos + videos))
                if total == 0 or not name:
                    continue
                rows.append({
                    "name": name,
                    "photos": photos,
                    "videos": videos,
                    "files": total,
                    "face_groups": face_counts.get(name, 0),
                    "has_thumbnail": actor_has_thumbnail(root, name, photos_hint=photos),
                    "thumbnail_url": f"/api/authors/{urllib.parse.quote(name, safe='')}/thumbnail",
                })
            return rows
    # Fallback only when DB has zero rows for active root (fresh/unindexed mount).
    actors_root = root / "Actors"
    if actors_root.exists():
        for actor_dir in sorted([path for path in actors_root.iterdir() if path.is_dir()], key=lambda path: path.name.lower()):
            photos, videos = actor_counts(actor_dir)
            total = photos + videos
            if total == 0:
                continue
            rows.append({
                "name": actor_dir.name,
                "photos": photos,
                "videos": videos,
                "files": total,
                "face_groups": face_counts.get(actor_dir.name, 0),
                "has_thumbnail": actor_has_thumbnail(root, actor_dir.name, photos_hint=photos),
                "thumbnail_url": f"/api/authors/{urllib.parse.quote(actor_dir.name, safe='')}/thumbnail",
            })
    rows.sort(key=lambda row: (-int(row["files"]), row["name"]))
    return rows[:1000]
