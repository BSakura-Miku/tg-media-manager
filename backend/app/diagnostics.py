from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .db import connect, init_db
from .sources import output_root, read_csv
from .speech import timed_transcript_segments


def percent(part: int | float, total: int | float) -> int:
    if not total:
        return 0
    return int(round(max(0, min(100, float(part) / float(total) * 100))))


def media_index_diagnostics(root: Path | None = None) -> dict:
    init_db()
    root = root or output_root()
    with connect() as conn:
        totals = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN media_type='video' THEN 1 ELSE 0 END) AS videos,
                SUM(CASE WHEN media_type='photo' THEN 1 ELSE 0 END) AS photos,
                SUM(CASE WHEN media_type NOT IN ('video', 'photo') THEN 1 ELSE 0 END) AS other,
                SUM(CASE WHEN width IS NOT NULL AND height IS NOT NULL THEN 1 ELSE 0 END) AS with_dimensions,
                SUM(CASE WHEN resolution != '' THEN 1 ELSE 0 END) AS with_resolution,
                SUM(CASE WHEN media_type='video' AND duration IS NOT NULL AND duration > 0 THEN 1 ELSE 0 END) AS videos_with_duration
            FROM media_items
            WHERE root=? AND missing_since IS NULL AND risk_state='normal'
            """,
            (str(root),),
        ).fetchone()
        tagged = conn.execute(
            """
            SELECT COUNT(DISTINCT t.media_id) AS count
            FROM media_tags t
            JOIN media_items m ON m.id=t.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
            """,
            (str(root),),
        ).fetchone()["count"]
        transcripts = conn.execute(
            """
            SELECT COUNT(DISTINCT tr.media_id) AS count
            FROM media_transcripts tr
            JOIN media_items m ON m.id=tr.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
            """,
            (str(root),),
        ).fetchone()["count"]
        timed_transcripts = 0
        for row in conn.execute(
            """
            SELECT tr.segments_json
            FROM media_transcripts tr
            JOIN media_items m ON m.id=tr.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
            """,
            (str(root),),
        ):
            try:
                segments = json.loads(row["segments_json"] or "[]")
            except Exception:
                segments = []
            if timed_transcript_segments(segments):
                timed_transcripts += 1
        faces = conn.execute(
            """
            SELECT COUNT(DISTINCT t.media_id) AS count
            FROM media_tags t
            JOIN media_items m ON m.id=t.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal' AND (t.category='face_group' OR t.tag LIKE 'FaceGroup_%') AND t.state != 'rejected'
            """,
            (str(root),),
        ).fetchone()["count"]
        vision_labels = conn.execute(
            """
            SELECT COUNT(DISTINCT t.media_id) AS count
            FROM media_tags t
            JOIN media_items m ON m.id=t.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal' AND (
                t.source IN ('vision', 'openclip', 'calibrated-vision')
                OR t.category IN ('scene_environment', 'clothing_style', 'shooting_method', 'content_type', 'vision')
            )
            """,
            (str(root),),
        ).fetchone()["count"]
        embeddings = conn.execute(
            """
            SELECT e.kind, COUNT(DISTINCT e.media_id) AS count
            FROM media_embeddings e
            JOIN media_items m ON m.id=e.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
            GROUP BY e.kind
            """,
            (str(root),),
        ).fetchall()
        transcription_states = conn.execute(
            """
            SELECT ts.status, COUNT(*) AS count
            FROM media_transcription_state ts
            JOIN media_items m ON m.id=ts.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
            GROUP BY ts.status
            """,
            (str(root),),
        ).fetchall()
        failed_jobs = conn.execute(
            """
            SELECT id, command, status, message, stage, failed_count, finished_at, stderr
            FROM jobs
            WHERE status='failed'
            ORDER BY id DESC
            LIMIT 8
            """
        ).fetchall()
        meta_rows = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN probe_status IN ('ok', 'partial') THEN 1 ELSE 0 END) AS ok,
                SUM(CASE WHEN probe_status='failed' THEN 1 ELSE 0 END) AS failed
            FROM media_metadata mm
            JOIN media_items m ON m.id=mm.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
            """,
            (str(root),),
        ).fetchone()
    total = int(totals["total"] or 0)
    videos = int(totals["videos"] or 0)
    thumbs_dir = root / "_MANIFESTS" / "media_thumbs_v8"
    thumb_count = sum(1 for _ in thumbs_dir.rglob("*.jpg")) if thumbs_dir.exists() else 0
    subtitles = root / "_MANIFESTS" / "subtitles"
    subtitle_count = sum(1 for _ in subtitles.rglob("*.vtt")) if subtitles.exists() else 0
    face_group_rows = len(read_csv(root / "_MANIFESTS" / "face_groups.csv"))
    try:
        from .thumbnail_tools import thumbnail_health_summary

        thumb_health = thumbnail_health_summary(root, sample_limit=300)
    except Exception as exc:
        thumb_health = {
            "error": str(exc),
            "sample_checked": 0,
            "sample_healthy": 0,
            "sample_unhealthy": 0,
            "sample_missing": 0,
        }
    try:
        from .model_manager import model_catalog

        catalog = model_catalog()
        missing_models = [
            {
                "id": model.get("id"),
                "name": model.get("name"),
                "category": model.get("category"),
                "recommended": bool(model.get("recommended")),
                "status": model.get("status"),
            }
            for model in catalog.get("models", [])
            if model.get("status") != "ready"
        ]
    except Exception as exc:
        missing_models = [
            {
                "id": "model_catalog",
                "name": "Model catalog",
                "category": "system",
                "status": "error",
                "error": str(exc),
            }
        ]
    embedding_counts = {str(row["kind"]): int(row["count"] or 0) for row in embeddings}
    transcription_state_counts = {str(row["status"]): int(row["count"] or 0) for row in transcription_states}
    coverage = [
        {
            "id": "dimensions",
            "label": "Dimensions",
            "ready": int(totals["with_dimensions"] or 0),
            "total": total,
            "percent": percent(totals["with_dimensions"] or 0, total),
            "action": "metadata-backfill",
        },
        {
            "id": "duration",
            "label": "Video duration",
            "ready": int(totals["videos_with_duration"] or 0),
            "total": videos,
            "percent": percent(totals["videos_with_duration"] or 0, videos),
            "action": "metadata-backfill",
        },
        {
            "id": "resolution",
            "label": "Resolution",
            "ready": int(totals["with_resolution"] or 0),
            "total": total,
            "percent": percent(totals["with_resolution"] or 0, total),
            "action": "metadata-backfill",
        },
        {
            "id": "tags",
            "label": "Tagged media",
            "ready": int(tagged or 0),
            "total": total,
            "percent": percent(tagged or 0, total),
            "action": "index-vision",
        },
        {
            "id": "transcripts",
            "label": "Video transcripts",
            "ready": int(transcripts or 0),
            "total": videos,
            "percent": percent(transcripts or 0, videos),
            "action": "transcribe",
        },
        {
            "id": "thumbnails",
            "label": "Thumbnails",
            "ready": int(thumb_count),
            "total": total,
            "percent": percent(thumb_count, total),
            "action": "repair-thumbnails",
        },
        {
            "id": "timed_subtitles",
            "label": "Timed subtitles",
            "ready": int(timed_transcripts or 0),
            "total": videos,
            "percent": percent(timed_transcripts or 0, videos),
            "action": "transcribe",
        },
        {
            "id": "vision_labels",
            "label": "Vision labels",
            "ready": int(vision_labels or 0),
            "total": total,
            "percent": percent(vision_labels or 0, total),
            "action": "index-vision",
        },
        {
            "id": "text_vectors",
            "label": "Text vectors",
            "ready": int(embedding_counts.get("text", 0) or embedding_counts.get("bge_text", 0)),
            "total": total,
            "percent": percent(embedding_counts.get("text", 0) or embedding_counts.get("bge_text", 0), total),
            "action": "index-semantic-text",
        },
        {
            "id": "bge_text_vectors",
            "label": "BGE text vectors",
            "ready": int(embedding_counts.get("bge_text", 0)),
            "total": total,
            "percent": percent(embedding_counts.get("bge_text", 0), total),
            "action": "index-semantic-text",
        },
        {
            "id": "subtitle_vectors",
            "label": "Subtitle vectors",
            "ready": int(embedding_counts.get("subtitle", 0)),
            "total": videos,
            "percent": percent(embedding_counts.get("subtitle", 0), videos),
            "action": "index-semantic-text",
        },
        {
            "id": "tag_vectors",
            "label": "Tag vectors",
            "ready": int(embedding_counts.get("tag", 0)),
            "total": total,
            "percent": percent(embedding_counts.get("tag", 0), total),
            "action": "index-semantic-text",
        },
        {
            "id": "image_vectors",
            "label": "Image vectors",
            "ready": int(embedding_counts.get("image", 0)),
            "total": total,
            "percent": percent(embedding_counts.get("image", 0), total),
            "action": "index-semantic-vision",
        },
        {
            "id": "clip_image_vectors",
            "label": "OpenCLIP image vectors",
            "ready": int(embedding_counts.get("clip_image", 0)),
            "total": total,
            "percent": percent(embedding_counts.get("clip_image", 0), total),
            "action": "index-semantic-vision",
        },
    ]
    recommendations = []
    for item in coverage:
        if item["total"] and item["percent"] < 90:
            recommendations.append(
                {
                    "level": "warning" if item["percent"] >= 50 else "error",
                    "title": f"{item['label']} coverage is {item['percent']}%",
                    "detail": f"{item['ready']}/{item['total']} indexed. Run {item['action']} to fill missing data.",
                    "command": item["action"],
                }
            )
    transcription_failures = transcription_state_counts.get("retry", 0) + transcription_state_counts.get(
        "permanent_failure", 0
    )
    if transcription_failures:
        recommendations.append(
            {
                "level": "warning",
                "title": f"{transcription_failures} transcription item(s) need attention",
                "detail": (
                    f"{transcription_state_counts.get('retry', 0)} deferred for retry; "
                    f"{transcription_state_counts.get('permanent_failure', 0)} marked permanent."
                ),
                "command": "transcribe",
            }
        )
    return {
        "root": str(root),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "media": {
            "total": total,
            "videos": videos,
            "photos": int(totals["photos"] or 0),
            "other": int(totals["other"] or 0),
            "faces": int(faces or 0),
            "face_group_rows": int(face_group_rows),
            "metadata_rows": int(meta_rows["total"] or 0),
            "metadata_ok": int(meta_rows["ok"] or 0),
            "metadata_failed": int(meta_rows["failed"] or 0),
            "timed_transcripts": int(timed_transcripts or 0),
            "subtitle_files": int(subtitle_count),
            "vision_labels": int(vision_labels or 0),
            "transcription_states": transcription_state_counts,
        },
        "models": {
            "missing": missing_models,
            "missing_recommended": [item for item in missing_models if item.get("recommended")],
        },
        "embeddings": embedding_counts,
        "recent_failed_jobs": [dict(row) for row in failed_jobs],
        "privacy": {
            "local_only": True,
            "media_root": str(root),
            "database_path": os.environ.get("APP_DB", "/data/tg_media_manager.sqlite3"),
            "model_root": os.environ.get("MODEL_ROOT", "/models"),
            "remote_models_enabled": False,
            "model_downloads_enabled": True,
        },
        "thumbnail_health": thumb_health,
        "coverage": coverage,
        "recommendations": recommendations,
    }
