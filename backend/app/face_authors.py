from __future__ import annotations

import csv
import json
import math
import os
from collections import defaultdict
from pathlib import Path

from backend.core.tg_media_library import face_embedding_space_key

from .db import connect, get_settings, init_db
from .sources import CancelCheck, ProgressCallback, output_root, read_csv


def _normalize_vector(raw: object) -> list[float]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    if not isinstance(raw, list) or not raw:
        return []
    try:
        vals = [float(x) for x in raw]
    except (TypeError, ValueError):
        return []
    norm = math.sqrt(sum(v * v for v in vals))
    if not math.isfinite(norm) or norm <= 0:
        return []
    return [v / norm for v in vals]


def _centroid(vectors: list[list[float]]) -> list[float]:
    if not vectors:
        return []
    dim = len(vectors[0])
    acc = [0.0] * dim
    count = 0
    for vec in vectors:
        if len(vec) != dim:
            continue
        for i, v in enumerate(vec):
            acc[i] += v
        count += 1
    if not count:
        return []
    norm = math.sqrt(sum(v * v for v in acc))
    if not math.isfinite(norm) or norm <= 0:
        return []
    return [v / norm for v in acc]


def _dot(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return -1.0
    return float(sum(x * y for x, y in zip(a, b)))


def build_author_face_prototypes(root: Path | None = None) -> dict[tuple[str, str], list[float]]:
    init_db()
    root = root or output_root()
    face_index = read_csv(root / "_MANIFESTS" / "face_index.csv")
    if not face_index:
        return {}
    with connect() as conn:
        media_rows = conn.execute(
            """
            SELECT path, relative_path, author
            FROM media_items
            WHERE root=? AND missing_since IS NULL AND risk_state='normal' AND author != ''
            """,
            (str(root),),
        ).fetchall()
    author_by_path: dict[str, str] = {}
    for row in media_rows:
        author = str(row["author"] or "").strip()
        if not author:
            continue
        for key in (str(row["relative_path"] or ""), str(row["path"] or "")):
            if key:
                author_by_path[key] = author
                author_by_path[key.replace("\\", "/")] = author
    buckets: dict[tuple[str, str], list[list[float]]] = defaultdict(list)
    for row in face_index:
        media_path = str(row.get("media_path") or "").strip()
        author = author_by_path.get(media_path) or author_by_path.get(media_path.replace("\\", "/"))
        if not author:
            continue
        vec = _normalize_vector(row.get("embedding"))
        if not vec:
            continue
        space = json.dumps(face_embedding_space_key(row, len(vec)))
        buckets[(author, space)].append(vec)
    prototypes: dict[tuple[str, str], list[float]] = {}
    for key, vecs in buckets.items():
        center = _centroid(vecs)
        if center:
            prototypes[key] = center
    return prototypes


def match_faces_to_authors(
    root: Path | None = None,
    *,
    threshold: float | None = None,
    auto_threshold: float | None = None,
    progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict:
    init_db()
    root = root or output_root()
    settings = get_settings()
    if threshold is None:
        raw = settings.get("face_author_threshold") or os.environ.get("FACE_AUTHOR_THRESHOLD", "0.68")
        try:
            threshold = max(0.35, min(0.98, float(raw)))
        except ValueError:
            threshold = 0.68
    if auto_threshold is None:
        auto_threshold = max(threshold, 0.78)

    prototypes = build_author_face_prototypes(root)
    manifests = root / "_MANIFESTS"
    out_csv = manifests / "face_author_suggestions.csv"
    # Index prototypes by embedding_space for strict space isolation.
    proto_by_space: dict[str, list[tuple[str, list[float]]]] = defaultdict(list)
    for (author, space), vec in prototypes.items():
        proto_by_space[space].append((author, vec))

    face_groups = read_csv(manifests / "face_groups.csv")
    face_index = read_csv(manifests / "face_index.csv")
    aliases = {
        str(row.get("face_group") or "").strip(): str(row.get("actor_name") or "").strip()
        for row in read_csv(manifests / "face_aliases.csv")
        if row.get("face_group")
    }

    with connect() as conn:
        media_rows = conn.execute(
            """
            SELECT id, path, relative_path, author
            FROM media_items
            WHERE root=? AND missing_since IS NULL AND risk_state='normal'
            """,
            (str(root),),
        ).fetchall()
    media_by_path: dict[str, dict] = {}
    for row in media_rows:
        item = {"id": int(row["id"]), "author": str(row["author"] or "").strip(), "rel": str(row["relative_path"] or "")}
        for key in (str(row["relative_path"] or ""), str(row["path"] or "")):
            if key:
                media_by_path[key] = item
                media_by_path[key.replace("\\", "/")] = item

    # Map (frame_path, bbox) and (frame_path, face_index) -> embedding & space.
    emb_by_frame_bbox: dict[tuple[str, str], tuple[str, list[float]]] = {}
    emb_by_frame_idx: dict[tuple[str, str], tuple[str, list[float]]] = {}
    emb_by_frame_only: dict[str, list[tuple[str, list[float]]]] = defaultdict(list)
    for row in face_index:
        frame = str(row.get("frame_path") or "").strip()
        if not frame:
            continue
        frame = str(row.get("media_path") or "").strip() + "\0" + frame
        vec = _normalize_vector(row.get("embedding"))
        if not vec:
            continue
        space = json.dumps(face_embedding_space_key(row, len(vec)))
        bbox = str(row.get("bbox") or "").strip()
        fidx = str(row.get("face_index") or "").strip()
        if bbox:
            emb_by_frame_bbox[(frame, bbox)] = (space, vec)
        if fidx:
            emb_by_frame_idx[(frame, fidx)] = (space, vec)
        emb_by_frame_only[frame].append((space, vec))

    grouped_vectors: dict[tuple[str, str], list[list[float]]] = defaultdict(list)
    group_media: dict[tuple[str, str], set[int]] = defaultdict(set)
    group_samples: dict[tuple[str, str], str] = {}
    total_rows = len(face_groups)
    if progress:
        progress("match-face-authors", 0, total_rows, "building face author matches")

    for row in face_groups:
        if cancel_check and cancel_check():
            return {"ok": False, "cancelled": True, "prototypes": len(prototypes), "suggestions": 0, "tagged_media": 0}
        group = str(row.get("face_group") or "").strip()
        if not group or aliases.get(group):
            continue
        frame = str(row.get("frame_path") or "").strip()
        bbox = str(row.get("bbox") or "").strip()
        fidx = str(row.get("face_index") or "").strip()
        media_path = str(row.get("media_path") or "").strip()
        frame = media_path + "\0" + frame
        entry = emb_by_frame_bbox.get((frame, bbox)) or emb_by_frame_idx.get((frame, fidx))
        if entry is None and not bbox and not fidx and frame in emb_by_frame_only and len(emb_by_frame_only[frame]) == 1:
            entry = emb_by_frame_only[frame][0]
        if entry is None:
            continue
        space, vec = entry
        media = media_by_path.get(media_path) or media_by_path.get(media_path.replace("\\", "/"))
        if not media or media["author"]:
            continue
        key = (group, space)
        grouped_vectors[key].append(vec)
        group_media[key].add(media["id"])
        group_samples.setdefault(key, media_path)

    suggestions: list[dict] = []
    tags_to_insert: list[tuple[int, str, float, str]] = []
    for (group, space), vecs in grouped_vectors.items():
        candidates = proto_by_space.get(space)
        if not candidates:
            continue
        center = _centroid(vecs)
        if not center:
            continue
        best_author = ""
        best_score = -1.0
        for author, proto in candidates:
            score = _dot(center, proto)
            if score > best_score:
                best_score = score
                best_author = author
        if best_author and best_score >= threshold:
            suggestions.append({
                "face_group": group,
                "suggested_author": best_author,
                "score": f"{best_score:.4f}",
                "matched_faces": len(vecs),
                "sample_media": group_samples.get((group, space), ""),
                "embedding_space": space,
            })
            state = "confirmed" if best_score >= auto_threshold else "pending"
            for media_id in group_media[(group, space)]:
                tags_to_insert.append((media_id, best_author, round(best_score, 4), state))

    if cancel_check and cancel_check():
        return {"ok": False, "cancelled": True}
    suggestions.sort(key=lambda item: (-float(item["score"]), item["face_group"]))
    manifests.mkdir(parents=True, exist_ok=True)
    from uuid import uuid4
    tmp = out_csv.with_suffix(".csv." + uuid4().hex)
    with tmp.open("x", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["face_group", "suggested_author", "score", "matched_faces", "sample_media", "embedding_space"],
        )
        writer.writeheader()
        writer.writerows(suggestions)
    tmp.replace(out_csv)

    tagged_media = 0
    with connect() as conn:
        rejected = {
            (int(r["media_id"]), str(r["tag"]))
            for r in conn.execute(
                "SELECT media_id, tag FROM media_tags WHERE state='rejected' AND category='author_candidate'"
            ).fetchall()
        }
        conn.execute(
            """
            DELETE FROM media_tags
            WHERE source='face-author' AND state!='rejected'
              AND media_id IN (SELECT id FROM media_items WHERE root=?)
            """,
            (str(root),),
        )
        for media_id, author, score, state in tags_to_insert:
            if (media_id, author) in rejected:
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
                VALUES (?, ?, 'author_candidate', ?, 'face-author', ?)
                """,
                (media_id, author, score, state),
            )
            tagged_media += 1
        conn.execute(
            "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
            (
                "match_faces_to_authors",
                f"prototypes={len(prototypes)} suggestions={len(suggestions)} tagged_media={tagged_media} root={root}",
            ),
        )
    if progress:
        progress("match-face-authors", total_rows, total_rows, f"{len(suggestions)} suggestions")
    return {
        "ok": True,
        "prototypes": len(prototypes),
        "suggestions": len(suggestions),
        "tagged_media": tagged_media,
        "root": str(root),
    }
