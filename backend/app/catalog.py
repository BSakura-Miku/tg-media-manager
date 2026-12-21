from __future__ import annotations

from pathlib import Path

from backend.core import file_operations as operations

from .db import connect, init_db
from .sources import category_for_tag, output_root


def set_tag_feedback(media_id: int, tag: str, category: str, verdict: int, note: str = "") -> dict:
    init_db()
    tag = tag.strip()
    category = (category or category_for_tag(tag)).strip()
    if not tag:
        raise ValueError("tag is required")
    verdict = 1 if verdict > 0 else -1
    with connect() as conn:
        media = conn.execute(
            "SELECT id FROM media_items WHERE id=? AND root=? AND missing_since IS NULL AND risk_state='normal'",
            (media_id, str(output_root())),
        ).fetchone()
        if media is None:
            raise KeyError("media not found")
        conn.execute(
            """
            INSERT INTO tag_feedback (media_id, tag, category, verdict, note, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(media_id, tag, category) DO UPDATE SET
                verdict=excluded.verdict,
                note=excluded.note,
                updated_at=CURRENT_TIMESTAMP
            """,
            (media_id, tag, category, verdict, note.strip()),
        )
        if verdict > 0:
            conn.execute(
                """
                INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
                VALUES (?, ?, ?, 1.0, 'manual', 'confirmed')
                """,
                (media_id, tag, category),
            )
        else:
            conn.execute("UPDATE media_tags SET state='rejected' WHERE media_id=? AND tag=?", (media_id, tag))
        conn.execute(
            "INSERT INTO media_operations (media_id, operation, detail) VALUES (?, 'tag_feedback', ?)",
            (media_id, f"{tag}={verdict}"),
        )
    return {"ok": True, "media_id": media_id, "tag": tag, "category": category, "verdict": verdict}


def set_media_favorite(media_id: int, favorite: bool) -> dict:
    init_db()
    with connect() as conn:
        media = conn.execute(
            "SELECT id FROM media_items WHERE id=? AND root=? AND missing_since IS NULL AND risk_state='normal'",
            (media_id, str(output_root())),
        ).fetchone()
        if media is None:
            raise KeyError("media not found")
        if favorite:
            conn.execute(
                """
                INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
                VALUES (?, 'Favorite', 'system', 1.0, 'manual', 'confirmed')
                """,
                (media_id,),
            )
        else:
            conn.execute(
                "UPDATE media_tags SET state='rejected' WHERE media_id=? AND tag='Favorite' AND source='manual'",
                (media_id,),
            )
        conn.execute(
            "INSERT INTO media_operations (media_id, operation, detail) VALUES (?, 'favorite', ?)",
            (media_id, "on" if favorite else "off"),
        )
    return {"ok": True, "media_id": media_id, "favorite": favorite}


def add_manual_media_tag(media_id: int, tag: str, category: str = "") -> dict:
    init_db()
    tag = tag.strip()
    category = (category or category_for_tag(tag)).strip()
    if not tag:
        raise ValueError("tag is required")
    with connect() as conn:
        media = conn.execute(
            "SELECT id FROM media_items WHERE id=? AND root=? AND missing_since IS NULL AND risk_state='normal'",
            (media_id, str(output_root())),
        ).fetchone()
        if media is None:
            raise KeyError("media not found")
        conn.execute(
            """
            INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
            VALUES (?, ?, ?, 1.0, 'manual', 'confirmed')
            """,
            (media_id, tag, category),
        )
        conn.execute(
            "INSERT INTO media_operations (media_id, operation, detail) VALUES (?, 'manual_tag', ?)",
            (media_id, f"{category}:{tag}"),
        )
    return {"ok": True, "media_id": media_id, "tag": tag, "category": category}


def set_manual_author(media_id: int, author: str) -> dict:
    init_db()
    author = author.strip()[:120]
    with connect() as conn:
        media = conn.execute(
            "SELECT id, author FROM media_items WHERE id=? AND root=? AND missing_since IS NULL AND risk_state='normal'",
            (media_id, str(output_root())),
        ).fetchone()
        if media is None:
            raise KeyError("media not found")
        conn.execute(
            "UPDATE media_items SET author=?, manual_author=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (author, author, media_id),
        )
        conn.execute("UPDATE media_tags SET state='rejected' WHERE media_id=? AND category='author'", (media_id,))
        if author:
            conn.execute(
                """
                INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
                VALUES (?, ?, 'author', 1.0, 'manual', 'confirmed')
                """,
                (media_id, author),
            )
        conn.execute(
            "INSERT INTO media_operations (media_id, operation, detail) VALUES (?, 'manual_author', ?)",
            (media_id, author or "(clear)"),
        )
    return {"ok": True, "media_id": media_id, "author": author}


