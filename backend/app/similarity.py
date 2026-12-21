from __future__ import annotations

import hashlib
import math
import mimetypes
import os
from collections import defaultdict
from pathlib import Path

from .db import connect, init_db

try:
    from PIL import Image
except Exception:
    Image = None
from .indexing import sha256_file
from .sources import output_root


def mime_for(path: Path, media_type: str) -> str:
    guessed = mimetypes.guess_type(path.name)[0]
    if guessed:
        return guessed
    return "video/mp4" if media_type == "video" else "image/jpeg"


def dhash(path: Path) -> str:
    if Image is None or not path.exists():
        return ""
    try:
        with Image.open(path) as img:
            gray = img.convert("L").resize((9, 8))
            pixels = list(gray.getdata())
        bits = []
        for row in range(8):
            offset = row * 9
            for col in range(8):
                bits.append(1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
        value = 0
        for bit in bits:
            value = (value << 1) | bit
        return f"{value:016x}"
    except Exception:
        return ""


def quick_file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            digest.update(handle.read(1024 * 1024))
        digest.update(str(path.stat().st_size).encode())
        return digest.hexdigest()
    except Exception:
        return ""


def upsert_similarity_group(conn, kind: str, signature: str, members: list[tuple[int, str, float, str]]) -> int:
    conn.execute(
        "INSERT INTO similarity_groups (kind, signature, score) VALUES (?, ?, ?) ON CONFLICT(kind, signature) DO UPDATE SET score=excluded.score",
        (kind, signature, max((score for _media_id, _role, score, _detail in members), default=1.0)),
    )
    group_id = int(
        conn.execute(
            "SELECT id FROM similarity_groups WHERE kind=? AND signature=?", (kind, signature)
        ).fetchone()["id"]
    )
    conn.execute("DELETE FROM similarity_members WHERE group_id=?", (group_id,))
    for media_id, role, score, detail in members:
        conn.execute(
            "INSERT OR REPLACE INTO similarity_members (group_id, media_id, role, score, detail) VALUES (?, ?, ?, ?, ?)",
            (group_id, media_id, role, score, detail),
        )
    return group_id


def hamming_distance_hex(left: str, right: str) -> int:
    if not left or not right or len(left) != len(right):
        return 999
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except ValueError:
        return 999


class _UnionFind:
    def __init__(self, items: list[int]) -> None:
        self.parent = {item: item for item in items}

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _rank_key(item: dict, strategy: str, transcripts_set: set[int]) -> tuple:
    if strategy == "size":
        return (-int(item.get("size_bytes") or 0), str(item.get("relative_path") or ""))
    pixels = int(item.get("width") or 0) * int(item.get("height") or 0)
    has_tr = 1 if int(item["id"]) in transcripts_set else 0
    return (-pixels, -has_tr, -int(item.get("size_bytes") or 0), str(item.get("relative_path") or ""))


def _setting_bool(settings: dict, key: str, env_key: str, default: bool) -> bool:
    raw = settings.get(key)
    if raw is None or str(raw).strip() == "":
        raw = os.environ.get(env_key, "true" if default else "false")
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def visual_pairs(rows: list[dict], dim: int, threshold: float):
    """Yield qualifying pairs without allocating a library-sized square matrix."""
    try:
        import numpy as np
    except ImportError:
        from .vectors import unpack_vector, cosine_similarity

        valid = []
        for i, row in enumerate(rows):
            vec = unpack_vector(row["vector"], dim)
            norm = math.sqrt(sum(x * x for x in vec))
            if not math.isfinite(norm) or not norm:
                continue
            unit = [x / norm for x in vec]
            for j, other in valid:
                if cosine_similarity(unit, other) >= threshold:
                    yield j, i
            valid.append((i, unit))
        return
    ids = [i for i, row in enumerate(rows) if len(row["vector"]) == 4 * dim]
    if len(ids) < 2:
        return
    matrix = np.frombuffer(b"".join(rows[i]["vector"] for i in ids), dtype=np.float32).reshape(-1, dim)
    norms = np.linalg.norm(matrix, axis=1)
    mask = np.isfinite(norms) & (norms > 0)
    ids = np.asarray(ids)[mask]
    matrix = matrix[mask] / norms[mask, None]
    for start in range(0, len(ids), 128):
        scores = matrix[start:start + 128] @ matrix[start:].T
        for offset, row in enumerate(scores):
            first = offset + 1
            for j in np.flatnonzero(row[first:] >= threshold):
                yield int(ids[start + offset]), int(ids[start + first + j])


def rebuild_similarity_index(root: Path | None = None) -> dict:
    from .db import get_settings

    init_db()
    root = root or output_root()
    settings = get_settings()
    enable_perceptual = _setting_bool(settings, "enable_perceptual_hash", "ENABLE_PERCEPTUAL_HASH", True)
    enable_quick_hash = os.environ.get("ENABLE_QUICK_HASH", "false").lower() in {"1", "true", "yes", "on"}
    keep_strategy = str(
        settings.get("similarity_keep_strategy") or os.environ.get("SIMILARITY_KEEP_STRATEGY", "quality")
    ).strip().lower()
    if keep_strategy not in {"quality", "size"}:
        keep_strategy = "quality"
    raw_vis_thr = settings.get("similarity_visual_threshold") or os.environ.get("SIMILARITY_VISUAL_THRESHOLD", "0.96")
    try:
        visual_threshold = max(0.85, min(0.995, float(raw_vis_thr)))
    except ValueError:
        visual_threshold = 0.96

    exact: defaultdict[str, list[dict]] = defaultdict(list)
    photo_hashes: list[tuple[dict, str]] = []
    video_fingerprints: defaultdict[str, list[dict]] = defaultdict(list)
    frames_by_media: defaultdict[int, list[str]] = defaultdict(list)
    clip_rows_by_key: defaultdict[tuple[str, str, int], list[dict]] = defaultdict(list)
    transcripts_set: set[int] = set()

    with connect() as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                """
                SELECT id, path, relative_path, media_type, size_bytes, sha256, hash8, width, height, duration
                FROM media_items
                WHERE root=? AND missing_since IS NULL AND risk_state='normal'
                """,
                (str(root),),
            ).fetchall()
        ]
        by_id = {int(r["id"]): r for r in rows}
        transcripts_set = {
            int(r["media_id"])
            for r in conn.execute(
                """
                SELECT tr.media_id
                FROM media_transcripts tr
                JOIN media_items m ON m.id=tr.media_id
                WHERE m.root=? AND tr.text != ''
                """,
                (str(root),),
            ).fetchall()
        }
        if enable_perceptual:
            frame_rows = conn.execute(
                """
                SELECT s.media_id, s.representative_frame
                FROM media_timeline_segments s
                JOIN media_items m ON m.id=s.media_id
                WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
                  AND m.media_type='video' AND s.representative_frame != ''
                ORDER BY s.media_id, s.start_seconds
                """,
                (str(root),),
            ).fetchall()
            for frame_row in frame_rows:
                media_id = int(frame_row["media_id"])
                if len(frames_by_media[media_id]) < 3:
                    frames_by_media[media_id].append(str(frame_row["representative_frame"]))
        emb_rows = conn.execute(
            """
            SELECT e.media_id, e.model, e.dim, e.vector
            FROM media_embeddings e
            JOIN media_items m ON m.id=e.media_id
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal' AND e.kind='clip_image'
            """,
            (str(root),),
        ).fetchall()
        for erow in emb_rows:
            mid = int(erow["media_id"])
            media = by_id.get(mid)
            dim = int(erow["dim"] or 0)
            if media and dim > 0 and erow["vector"]:
                clip_rows_by_key[(str(media["media_type"]), str(erow["model"] or ""), dim)].append(
                    {"id": mid, "vector": erow["vector"], "media": media}
                )

    # Perform disk I/O (SHA256 / dhash) outside any SQLite write lock.
    for row in rows:
        path = Path(row["path"])
        if not path.exists():
            continue
        exact_sig = row.get("sha256")
        if not exact_sig and enable_quick_hash:
            exact_sig = sha256_file(path)
        if exact_sig:
            exact[f"{row['size_bytes']}:{exact_sig}"].append(row)
        if enable_perceptual and row["media_type"] == "photo":
            sig = dhash(path)
            if sig:
                photo_hashes.append((row, sig))
        elif enable_perceptual and row["media_type"] == "video":
            frame_hashes = []
            for frame in frames_by_media.get(int(row["id"]), []):
                sig = dhash(root / frame)
                if sig:
                    frame_hashes.append(sig)
            if frame_hashes:
                video_fingerprints["|".join(frame_hashes)].append(row)

    # At most six bit changes leave at least one of seven disjoint bands intact.
    perceptual_groups: dict[str, list[dict]] = {}
    if photo_hashes:
        uf = _UnionFind([int(r["id"]) for r, _ in photo_hashes])
        row_map = {int(r["id"]): (r, sig) for r, sig in photo_hashes}
        buckets: defaultdict[tuple[int, int], list[int]] = defaultdict(list)
        representatives: dict[int, int] = {}
        for row, sig in photo_hashes:
            mid = int(row["id"])
            value = int(sig, 16)
            if value in representatives:
                uf.union(representatives[value], mid)
                continue
            candidates = set()
            for band in range(7):
                mask = 1023 if band == 6 else 511
                bucket = buckets[band, (value >> (9 * band)) & mask]
                candidates.update(bucket)
                bucket.append(value)
            for other in candidates:
                if (value ^ other).bit_count() <= 6:
                    uf.union(mid, representatives[other])
            representatives[value] = mid
        grouped_ids: defaultdict[int, list[dict]] = defaultdict(list)
        for mid, (r, _sig) in row_map.items():
            grouped_ids[uf.find(mid)].append(r)
        for leader, items in grouped_ids.items():
            if len(items) >= 2:
                perceptual_groups[row_map[leader][1]] = items

    # Group visually near-duplicate items via cached OpenCLIP image vectors.
    visual_near_groups: dict[str, list[dict]] = {}
    for (media_type, model_name, dim), erows in clip_rows_by_key.items():
        if len(erows) < 2:
            continue
        thr = visual_threshold if media_type == "photo" else max(0.88, visual_threshold - 0.02)
        uf = _UnionFind([e["id"] for e in erows])
        for i, j in visual_pairs(erows, dim, thr):
            entry, other = erows[i], erows[j]
            if media_type == "video":
                dur_i = entry["media"].get("duration")
                dur_j = other["media"].get("duration")
                if dur_i and dur_j and abs(float(dur_i) - float(dur_j)) > 3.0:
                    continue
            uf.union(entry["id"], other["id"])
        comps: defaultdict[int, list[dict]] = defaultdict(list)
        for entry in erows:
            comps[uf.find(entry["id"])].append(entry["media"])
        for leader, items in comps.items():
            if len(items) >= 2:
                visual_near_groups[f"{media_type}:{model_name}:{leader}"] = items

    with connect() as conn:
        conn.execute(
            "DELETE FROM similarity_members WHERE media_id IN (SELECT id FROM media_items WHERE root=?)",
            (str(root),),
        )
        conn.execute(
            "DELETE FROM similarity_groups WHERE id NOT IN (SELECT DISTINCT group_id FROM similarity_members)"
        )
        groups = 0
        members = 0
        for kind, bucket in [
            ("exact", exact),
            ("image_phash", perceptual_groups),
            ("video_fingerprint", video_fingerprints),
            ("visual_near_dup", visual_near_groups),
        ]:
            for signature, items in bucket.items():
                if len(items) < 2:
                    continue
                ranked = sorted(items, key=lambda item: _rank_key(item, keep_strategy, transcripts_set))
                payload = []
                for index, item in enumerate(ranked):
                    payload.append(
                        (int(item["id"]), "keep" if index == 0 else "candidate", 1.0, item["relative_path"])
                    )
                upsert_similarity_group(
                    conn, kind, hashlib.sha256(str(root).encode()).hexdigest()[:16] + ":" + signature, payload
                )
                groups += 1
                members += len(payload)
        conn.execute(
            "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
            (
                "rebuild_similarity_index",
                f"groups={groups} members={members} perceptual={enable_perceptual} quick_hash={enable_quick_hash} root={root}",
            ),
        )
    return {
        "groups": groups,
        "members": members,
        "perceptual": enable_perceptual,
        "quick_hash": enable_quick_hash,
        "root": str(root),
    }


