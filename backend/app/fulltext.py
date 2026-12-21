"""Optional trigram accelerator. The canonical filters always check final matches."""

import sqlite3


def install(conn):
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5(body, tokenize='trigram')")
    except sqlite3.OperationalError as exc:
        if "no such module" in str(exc) or "no such tokenizer" in str(exc):
            return
        raise
    conn.execute("CREATE TABLE IF NOT EXISTS search_dirty (id INTEGER PRIMARY KEY)")
    conn.execute("DROP TRIGGER IF EXISTS dirty_media_items_UPDATE")
    for table, column in (("media_items", "id"), ("media_tags", "media_id"), ("media_transcripts", "media_id")):
        for action, alias in (("INSERT", "NEW"), ("DELETE", "OLD"), ("UPDATE", "NEW")):
            if table == "media_items" and action == "UPDATE":
                conn.execute(
                    """CREATE TRIGGER IF NOT EXISTS dirty_media_items_UPDATE
                    AFTER UPDATE OF filename, original_name, author, person, scene, platform, quality ON media_items
                    BEGIN INSERT INTO search_dirty(id) VALUES (NEW.id) ON CONFLICT DO NOTHING; END"""
                )
                continue
            conn.execute(f"""CREATE TRIGGER IF NOT EXISTS dirty_{table}_{action} AFTER {action} ON {table}
                BEGIN INSERT INTO search_dirty(id) VALUES ({alias}.{column}) ON CONFLICT DO NOTHING; END""")
    conn.execute("INSERT OR IGNORE INTO search_dirty SELECT id FROM media_items")


def enabled(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='media_fts'").fetchone())


def refresh(cancel=None):
    from .db import connect

    with connect() as conn:
        if not enabled(conn):
            return
        ceiling = conn.execute("SELECT MAX(id) FROM search_dirty").fetchone()[0]
        cursor = -1
        while ceiling and cursor < ceiling:
            if cancel and cancel():
                return
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                ids = [
                    row[0]
                    for row in conn.execute(
                        "SELECT id FROM search_dirty WHERE id>? AND id<=? ORDER BY id LIMIT 200", (cursor, ceiling)
                    )
                ]
                if not ids:
                    return
                cursor = ids[-1]
                conn.executemany("DELETE FROM media_fts WHERE rowid=?", [(i,) for i in ids])
                conn.execute(
                    """INSERT INTO media_fts(rowid,body)
                    SELECT m.id, m.filename||' '||m.original_name||' '||m.author||' '||m.person||' '||
                        m.scene||' '||m.platform||' '||m.quality||' '||COALESCE(tr.text,'')||' '||
                        COALESCE((SELECT detail FROM media_operations WHERE media_id=m.id AND operation='vlm_caption' ORDER BY id DESC LIMIT 1),'')||' '||
                        COALESCE((SELECT group_concat(tag, ' ') FROM media_tags WHERE media_id=m.id AND state!='rejected'),'')
                    FROM media_items m LEFT JOIN media_transcripts tr ON tr.media_id=m.id
                    WHERE m.id IN (SELECT id FROM search_dirty WHERE id BETWEEN ? AND ?)""",
                    (ids[0], cursor),
                )
                conn.execute("DELETE FROM search_dirty WHERE id BETWEEN ? AND ?", (ids[0], cursor))


def restrict(conn, query, clauses, params):
    if len(query) >= 3 and not any(s in query for s in ("%", "_", chr(0))) and enabled(conn):
        clauses.append(
            "m.id IN (SELECT rowid FROM media_fts WHERE media_fts MATCH ? UNION ALL SELECT id FROM search_dirty)"
        )
        params.append('"' + query.replace('"', '""') + '"')
