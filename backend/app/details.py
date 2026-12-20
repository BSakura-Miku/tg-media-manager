from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from .db import connect
from .sources import SourceIndex, output_root, read_csv, trace_original_source


def revision(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino
    except FileNotFoundError:
        return None


@lru_cache(maxsize=1)
def cached_sources(root, versions):
    return SourceIndex(root)


@lru_cache(maxsize=1)
def cached_sheets(path, version):
    return {row["media_path"]: row.get("contact_sheet") for row in read_csv(path) if row.get("media_path")}


from .vectors import cosine_similarity, unpack_vector


def similar_media(media_id: int, limit: int = 40) -> dict:
    with connect() as conn:
        base = conn.execute(
            "SELECT kind, model, dim, vector FROM media_embeddings WHERE media_id=? ORDER BY CASE kind WHEN 'image' THEN 0 WHEN 'text' THEN 1 ELSE 2 END",
            (media_id,),
        ).fetchall()
        if not base:
            return {"items": [], "total": 0}
        scores: dict[int, tuple[float, dict]] = {}
        for base_row in base:
            base_vector = unpack_vector(base_row["vector"], int(base_row["dim"] or 0))
            if not base_vector:
                continue
            rows = conn.execute(
                """
                SELECT e.media_id, e.dim, e.vector, m.*, GROUP_CONCAT(t.tag, ',') AS tags
                FROM media_embeddings e
                JOIN media_items m ON m.id=e.media_id
                LEFT JOIN media_tags t ON t.media_id=m.id AND t.state != 'rejected'
                WHERE e.kind=? AND e.model=? AND e.media_id != ? AND m.risk_state='normal' AND m.missing_since IS NULL AND m.root=?
                GROUP BY e.media_id, e.kind, e.model
                """,
                (base_row["kind"], base_row["model"], media_id, str(output_root())),
            ).fetchall()
            weight = 1.0 if base_row["kind"] == "image" else 0.75
            for row in rows:
                data = dict(row)
                vector = unpack_vector(data.pop("vector", None), int(data.get("dim") or 0))
                score = cosine_similarity(base_vector, vector) * weight
                candidate_id = int(data["media_id"])
                if score > scores.get(candidate_id, (0.0, {}))[0]:
                    scores[candidate_id] = (score, data)
        items = []
        for score, data in sorted(scores.values(), key=lambda item: item[0], reverse=True)[:limit]:
            data["semantic_score"] = round(score, 6)
            items.append(data)
    return {"items": items, "total": len(items)}


def risk_queue(limit: int = 100) -> dict:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT m.*, GROUP_CONCAT(t.tag, ',') AS tags
            FROM media_items m
            LEFT JOIN media_tags t ON t.media_id=m.id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state!='deleted' AND (m.risk_state='review' OR EXISTS (
                SELECT 1 FROM media_tags rt WHERE rt.media_id=m.id AND rt.category='risk'
            ))
            GROUP BY m.id
            ORDER BY m.mtime DESC
            LIMIT ?
            """,
            (str(output_root()), limit),
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": len(rows)}


def media_detail(media_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM media_items WHERE id=?", (media_id,)).fetchone()
        if row is None:
            return None
        tags = conn.execute(
            "SELECT tag, category, confidence, source, state FROM media_tags WHERE media_id=? ORDER BY category, tag",
            (media_id,),
        ).fetchall()
        timeline = conn.execute(
            """
            SELECT start_seconds, end_seconds, label, confidence, source, representative_frame
            FROM media_timeline_segments
            WHERE media_id=?
            ORDER BY start_seconds, id
            """,
            (media_id,),
        ).fetchall()
        ops = conn.execute(
            "SELECT operation, detail, created_at FROM media_operations WHERE media_id=? OR media_id IS NULL ORDER BY id DESC LIMIT 30",
            (media_id,),
        ).fetchall()
        transcript = conn.execute(
            """
            SELECT language, text, segments_json, model, source, quality_json, updated_at
            FROM media_transcripts
            WHERE media_id=?
            """,
            (media_id,),
        ).fetchone()
        transcription_state = conn.execute(
            """
            SELECT status, attempt_count, engine, model, last_error, next_retry_at,
                   started_at, finished_at, updated_at
            FROM media_transcription_state
            WHERE media_id=?
            """,
            (media_id,),
        ).fetchone()
    data = dict(row)
    data.update(original_source_for_media(data))
    if data.get("display_original_name"):
        data["original_name"] = data["display_original_name"]
    data["tags"] = [dict(item) for item in tags]
    data["favorite"] = 1 if any(item["tag"] == "Favorite" and item["state"] != "rejected" for item in tags) else 0
    data["timeline"] = [dict(item) for item in timeline]
    data["operations"] = [dict(item) for item in ops]
    if transcript is not None:
        transcript_data = dict(transcript)
        try:
            transcript_data["segments"] = json.loads(transcript_data.pop("segments_json") or "[]")
        except Exception:
            transcript_data["segments"] = []
        try:
            transcript_data["quality"] = json.loads(transcript_data.pop("quality_json") or "{}")
        except Exception:
            transcript_data["quality"] = {}
        data["transcript"] = transcript_data
    if transcription_state is not None:
        data["transcription_state"] = dict(transcription_state)
    data["contact_sheet"] = contact_sheet_for_media(data)
    return data


def contact_sheet_for_media(data: dict) -> str:
    if data.get("media_type") != "video":
        return ""
    root = Path(data.get("root") or output_root()).resolve()
    relative_path = str(data.get("relative_path") or "")
    if not relative_path:
        return ""
    path = root / "_MANIFESTS/frame_index.csv"
    sheet = cached_sheets(path, revision(path)).get(relative_path)
    if sheet:
        candidate = (root / sheet).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return sheet
    return ""


def original_source_for_media(data: dict) -> dict:
    root = Path(data.get("root") or output_root())
    rel_path = data.get("relative_path", "")
    filename = data.get("filename", "")
    current_original = data.get("original_name", "")
    hash_value = data.get("sha256", "")
    hash8 = data.get("hash8", "")
    versions = tuple(
        revision(root / "_MANIFESTS" / name)
        for name in (
            "manifest_all.csv",
            "applied_moves.csv",
            "vision_move_plan.csv",
            "face_move_plan.csv",
            "dedupe_move_plan.csv",
            "organized_duplicates.csv",
            "move_plan.csv",
        )
    )
    result = trace_original_source(
        root, rel_path, hash_value, hash8, current_original or filename, cached_sources(root, versions)
    )
    if not result.get("display_original_name"):
        result["display_original_name"] = current_original or filename
    return result


def media_for_author(author: str, media_type: str = "all", limit: int = 80, offset: int = 0) -> dict:
    author = author.strip()
    if not author:
        return {"total": 0, "limit": limit, "offset": offset, "items": []}
    clauses = ["m.missing_since IS NULL", "m.risk_state='normal'", "m.root=?"]
    params: list[object] = [str(output_root())]
    if media_type in {"photo", "video"}:
        clauses.append("m.media_type=?")
        params.append(media_type)
    actor_path = f"Actors/{author}/%"
    like = f"%{author}%"
    clauses.append(
        """
        (
            m.author LIKE ?
            OR m.person LIKE ?
            OR m.relative_path LIKE ?
            OR EXISTS (
                SELECT 1 FROM media_tags t
                WHERE t.media_id=m.id
                  AND t.state != 'rejected'
                  AND (t.tag LIKE ? OR (t.category='author' AND t.tag=?))
            )
        )
        """
    )
    params.extend([like, like, actor_path, like, author])
    where = f"WHERE {' AND '.join(clauses)}"
    with connect() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(DISTINCT m.id) AS c FROM media_items m {where}", params).fetchone()["c"]
        )
        rows = conn.execute(
            f"""
            SELECT m.*, GROUP_CONCAT(t.tag, ',') AS tags
            FROM media_items m
            LEFT JOIN media_tags t ON t.media_id=m.id AND t.state != 'rejected'
            {where}
            GROUP BY m.id
            ORDER BY m.mtime DESC, m.id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": [dict(row) for row in rows]}


def tag_graph(limit_nodes: int = 80, limit_edges: int = 180, min_edge: int = 2) -> dict:
    with connect() as conn:
        tag_rows = conn.execute(
            """
            SELECT tag, category, COUNT(DISTINCT media_id) AS media_count, AVG(confidence) AS confidence
            FROM media_tags
            WHERE state != 'rejected' AND tag != '' AND media_id IN (SELECT id FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal')
            GROUP BY tag, category
            ORDER BY media_count DESC, tag
            LIMIT ?
            """,
            (str(output_root()), limit_nodes),
        ).fetchall()
        tags = [dict(row) for row in tag_rows]
        allowed = {row["tag"] for row in tags}
        edge_counts: defaultdict[tuple[str, str], int] = defaultdict(int)
        if allowed:
            media_tags = conn.execute(
                """
                SELECT media_id, tag
                FROM media_tags
                WHERE state != 'rejected' AND tag != '' AND media_id IN (SELECT id FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal')
                ORDER BY media_id, tag
                """,
                (str(output_root()),),
            ).fetchall()
            grouped: defaultdict[int, set[str]] = defaultdict(set)
            for row in media_tags:
                tag = row["tag"]
                if tag in allowed:
                    grouped[int(row["media_id"])].add(tag)
            for values in grouped.values():
                sorted_tags = sorted(values)
                for left_index, left in enumerate(sorted_tags):
                    for right in sorted_tags[left_index + 1 :]:
                        edge_counts[(left, right)] += 1
        edges = [
            {"source": left, "target": right, "weight": count}
            for (left, right), count in edge_counts.items()
            if count >= min_edge
        ]
        edges.sort(key=lambda item: (-item["weight"], item["source"], item["target"]))
    return {"nodes": tags, "edges": edges[:limit_edges]}


def media_by_relative_paths(root: Path, relative_paths: list[str], limit: int = 120) -> dict:
    clean = []
    names = []
    for item in relative_paths:
        if not item:
            continue
        normalized = Path(item).as_posix()
        clean.append(normalized)
        name = Path(item).name
        if name:
            names.append(name)
    clean = sorted(set(clean))
    names = sorted(set(names))
    if not clean:
        return {"items": [], "total": 0}
    path_placeholders = ",".join("?" for _ in clean)
    name_placeholders = ",".join("?" for _ in names) if names else "''"
    conditions = [
        f"m.relative_path IN ({path_placeholders})",
        f"m.normalized_path IN ({path_placeholders})",
    ]
    params: list[object] = [*clean, *clean]
    if names:
        conditions.extend(
            [
                f"m.filename IN ({name_placeholders})",
                f"m.original_name IN ({name_placeholders})",
            ]
        )
        params.extend([*names, *names])
    where = "(" + " OR ".join(conditions) + ") AND m.root=? AND m.risk_state='normal' AND m.missing_since IS NULL"
    params.append(str(root))
    with connect() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(DISTINCT m.id) AS c FROM media_items m WHERE {where}", params).fetchone()[
                "c"
            ]
        )
        rows = conn.execute(
            f"""
            SELECT m.*, GROUP_CONCAT(t.tag, ',') AS tags
            FROM media_items m
            LEFT JOIN media_tags t ON t.media_id=m.id AND t.state != 'rejected'
            WHERE {where}
            GROUP BY m.id
            ORDER BY m.mtime DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total}
