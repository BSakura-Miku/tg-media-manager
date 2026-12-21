from __future__ import annotations

import json
import math
import os
import struct
from collections import defaultdict
from pathlib import Path

from .db import connect, init_db
from .sources import (
    CancelCheck,
    ProgressCallback,
    category_for_tag,
    output_root,
    read_csv,
)
from .vectors import pack_vector


def import_vision_outputs(
    root: Path | None = None, progress: ProgressCallback | None = None, cancel_check: CancelCheck | None = None
) -> dict:
    init_db()
    root = root or output_root()
    manifests = root / "_MANIFESTS"
    labels = read_csv(manifests / "vision_labels.csv")
    frames = read_csv(manifests / "frame_index.csv")
    face_groups = read_csv(manifests / "face_groups.csv")
    label_by_path = {row.get("media_path", ""): row for row in labels if row.get("media_path")}
    imported_tags = 0
    face_group_tags = 0
    desired_face_tags: set[tuple[int, str]] = set()
    timeline_segments = 0
    with connect() as conn:
        media_rows = conn.execute(
            "SELECT id, path, relative_path, media_type FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal'",
            (str(root),),
        ).fetchall()
    media_by_path: dict[str, dict] = {}
    for row in media_rows:
        item = {"id": int(row["id"]), "media_type": row["media_type"]}
        for key in (str(row["relative_path"] or ""), str(row["path"] or "")):
            if key:
                media_by_path[key] = item
                media_by_path[key.replace("\\", "/")] = item
    total = len(labels) + len(frames) + len(face_groups)
    done = 0
    if progress:
        progress("index-vision", 0, total, "_MANIFESTS/vision_labels.csv")
    batch_size = 500
    for batch_start in range(0, len(labels), batch_size):
        if cancel_check and cancel_check():
            return {"vision_tags": imported_tags, "timeline_segments": timeline_segments, "cancelled": True}
        batch = labels[batch_start : batch_start + batch_size]
        with connect() as conn:
            for row in batch:
                media_path = row.get("media_path", "")
                label = row.get("category", "")
                if not media_path or not label:
                    continue
                media = media_by_path.get(media_path)
                if media is None:
                    continue
                try:
                    confidence = float(row.get("score") or 0)
                except Exception:
                    confidence = 0.0
                state = "confirmed" if confidence >= 0.70 else "pending"
                conn.execute(
                    """
                    INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
                    VALUES (?, ?, ?, ?, 'vision', ?)
                    """,
                    (media["id"], label, category_for_tag(label), confidence, state),
                )
                imported_tags += 1
        done += len(batch)
        if progress:
            progress("index-vision", done, total, "_MANIFESTS/vision_labels.csv")
    for batch_start in range(0, len(face_groups), batch_size):
        if cancel_check and cancel_check():
            return {
                "vision_tags": imported_tags,
                "face_group_tags": face_group_tags,
                "timeline_segments": timeline_segments,
                "cancelled": True,
            }
        batch = face_groups[batch_start : batch_start + batch_size]
        with connect() as conn:
            for row in batch:
                group = str(row.get("face_group") or "").strip()
                media_path = str(row.get("media_path") or "").strip()
                if not group or not media_path:
                    continue
                media = media_by_path.get(media_path) or media_by_path.get(media_path.replace("\\", "/"))
                if media is None and Path(media_path).is_absolute():
                    try:
                        media = media_by_path.get(str(Path(media_path).relative_to(root)))
                    except ValueError:
                        media = None
                if media is None:
                    continue
                try:
                    confidence = float(row.get("det_score") or 1.0)
                except (TypeError, ValueError):
                    confidence = 1.0
                conn.execute(
                    """
                    INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
                    VALUES (?, ?, 'face_group', ?, 'face-cluster', 'confirmed')
                    """,
                    (media["id"], group, max(0.0, min(1.0, confidence))),
                )
                desired_face_tags.add((int(media["id"]), group))
        done += len(batch)
        if progress:
            progress("index-vision", done, total, "_MANIFESTS/face_groups.csv")
    face_group_tags = len(desired_face_tags)
    for batch_start in range(0, len(frames), batch_size):
        if cancel_check and cancel_check():
            return {
                "vision_tags": imported_tags,
                "face_group_tags": face_group_tags,
                "timeline_segments": timeline_segments,
                "cancelled": True,
            }
        batch = frames[batch_start : batch_start + batch_size]
        with connect() as conn:
            for row in batch:
                media_path = row.get("media_path", "")
                media = media_by_path.get(media_path)
                if media is None:
                    continue
                media_id = int(media["id"])
                conn.execute(
                    "DELETE FROM media_timeline_segments WHERE media_id=? AND source='keyframe'", (media_id,)
                )
                frame_paths = [item for item in (row.get("frames") or "").split("|") if item]
                if not frame_paths:
                    continue
                label_row = label_by_path.get(media_path, {})
                label = label_row.get("category") or "关键帧"
                try:
                    confidence = float(label_row.get("score") or 0)
                except Exception:
                    confidence = 0.0
                if media["media_type"] == "video":
                    raw_times = [item for item in (row.get("frame_times") or "").split("|") if item]
                    for idx, frame in enumerate(frame_paths):
                        try:
                            start = float(raw_times[idx]) if idx < len(raw_times) else float(idx * 7)
                        except Exception:
                            start = float(idx * 7)
                        try:
                            next_start = float(raw_times[idx + 1]) if idx + 1 < len(raw_times) else start + 7
                        except Exception:
                            next_start = start + 7
                        end = max(start + 1, next_start)
                        conn.execute(
                            """
                            INSERT INTO media_timeline_segments (media_id, start_seconds, end_seconds, label, confidence, source, representative_frame)
                            VALUES (?, ?, ?, ?, ?, 'keyframe', ?)
                            """,
                            (media_id, start, end, label, confidence, frame),
                        )
                        timeline_segments += 1
        done += len(batch)
        if progress:
            current = batch[-1].get("media_path", "") if batch else "_MANIFESTS/frame_index.csv"
            progress("index-vision", done, total, current)
    with connect() as conn:
        conn.execute(
            "CREATE TEMP TABLE IF NOT EXISTS desired_face_tags (media_id INTEGER, tag TEXT, PRIMARY KEY(media_id, tag))"
        )
        conn.execute("DELETE FROM desired_face_tags")
        conn.executemany("INSERT OR IGNORE INTO desired_face_tags(media_id, tag) VALUES (?, ?)", desired_face_tags)
        conn.execute(
            """
            DELETE FROM media_tags
            WHERE source='face-cluster'
              AND media_id IN (SELECT id FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal')
              AND NOT EXISTS (
                  SELECT 1 FROM desired_face_tags wanted
                  WHERE wanted.media_id=media_tags.media_id AND wanted.tag=media_tags.tag
              )
            """,
            (str(root),),
        )
        conn.execute(
            "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
            (
                "import_vision_outputs",
                f"vision_tags={imported_tags} face_group_tags={face_group_tags} timeline_segments={timeline_segments} root={root}",
            ),
        )
    if progress:
        progress("index-vision", total, total, "_MANIFESTS/frame_index.csv")
    return {
        "vision_tags": imported_tags,
        "face_group_tags": face_group_tags,
        "timeline_segments": timeline_segments,
    }


