"""Transactional tag edits. Optional tables are created on the first MCP write."""

import json
from uuid import uuid4

from .db import connect
from .sources import output_root


def require_visible(conn, root, mid):
    if (
        type(mid) is not int
        or mid <= 0
        or not conn.execute(
            """SELECT 1 FROM media_items WHERE root=? AND id=? AND risk_state='normal'
           AND missing_since IS NULL""",
            (root, mid),
        ).fetchone()
    ):
        raise ValueError("Media item unavailable")


def _protected(conn, mid, tag):
    return (
        tag == "Favorite"
        or conn.execute(
            """SELECT 1 FROM media_tags WHERE media_id=? AND tag=?
           AND (source='manual' OR state='rejected' OR category IN ('system','risk','face_group'))
           UNION ALL SELECT 1 FROM tag_feedback WHERE media_id=? AND tag=? AND verdict<0""",
            (mid, tag, mid, tag),
        ).fetchone()
        is not None
    )


def _get(conn, key):
    row = conn.execute(
        """SELECT category,confidence,state,created_at FROM media_tags
           WHERE media_id=? AND tag=? AND source=?""",
        key,
    ).fetchone()
    return list(row) if row else None


def _mark(conn, mid):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='search_dirty'").fetchone():
        conn.execute("INSERT OR IGNORE INTO search_dirty VALUES (?)", (mid,))


