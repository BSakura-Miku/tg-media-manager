from __future__ import annotations

import hashlib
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


def rebuild_similarity_index(root: Path | None = None) -> dict:
    init_db()
    root = root or output_root()
    enable_perceptual = os.environ.get("ENABLE_PERCEPTUAL_HASH", "false").lower() in {"1", "true", "yes", "on"}
    enable_quick_hash = os.environ.get("ENABLE_QUICK_HASH", "false").lower() in {"1", "true", "yes", "on"}
    exact: defaultdict[str, list[dict]] = defaultdict(list)
    perceptual: defaultdict[str, list[dict]] = defaultdict(list)
    video_fingerprints: defaultdict[str, list[dict]] = defaultdict(list)
    frames_by_media: defaultdict[int, list[str]] = defaultdict(list)
    with connect() as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                "SELECT id, path, relative_path, media_type, size_bytes, sha256, hash8 FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal'",
                (str(root),),
            ).fetchall()
        ]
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
                perceptual[sig].append(row)
        elif enable_perceptual and row["media_type"] == "video":
            frame_hashes = []
            for frame in frames_by_media.get(int(row["id"]), []):
                sig = dhash(root / frame)
                if sig:
                    frame_hashes.append(sig)
            if frame_hashes:
                video_fingerprints["|".join(frame_hashes)].append(row)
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
            ("image_phash", perceptual),
            ("video_fingerprint", video_fingerprints),
        ]:
            for signature, items in bucket.items():
                if len(items) < 2:
                    continue
                ranked = sorted(items, key=lambda item: (-int(item.get("size_bytes") or 0), item["relative_path"]))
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