def similarity_groups(limit: int = 100) -> dict:
    with connect() as conn:
        groups = conn.execute(
            """
            SELECT g.id, g.kind, g.signature, g.score, COUNT(m.media_id) AS members
            FROM similarity_groups g
            JOIN similarity_members m ON m.group_id=g.id
            JOIN media_items i ON i.id=m.media_id
            WHERE i.root=? AND i.missing_since IS NULL AND i.risk_state='normal'
            GROUP BY g.id HAVING COUNT(*)>1
            ORDER BY members DESC, g.kind, g.id
            LIMIT ?
            """,
            (str(output_root()), limit),
        ).fetchall()
        out = []
        for group in groups:
            items = conn.execute(
                """
                SELECT m.role, m.score, m.detail, i.id, i.filename, i.relative_path, i.media_type, i.author, i.quality
                FROM similarity_members m
                JOIN media_items i ON i.id=m.media_id
                WHERE m.group_id=? AND i.root=? AND i.missing_since IS NULL AND i.risk_state='normal'
                ORDER BY CASE m.role WHEN 'keep' THEN 0 ELSE 1 END, i.size_bytes DESC
                """,
                (group["id"], str(output_root())),
            ).fetchall()
            data = dict(group)
            data["items"] = [dict(item) for item in items]
            out.append(data)
    return {"groups": out}