def soft_delete_media(media_id: int, *, exact_group: int | None = None) -> dict:
    init_db()
    root = output_root().resolve()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM media_items WHERE id=? AND root=? AND missing_since IS NULL AND risk_state='normal'",
            (media_id, str(output_root())),
        ).fetchone()
        if row is None:
            raise KeyError("media not found")
        media = dict(row)
    source = Path(media["path"]).resolve()
    try:
        source.relative_to(root)
    except ValueError as exc:
        raise ValueError("media path is outside library root") from exc
    if not source.exists():
        raise FileNotFoundError("media file missing")
    type_dir = (
        "Videos"
        if media.get("media_type") == "video"
        else "Photos"
        if media.get("media_type") == "photo"
        else "Other"
    )
    target_dir = root / "_REVIEW" / "Deleted" / type_dir
    from uuid import uuid4

    target = target_dir / source.name
    if target.exists():
        target = target_dir / f"{source.stem}_{media_id}_{uuid4().hex[:8]}{source.suffix}"
    batch = uuid4().hex
    with operations.writer(root):
        expected = None
        if exact_group is not None:
            with connect() as conn:
                keeper = conn.execute(
                    """SELECT k.path, g.signature FROM similarity_groups g
                       JOIN similarity_members a ON a.group_id=g.id AND a.role='candidate'
                       JOIN similarity_members b ON b.group_id=g.id AND b.role='keep'
                       JOIN media_items k ON k.id=b.media_id
                       WHERE g.id=? AND g.kind='exact' AND a.media_id=? AND k.root=?
                       AND k.risk_state='normal' AND k.missing_since IS NULL""",
                    (exact_group, media_id, str(output_root())),
                ).fetchone()
            if keeper is None:
                raise RuntimeError("Duplicate group changed. Refresh before cleaning.")
            keep_path = operations.checked(root, Path(keeper["path"]))
            expected = keeper["signature"].rsplit(":", 1)[-1]
            if (not keep_path.is_file() or keep_path.samefile(source) or
                    len(expected) != 64 or operations.digest(keep_path) != expected):
                raise RuntimeError("The original is missing or changed. Rebuild the duplicate index.")
        operations.move(root, source, target, batch=batch, kind="delete", media_id=media_id, expected=expected)
    return {"ok": True, "media_id": media_id, "path": str(target.relative_to(root)), "batch": batch}


def restore_media(media_id: int):
    root = output_root().resolve()
    with operations.writer(root), operations.journal(root) as conn:
        row = conn.execute(
            """SELECT batch FROM file_moves WHERE library=? AND media_id=?
            AND kind='delete' AND state='done' ORDER BY id DESC LIMIT 1""",
            (str(root), media_id),
        ).fetchone()
        if not row:
            raise ValueError("No verified delete record")
        operations.undo(root, row[0], deleted_id=media_id)
    return {"ok": True, "media_id": media_id}


def apply_media_exclusions(conn, clauses: list[str], terms: tuple[str, ...]) -> None:
    """Filter whole media IDs, including on the keyword fallback and count paths."""
    needles = tuple(dict.fromkeys(term.casefold() for term in terms if term))
    if not needles:
        return

    def excluded(*fields):
        text = " ".join(field for field in fields if field).casefold()
        return any(needle in text for needle in needles)

    conn.create_function("tgmm_excluded", -1, excluded, deterministic=True)
    clauses.extend([
        """NOT tgmm_excluded(m.filename, m.original_name, m.relative_path, m.author,
                              m.person, m.scene, m.source)""",
        """NOT EXISTS (SELECT 1 FROM media_tags t WHERE t.media_id=m.id
                       AND t.state!='rejected' AND tgmm_excluded(t.tag))""",
        """NOT EXISTS (SELECT 1 FROM media_transcripts tr WHERE tr.media_id=m.id
                       AND tgmm_excluded(tr.text))""",
        """NOT EXISTS (SELECT 1 FROM media_subtitle_chunks c WHERE c.media_id=m.id
                       AND tgmm_excluded(c.text))""",
        """NOT EXISTS (SELECT 1 FROM media_embeddings x WHERE x.media_id=m.id
                       AND x.kind IN ('text','subtitle','tag','bge_text','clip_image')
                       AND tgmm_excluded(x.text))""",
    ])


