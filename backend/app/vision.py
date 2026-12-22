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


def sync_recovery_tag(conn, media_id: int, row: dict) -> None:
    """Only a successful extraction can set or supersede a damage marker."""
    if not row.get("frames") or row.get("error") or "recovery" not in row:
        return
    if row.get("recovery") == "mp4_avc":
        conn.execute(
            """INSERT OR IGNORE INTO media_tags (media_id, tag, category, source, state)
               SELECT ?, '视频损坏', 'system', 'media-health', 'confirmed'
               WHERE NOT EXISTS (SELECT 1 FROM media_tags WHERE media_id=? AND tag='视频损坏'
                                 AND (state='rejected' OR source='manual'))
                 AND NOT EXISTS (SELECT 1 FROM tag_feedback WHERE media_id=? AND tag='视频损坏' AND verdict<0)""",
            (media_id, media_id, media_id),
        )
    elif row.get("recovery") == "":
        conn.execute(
            """DELETE FROM media_tags WHERE media_id=? AND source='media-health'
               AND tag='视频损坏' AND state='confirmed'""", (media_id,)
        )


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
                    sync_recovery_tag(conn, media_id, row)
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
                if not isinstance(item, dict):
                    raise ValueError("Invalid embedding record")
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
                norm = math.sqrt(sum(value * value for value in values))
                if not math.isfinite(norm) or not norm:
                    raise ValueError("Invalid embedding")
                values = [value / norm for value in values]
                model_name = str(item.get("model") or os.environ.get("OPENCLIP_MODEL", "ViT-L-14"))
                pretrained = str(
                    item.get("pretrained") or os.environ.get("OPENCLIP_PRETRAINED", "laion2b_s32b_b82k")
                )
                model = f"openclip:{model_name}:{pretrained}"
                packed = pack_vector(values)
                conn.execute("DELETE FROM media_embeddings WHERE media_id=? AND kind='clip_image'", (media_id,))
                conn.execute(
                    """
                    INSERT INTO media_embeddings (media_id, kind, model, dim, vector, text, updated_at)
                    VALUES (?, 'clip_image', ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (media_id, model, len(values), packed, media_path[:4000]),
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


def _l2_normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(float(v) * float(v) for v in vector))
    if norm <= 0:
        return []
    return [float(v) / norm for v in vector]


def retag_vision_multilabel(
    root: Path | None = None,
    *,
    min_score: float | None = None,
    max_tags: int | None = None,
    top_k_per_dim: int = 2,
    text_encoder=None,
    logit_params: tuple[float, float] | None = None,
    progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict:
    """Assign rich multi-dimensional tags from cached OpenCLIP image vectors without rescanning frames."""
    from .db import get_settings
    from .vectors import batch_cosine_scores
    from .vision_taxonomy import load_vision_prompts

    init_db()
    root = root or output_root()
    settings = get_settings()
    if min_score is None:
        raw_min = settings.get("vision_multitag_threshold") or os.environ.get("VISION_MULTITAG_THRESHOLD", "0.24")
        try:
            min_score = max(0.05, min(0.95, float(raw_min)))
        except ValueError:
            min_score = 0.24
    if max_tags is None:
        raw_max = settings.get("vision_multitag_max") or os.environ.get("VISION_MULTITAG_MAX", "8")
        try:
            max_tags = max(1, min(30, int(raw_max)))
        except ValueError:
            max_tags = 8

    if (root / "_MANIFESTS" / "vision_embeddings.jsonl").is_file():
        cache = import_clip_embeddings(root, progress=progress, cancel_check=cancel_check, only_missing=True)
        if cache.get("cancelled"):
            return cache

    entries = load_vision_prompts()
    if not entries:
        return {"ok": False, "error": "No vision prompts configured", "processed": 0, "tags_assigned": 0}

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT e.media_id, e.model, e.dim, e.vector
            FROM media_embeddings e
            JOIN media_items m ON m.id=e.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal' AND e.kind='clip_image'
            ORDER BY e.model, e.media_id
            """,
            (str(root),),
        ).fetchall()

    if not rows:
        return {"ok": True, "processed": 0, "tags_assigned": 0, "skipped_reason": "no clip_image vectors"}

    grouped: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for row in rows:
        dim = int(row["dim"] or 0)
        if dim > 0 and row["vector"]:
            grouped[(str(row["model"] or ""), dim)].append(dict(row))

    def encode_texts(texts: list[str], model_name: str) -> list[list[float]]:
        if text_encoder is not None:
            return text_encoder(texts, model_name)
        from .search import openclip_text_vectors_batch

        from .model_manager import known_clip_labels
        if model_name not in known_clip_labels(settings):
            return []
        return openclip_text_vectors_batch(texts, expected_model=model_name)

    total = sum(len(items) for items in grouped.values())
    processed = 0
    tags_assigned = 0
    if progress:
        progress("retag-vision-multilabel", 0, total, "encoding vision prompts")

    with connect() as conn:
        rejected_pairs = {
            (int(r["media_id"]), str(r["tag"]))
            for r in conn.execute(
                """
                SELECT t.media_id, t.tag
                FROM media_tags t
                JOIN media_items m ON m.id=t.media_id
                WHERE m.root=? AND t.state='rejected'
                """,
                (str(root),),
            ).fetchall()
        }
        manual_pairs = {
            (int(r["media_id"]), str(r["tag"]))
            for r in conn.execute(
                """
                SELECT t.media_id, t.tag
                FROM media_tags t
                JOIN media_items m ON m.id=t.media_id
                WHERE m.root=? AND t.source='manual'
                """,
                (str(root),),
            ).fetchall()
        }

        for (model_name, dim), items in grouped.items():
            if cancel_check and cancel_check():
                conn.commit()
                return {"ok": False, "cancelled": True, "processed": processed, "tags_assigned": tags_assigned}

            # Encode each entry's English prompts once and average into a tag prototype.
            flat_prompts: list[str] = []
            spans: list[tuple[dict, int, int]] = []
            for entry in entries:
                prompts = [str(p).strip() for p in entry.get("prompts") or [] if str(p).strip()]
                if not prompts:
                    continue
                start = len(flat_prompts)
                flat_prompts.extend(prompts)
                spans.append((entry, start, len(flat_prompts)))
            encoded = encode_texts(flat_prompts, model_name)
            if len(encoded) != len(flat_prompts):
                continue
            prototypes: list[tuple[dict, list[float]]] = []
            for entry, start, end in spans:
                vecs = [v for v in encoded[start:end] if v and len(v) == dim]
                if not vecs:
                    continue
                avg = [sum(v[i] for v in vecs) / len(vecs) for i in range(dim)]
                normed = _l2_normalize(avg)
                if normed:
                    prototypes.append((entry, normed))
            if not prototypes:
                continue

            blobs = [item["vector"] for item in items]
            media_ids = [int(item["media_id"]) for item in items]

            # Compute score matrix: [num_protos][num_items] using vectorized batch_cosine_scores.
            proto_scores: list[list[float]] = []
            for _entry, pvec in prototypes:
                if cancel_check and cancel_check():
                    return {"ok": False, "cancelled": True, "processed": processed, "tags_assigned": tags_assigned}
                proto_scores.append(batch_cosine_scores(pvec, blobs, dim))

            is_siglip = "siglip" in model_name.lower()
            scale: float | None = None
            bias: float | None = None
            if logit_params is not None:
                scale, bias = logit_params
            elif text_encoder is None and is_siglip:
                from .search import openclip_logit_params

                scale, bias = openclip_logit_params(model_name)
            use_sigmoid = (scale is not None and bias is not None and
                           math.isfinite(scale) and scale > 0 and math.isfinite(bias))
            if is_siglip and not use_sigmoid:
                # A probability threshold has no safe raw cosine equivalent.
                continue
            effective_min = min_score

            for idx, media_id in enumerate(media_ids):
                if idx % 200 == 0 and cancel_check and cancel_check():
                    return {"ok": False, "cancelled": True, "processed": processed, "tags_assigned": tags_assigned}
                conn.execute(
                    "DELETE FROM media_tags WHERE source='openclip-multi' AND state!='rejected' AND media_id=?",
                    (media_id,),
                )
                by_dim: dict[str, list[tuple[float, dict]]] = defaultdict(list)
                for p_idx, (entry, _pvec) in enumerate(prototypes):
                    raw_score = proto_scores[p_idx][idx]
                    if not math.isfinite(raw_score):
                        continue
                    if use_sigmoid:
                        logit = max(-40.0, min(40.0, raw_score * scale + bias))  # type: ignore[operator]
                        score = 1.0 / (1.0 + math.exp(-logit))
                    else:
                        score = raw_score
                    if score < effective_min:
                        continue
                    dimension = str(entry.get("dimension") or "vision")
                    by_dim[dimension].append((score, entry))
                picked: list[tuple[float, dict]] = []
                for _dimension, dim_hits in by_dim.items():
                    dim_hits.sort(key=lambda pair: pair[0], reverse=True)
                    picked.extend(dim_hits[: max(1, int(top_k_per_dim))])
                picked.sort(key=lambda pair: pair[0], reverse=True)
                for score, entry in picked[:max_tags]:
                    tag = str(entry["tag"])
                    if (media_id, tag) in rejected_pairs or (media_id, tag) in manual_pairs:
                        continue
                    category = str(entry.get("dimension") or category_for_tag(tag))
                    if use_sigmoid:
                        conf = round(max(0.0, min(0.99, score)), 4)
                    else:
                        # Calibrate legacy OpenCLIP cosine range (~0.20-0.40) into intuitive confidence (~0.50-0.98).
                        conf = round(max(0.0, min(0.99, (score - 0.10) * 2.5)), 4)
                    state = "confirmed" if score >= (effective_min + 0.05) else "pending"
                    tags_assigned += conn.execute(
                        """
                        INSERT OR IGNORE INTO media_tags (media_id, tag, category, confidence, source, state)
                        VALUES (?, ?, ?, ?, 'openclip-multi', ?)
                        """,
                        (media_id, tag, category, conf, state),
                    ).rowcount
                processed += 1
                if processed % 200 == 0:
                    conn.commit()
                    if progress:
                        progress("retag-vision-multilabel", processed, total, f"{tags_assigned} tags")
        conn.commit()
        conn.execute(
            "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
            (
                "retag_vision_multilabel",
                f"processed={processed} tags_assigned={tags_assigned} min_score={min_score} max_tags={max_tags} root={root}",
            ),
        )
    if progress:
        progress("retag-vision-multilabel", total, total, f"{tags_assigned} tags")
    return {
        "ok": processed > 0,
        "skipped": total - processed,
        "error": "" if processed else "No matching OpenCLIP text encoder for cached image vectors",
        "processed": processed,
        "tags_assigned": tags_assigned,
        "min_score": min_score,
        "max_tags": max_tags,
        "root": str(root),
    }