def _install(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS mcp_batches(
        seq INTEGER PRIMARY KEY, batch_id TEXT NOT NULL UNIQUE, root TEXT NOT NULL,
        reverted INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS mcp_changes(
        batch INTEGER REFERENCES mcp_batches(seq), media_id INTEGER NOT NULL,
        tag TEXT NOT NULL, source TEXT NOT NULL, before_json TEXT, after_json TEXT,
        PRIMARY KEY(batch,media_id,tag,source))""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_mcp_change_key
                    ON mcp_changes(media_id,tag,source,batch)""")


def _rollback(conn, root, batch_id):
    batch = conn.execute("SELECT * FROM mcp_batches WHERE batch_id=? AND root=?", (batch_id, root)).fetchone()
    if not batch:
        raise ValueError("Unknown batch or no safe rollback journal")
    result = {"ok": True, "batch_id": batch_id, "removed_tags": 0, "restored_tags": 0, "removed_captions": 0}
    if batch["reverted"]:
        return result
    seq = batch["seq"]
    for row in conn.execute("SELECT * FROM mcp_changes WHERE batch=?", (seq,)).fetchall():
        mid, tag, source = row["media_id"], row["tag"], row["source"]
        require_visible(conn, root, mid)
        before, after = json.loads(row["before_json"]), json.loads(row["after_json"])
        if source == "@caption":
            cur = conn.execute(
                """DELETE FROM media_operations WHERE id=? AND media_id=?
                                  AND operation='vlm_caption' AND detail=?""",
                (int(tag), mid, after),
            )
            if cur.rowcount != 1:
                raise ValueError("Caption changed after batch")
            result["removed_captions"] += 1
        else:
            key = (mid, tag, source)
            later = conn.execute(
                """SELECT 1 FROM mcp_changes c JOIN mcp_batches b ON b.seq=c.batch
                WHERE c.media_id=? AND c.tag=? AND c.source=? AND c.batch>? AND b.reverted=0""",
                (*key, seq),
            ).fetchone()
            if later or _get(conn, key) != after or (before and _protected(conn, mid, tag)):
                raise ValueError("Tag changed since batch. Resolve later edits first.")
            if before:
                conn.execute(
                    """INSERT OR REPLACE INTO media_tags
                    (media_id,tag,source,category,confidence,state,created_at) VALUES (?,?,?,?,?,?,?)""",
                    (*key, *before),
                )
                result["restored_tags"] += 1
            else:
                conn.execute("DELETE FROM media_tags WHERE media_id=? AND tag=? AND source=?", key)
                result["removed_tags"] += 1
        _mark(conn, mid)
    conn.execute("UPDATE mcp_batches SET reverted=1 WHERE seq=?", (seq,))
    conn.execute("INSERT INTO media_operations(operation,detail) VALUES ('mcp_rollback',?)", (json.dumps(result),))
    return result


def _label(raw):
    if not isinstance(raw, str) or not 1 <= len(raw.strip()) <= 48:
        raise ValueError("Expected a non-empty tag of at most 48 characters")
    return raw.strip()


def apply_batch(name, args):
    root = str(output_root())
    batch_id = args.get("batch_id", "" if name == "rollback_mcp_batch" else uuid4().hex)
    if not isinstance(batch_id, str) or not 1 <= len(batch_id.strip()) <= 64:
        raise ValueError("Invalid batch ID")
    batch_id = batch_id.strip()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _install(conn)
        if name == "rollback_mcp_batch":
            return _rollback(conn, root, batch_id)
        if conn.execute("SELECT 1 FROM mcp_batches WHERE batch_id=?", (batch_id,)).fetchone():
            raise ValueError("Duplicate batch ID")
        seq = conn.execute("INSERT INTO mcp_batches(batch_id,root) VALUES (?,?)", (batch_id, root)).lastrowid
        touched = {}
        captions = 0
        ids = set()
        migrated = 0
        if name == "batch_update_tags":
            items = args.get("items")
            if not isinstance(items, list) or not 1 <= len(items) <= 100:
                raise ValueError("Expected 1–100 items")
            for entry in items:
                if not isinstance(entry, dict):
                    raise ValueError("Invalid entry")
                mid = entry.get("media_id")
                require_visible(conn, root, mid)
                ids.add(mid)
                state = entry.get("state", "confirmed")
                category = _label(entry.get("category", "mcp_curated"))
                tags = entry.get("tags", [])
                if state not in ("pending", "confirmed") or category in (
                    "risk",
                    "system",
                    "face_group",
                    "author_candidate",
                ):
                    raise ValueError("Invalid tag state or category")
                if not isinstance(tags, list) or len(tags) > 30:
                    raise ValueError("Expected up to 30 tags")
                for raw in tags:
                    tag = _label(raw)
                    if _protected(conn, mid, tag):
                        continue
                    key = (mid, tag, "mcp")
                    touched.setdefault(key, _get(conn, key))
                    conn.execute(
                        """INSERT OR REPLACE INTO media_tags
                        (media_id,tag,source,category,confidence,state) VALUES (?,?,?, ?,1,?)""",
                        (*key, category, state),
                    )
                caption = entry.get("caption", "")
                if not isinstance(caption, str) or len(caption) > 500:
                    raise ValueError("Invalid caption")
                if caption.strip():
                    op = conn.execute(
                        """INSERT INTO media_operations(media_id,operation,detail)
                                        VALUES (?,'vlm_caption',?)""",
                        (mid, caption.strip()),
                    ).lastrowid
                    conn.execute(
                        "INSERT INTO mcp_changes VALUES (?,?,?,'@caption','null',?)",
                        (seq, mid, str(op), json.dumps(caption.strip())),
                    )
                    captions += 1
                    _mark(conn, mid)
        elif name == "merge_tags":
            sources = args.get("source_tags")
            target = _label(args.get("target_tag"))
            if not isinstance(sources, list) or not 1 <= len(sources) <= 50:
                raise ValueError("Expected 1–50 source tags")
            for tag in sorted({_label(t) for t in sources} - {target}):
                rows = conn.execute(
                    """SELECT t.* FROM media_tags t JOIN media_items m ON m.id=t.media_id
                    WHERE m.root=? AND m.risk_state='normal' AND m.missing_since IS NULL AND t.tag=?
                    AND t.source!='manual' AND t.state!='rejected' ORDER BY t.media_id,t.source""",
                    (root, tag),
                ).fetchall()
                for row in rows:
                    mid, source = row["media_id"], row["source"]
                    if _protected(conn, mid, tag) or _protected(conn, mid, target):
                        continue
                    ids.add(mid)
                    old, new = (mid, tag, source), (mid, target, source)
                    touched[old] = _get(conn, old)
                    if _get(conn, new) is None:
                        touched.setdefault(new, None)
                        conn.execute(
                            """INSERT INTO media_tags(media_id,tag,source,category,confidence,state)
                                        VALUES (?,?,?,?,?,?)""",
                            (*new, row["category"], row["confidence"], row["state"]),
                        )
                    conn.execute("DELETE FROM media_tags WHERE media_id=? AND tag=? AND source=?", old)
                    migrated += 1
        else:
            raise ValueError("Unknown operation")
        for key, before in touched.items():
            conn.execute(
                "INSERT INTO mcp_changes VALUES (?,?,?,?,?,?)",
                (seq, *key, json.dumps(before), json.dumps(_get(conn, key))),
            )
        result = dict(
            batch_id=batch_id,
            media_ids=sorted(ids),
            tags_added=len(touched) if not migrated else 0,
            captions_added=captions,
            migrated=migrated,
        )
        conn.execute(
            "INSERT INTO media_operations(operation,detail) VALUES (?,?)",
            ("mcp_merge_tags" if name == "merge_tags" else "mcp_batch", json.dumps(result)),
        )
        return {"ok": True, **result}