def media_query(
    q: str = "",
    media_type: str = "all",
    tag: str = "",
    author: str = "",
    face_group: str = "",
    favorite: str = "",
    has_subtitles: str = "",
    min_duration: float | None = None,
    max_duration: float | None = None,
    resolution: str = "",
    limit: int = 100,
    offset: int = 0,
    include_risk: bool = False,
    randomize: bool = False,
    random_seed: int = 0,
    after_id: int = 0,
    exclude_terms: tuple[str, ...] = (),
) -> dict:
    clauses = ["m.missing_since IS NULL", "m.risk_state!='deleted'"]
    params: list[object] = []
    clauses.append("m.root=?")
    params.append(str(output_root()))
    if not include_risk:
        clauses.append("m.risk_state='normal'")
    if media_type in {"photo", "video"}:
        clauses.append("m.media_type=?")
        params.append(media_type)
    if author:
        clauses.append("m.author LIKE ?")
        params.append(f"%{author}%")
    if tag:
        tag_terms = [item.strip() for item in tag.replace("，", ",").split(",") if item.strip()]
        for tag_term in tag_terms[:6]:
            clauses.append(
                "EXISTS (SELECT 1 FROM media_tags t WHERE t.media_id=m.id AND t.state != 'rejected' AND t.tag LIKE ?)"
            )
            params.append(f"%{tag_term}%")
    if face_group:
        clauses.append(
            "EXISTS (SELECT 1 FROM media_tags fg WHERE fg.media_id=m.id AND fg.state != 'rejected' AND (fg.tag=? OR fg.tag LIKE ? OR fg.category='face_group' AND fg.tag LIKE ?))"
        )
        params.extend([face_group, f"%{face_group}%", f"%{face_group}%"])
    if favorite in {"1", "true", "yes", "only"}:
        clauses.append(
            "EXISTS (SELECT 1 FROM media_tags fav WHERE fav.media_id=m.id AND fav.tag='Favorite' AND fav.state != 'rejected')"
        )
    elif favorite in {"0", "false", "no", "exclude"}:
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM media_tags fav WHERE fav.media_id=m.id AND fav.tag='Favorite' AND fav.state != 'rejected')"
        )
    if has_subtitles in {"1", "true", "yes", "only"}:
        clauses.append("EXISTS (SELECT 1 FROM media_transcripts tr WHERE tr.media_id=m.id AND tr.text != '')")
    elif has_subtitles in {"0", "false", "no", "missing"}:
        clauses.append("NOT EXISTS (SELECT 1 FROM media_transcripts tr WHERE tr.media_id=m.id AND tr.text != '')")
    if min_duration is not None:
        clauses.append("COALESCE(m.duration, 0) >= ?")
        params.append(float(min_duration))
    if max_duration is not None:
        clauses.append("COALESCE(m.duration, 0) <= ?")
        params.append(float(max_duration))
    if resolution:
        clauses.append("(m.resolution LIKE ? OR m.quality LIKE ?)")
        params.extend([f"%{resolution}%", f"%{resolution}%"])
    if q:
        clauses.append(
            "(m.filename LIKE ? OR m.original_name LIKE ? OR m.author LIKE ? OR m.person LIKE ? OR m.scene LIKE ? OR m.platform LIKE ? OR m.quality LIKE ? OR EXISTS (SELECT 1 FROM media_tags t WHERE t.media_id=m.id AND t.state!='rejected' AND t.tag LIKE ?) OR EXISTS (SELECT 1 FROM media_transcripts tr WHERE tr.media_id=m.id AND tr.text LIKE ?) "
            "OR (SELECT detail FROM media_operations WHERE media_id=m.id AND operation='vlm_caption' ORDER BY id DESC LIMIT 1) LIKE ?)"
        )
        like = f"%{q}%"
        params.extend([like] * 10)
    if randomize:
        seed = abs(int(random_seed or 0)) % 2147483647
        if seed == 0:
            seed = 1103515245
        shuffle = f"(((m.id * 1103515245) + {seed}) % 2147483647)"
        order = f"{shuffle}, m.id DESC"
    else:
        order = "m.mtime DESC, m.id DESC"
    with connect() as conn:
        if q:
            from .fulltext import restrict

            restrict(conn, q, clauses, params)
        apply_media_exclusions(conn, clauses, exclude_terms)
        where = f"WHERE {' AND '.join(clauses)}"
        total = int(conn.execute(f"SELECT COUNT(*) AS c FROM media_items m {where}", params).fetchone()["c"])
        if randomize and after_id:
            rank = ((after_id * 1103515245) + seed) % 2147483647
            where += f" AND ({shuffle}>? OR ({shuffle}=? AND m.id<?))"
            params.extend([rank, rank, after_id])
            offset = 0
        rows = conn.execute(
            f"""
            WITH page AS MATERIALIZED (
                SELECT m.id FROM media_items m {where}
                ORDER BY {order} LIMIT ? OFFSET ?
            )
            SELECT
                m.*,
                GROUP_CONCAT(t.tag, ',') AS tags,
                CASE WHEN EXISTS (
                    SELECT 1
                    FROM media_tags ft
                    WHERE ft.media_id=m.id
                      AND ft.tag='Favorite'
                      AND ft.state != 'rejected'
                ) THEN 1 ELSE 0 END AS favorite
            FROM page JOIN media_items m ON m.id=page.id
            LEFT JOIN media_tags t ON t.media_id=m.id AND t.state != 'rejected'
            GROUP BY m.id
            ORDER BY {order}
            """,
            [*params, limit, offset],
        ).fetchall()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "random_seed": random_seed if randomize else 0,
        "items": [dict(row) for row in rows],
    }