def read_vision_embeddings(root: Path | None = None) -> dict[str, dict]:
    root = root or output_root()
    path = root / "_MANIFESTS" / "vision_embeddings.jsonl"
    embeddings: dict[str, dict] = {}
    if not path.exists():
        return embeddings
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            media_path = str(row.get("media_path") or "")
            embedding = row.get("embedding")
            if media_path and isinstance(embedding, list) and embedding:
                embeddings[media_path] = row
    return embeddings


def import_clip_embeddings(
    root: Path | None = None,
    progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
    limit: int | None = None,
    only_missing: bool = True,
) -> dict:
    """Import cached OpenCLIP image vectors without loading or running a vision model."""
    init_db()
    root = root or output_root()
    source = root / "_MANIFESTS" / "vision_embeddings.jsonl"
    if not source.exists():
        return {
            "ok": False,
            "error": "vision_embeddings.jsonl not found",
            "imported": 0,
            "skipped": 0,
            "root": str(root),
        }
    with connect() as conn:
        media_rows = conn.execute(
            "SELECT id, path, relative_path FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal'",
            (str(root),),
        ).fetchall()
        existing_media = {
            int(row["media_id"])
            for row in conn.execute(
                "SELECT DISTINCT e.media_id FROM media_embeddings e JOIN media_items m ON m.id=e.media_id WHERE m.root=? AND e.kind='clip_image'",
                (str(root),),
            ).fetchall()
        }
    media_by_path: dict[str, int] = {}
    for row in media_rows:
        for key in (str(row["relative_path"] or ""), str(row["path"] or "")):
            if key:
                media_by_path[key] = int(row["id"])
                media_by_path[key.replace("\\", "/")] = int(row["id"])
    with source.open("r", encoding="utf-8", errors="replace") as count_handle:
        total = sum(1 for line in count_handle if line.strip())
    if limit is not None:
        total = min(total, max(0, int(limit)))
    imported = skipped = failed = processed = 0
    if progress:
        progress("index-clip-cache", 0, total, str(source.name))
    with source.open("r", encoding="utf-8", errors="replace") as handle, connect() as conn:
        for line in handle:
            if limit is not None and processed >= max(0, int(limit)):
                break
            if not line.strip():
                continue
            if cancel_check and cancel_check():
                conn.commit()
                return {
                    "ok": False,
                    "cancelled": True,
                    "processed": processed,
                    "total": total,
                    "imported": imported,
                    "skipped": skipped,
                    "failed": failed,
                    "root": str(root),
                }
            processed += 1
            item: dict = {}
            try:
                item = json.loads(line)
                media_path = str(item.get("media_path") or "")
                media_id = media_by_path.get(media_path) or media_by_path.get(media_path.replace("\\", "/"))
                vector = item.get("embedding")
                if not media_id or not isinstance(vector, list) or not vector:
                    skipped += 1
                    continue
                if only_missing and media_id in existing_media:
                    skipped += 1
                    continue
                values = [float(value) for value in vector]
                norm = math.sqrt(sum(value * value for value in values)) or 1.0
                values = [value / norm for value in values]
                model_name = str(item.get("model") or os.environ.get("OPENCLIP_MODEL", "ViT-L-14"))
                pretrained = str(
                    item.get("pretrained") or os.environ.get("OPENCLIP_PRETRAINED", "laion2b_s32b_b82k")
                )
                model = f"openclip:{model_name}:{pretrained}"
                conn.execute("DELETE FROM media_embeddings WHERE media_id=? AND kind='clip_image'", (media_id,))
                conn.execute(
                    """
                    INSERT INTO media_embeddings (media_id, kind, model, dim, vector, text, updated_at)
                    VALUES (?, 'clip_image', ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (media_id, model, len(values), pack_vector(values), media_path[:4000]),
                )
                existing_media.add(media_id)
                imported += 1
            except (json.JSONDecodeError, TypeError, ValueError, struct.error):
                failed += 1
            if processed % 250 == 0:
                conn.commit()
                if progress:
                    progress(
                        "index-clip-cache",
                        processed,
                        total,
                        str(item.get("media_path") or "") if isinstance(item, dict) else "",
                    )
        conn.commit()
        conn.execute(
            "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
            ("import_clip_embeddings", f"imported={imported} skipped={skipped} failed={failed} source={source}"),
        )
    if progress:
        progress("index-clip-cache", processed, total, str(source.name))
    return {
        "ok": failed == 0,
        "processed": processed,
        "total": total,
        "imported": imported,
        "skipped": skipped,
        "failed": failed,
        "root": str(root),
    }


def dot_score(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


def mean_vector(vectors: list[list[float]]) -> list[float]:
    if not vectors:
        return []
    size = len(vectors[0])
    totals = [0.0] * size
    for vector in vectors:
        for idx, value in enumerate(vector[:size]):
            totals[idx] += float(value)
    mean = [value / len(vectors) for value in totals]
    norm = sum(value * value for value in mean) ** 0.5
    return [value / norm for value in mean] if norm else mean


def calibrated_probability(
    embedding: list[float], positive: list[float], negative: list[float], bias: float = 0.0
) -> float:
    pos = dot_score(embedding, positive)
    neg = dot_score(embedding, negative) if negative else 0.0
    raw = (pos - neg) * 8.0 + bias
    if raw > 60:
        return 1.0
    if raw < -60:
        return 0.0
    return 1.0 / (1.0 + pow(2.718281828, -raw))


def train_vision_calibrators(root: Path | None = None, min_positive: int = 2) -> dict:
    init_db()
    root = root or output_root()
    embeddings = read_vision_embeddings(root)
    if not embeddings:
        return {"ok": False, "error": "vision_embeddings.jsonl not found. Run vision-scan first.", "trained": 0}
    trained = 0
    applied = 0
    skipped: list[dict] = []
    with connect() as conn:
        media_rows = conn.execute(
            "SELECT id, relative_path FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal'",
            (str(root),),
        ).fetchall()
        path_by_id = {int(row["id"]): row["relative_path"] for row in media_rows}
        media_id_by_path = {row["relative_path"]: int(row["id"]) for row in media_rows}
        feedback = conn.execute(
            """
            SELECT media_id, tag, category, verdict
            FROM tag_feedback
            ORDER BY updated_at DESC
            """
        ).fetchall()
        grouped: dict[tuple[str, str], dict[str, list[list[float]]]] = defaultdict(
            lambda: {"positive": [], "negative": []}
        )
        rejected_pairs: set[tuple[int, str]] = set()
        for row in feedback:
            media_id = int(row["media_id"])
            tag_name = str(row["tag"])
            if int(row["verdict"]) < 0:
                rejected_pairs.add((media_id, tag_name))
            media_path = path_by_id.get(media_id, "")
            embedding_row = embeddings.get(media_path)
            if not embedding_row:
                continue
            vector = [float(value) for value in embedding_row["embedding"]]
            key = (tag_name, row["category"] or category_for_tag(tag_name))
            if int(row["verdict"]) > 0:
                grouped[key]["positive"].append(vector)
            else:
                grouped[key]["negative"].append(vector)
        conn.execute(
            "DELETE FROM media_tags WHERE source='vision-calibrated' AND media_id IN (SELECT id FROM media_items WHERE root=?)",
            (str(root),),
        )
        for (tag, category), samples in grouped.items():
            positives = samples["positive"]
            negatives = samples["negative"]
            if len(positives) < min_positive:
                skipped.append(
                    {"tag": tag, "category": category, "positive": len(positives), "negative": len(negatives)}
                )
                continue
            positive_mean = mean_vector(positives)
            negative_mean = mean_vector(negatives)
            model = {
                "tag": tag,
                "category": category,
                "positive": positive_mean,
                "negative": negative_mean,
                "threshold": 0.62 if negatives else 0.68,
                "version": 1,
            }
            conn.execute(
                """
                INSERT INTO vision_calibrators (tag, category, model_json, positive_count, negative_count, updated_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(tag, category) DO UPDATE SET
                    model_json=excluded.model_json,
                    positive_count=excluded.positive_count,
                    negative_count=excluded.negative_count,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (tag, category, json.dumps(model, ensure_ascii=False), len(positives), len(negatives)),
            )
            trained += 1
            for media_path, embedding_row in embeddings.items():
                media_id = media_id_by_path.get(media_path)
                if not media_id or (media_id, tag) in rejected_pairs:
                    continue
                vector = [float(value) for value in embedding_row["embedding"]]
                score = calibrated_probability(vector, positive_mean, negative_mean)
                if score < model["threshold"]:
                    continue
                state = "confirmed" if score >= 0.76 else "pending"
                conn.execute(
                    """
                    INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
                    VALUES (?, ?, ?, ?, 'vision-calibrated', ?)
                    """,
                    (media_id, tag, category, score, state),
                )
                applied += 1
        conn.execute(
            "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
            (
                "train_vision_calibrators",
                f"trained={trained} applied={applied} skipped={len(skipped)} root={root}",
            ),
        )
    return {
        "ok": True,
        "trained": trained,
        "applied_tags": applied,
        "skipped": skipped[:20],
        "embedding_rows": len(embeddings),
    }


def vision_calibrator_status(root: Path | None = None) -> dict:
    init_db()
    root = root or output_root()
    embeddings_path = root / "_MANIFESTS" / "vision_embeddings.jsonl"
    embedding_rows = 0
    if embeddings_path.exists():
        try:
            with embeddings_path.open("r", encoding="utf-8", errors="ignore") as handle:
                embedding_rows = sum(1 for line in handle if line.strip())
        except OSError:
            embedding_rows = 0
    with connect() as conn:
        feedback = conn.execute(
            """
            SELECT tag, category,
                   SUM(CASE WHEN verdict > 0 THEN 1 ELSE 0 END) AS positive,
                   SUM(CASE WHEN verdict < 0 THEN 1 ELSE 0 END) AS negative
            FROM tag_feedback
            GROUP BY tag, category
            ORDER BY positive DESC, negative DESC, tag
            """
        ).fetchall()
        models = conn.execute(
            "SELECT tag, category, positive_count, negative_count, updated_at FROM vision_calibrators ORDER BY updated_at DESC"
        ).fetchall()
    return {
        "embedding_rows": embedding_rows,
        "feedback": [dict(row) for row in feedback],
        "models": [dict(row) for row in models],
    }
