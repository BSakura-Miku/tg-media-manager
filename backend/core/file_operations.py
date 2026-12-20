"""Durable, no-clobber moves. Uncertain outcomes always require reconciliation."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        result = hashlib.sha256()
        while block := handle.read(4 << 20):
            result.update(block)
        return result.hexdigest()


def checked(root: Path, path: Path) -> Path:
    root = root.resolve(strict=True)
    if path.is_symlink():
        raise ValueError("Refusing symbolic link")
    path = path.resolve()
    path.relative_to(root)
    if path == root:
        raise ValueError("Expected a file below the library")
    return path


@contextmanager
def journal(root: Path):
    if os.environ.get("APP_DB"):
        from backend.app import db

        db.init_db()
        conn = db.connect()
    else:
        folder = checked(root, root / "_MANIFESTS")
        folder.mkdir(exist_ok=True)
        conn = sqlite3.connect(checked(root, folder / "moves.sqlite3"), timeout=30)
        conn.row_factory = sqlite3.Row
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS file_moves (
                id INTEGER PRIMARY KEY, batch TEXT NOT NULL, library TEXT NOT NULL,
                source_root TEXT NOT NULL, destination_root TEXT NOT NULL,
                src TEXT NOT NULL, dst TEXT NOT NULL, sha256 TEXT NOT NULL,
                kind TEXT NOT NULL, state TEXT NOT NULL, media_id INTEGER,
                reverse_of INTEGER UNIQUE, created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS moves_batch ON file_moves(library, batch, state);
            CREATE INDEX IF NOT EXISTS moves_destination ON file_moves(dst, state);
            CREATE UNIQUE INDEX IF NOT EXISTS one_move_per_source ON file_moves(src) WHERE state='pending';
            CREATE UNIQUE INDEX IF NOT EXISTS one_move_per_target ON file_moves(dst) WHERE state='pending';
        """)
        if os.environ.get("APP_DB"):
            record = conn.execute("SELECT value FROM settings WHERE key=?", (f"library_id:{root}",)).fetchone()
            if record and (root / "_MANIFESTS/.tgmm-library").read_text().strip() != record[0]:
                raise OSError("Library identity mismatch")
        yield conn
    finally:
        conn.close()


def transfer(src, dst, expected):
    # link is atomic and refuses existing destinations, even on concurrent writes.
    try:
        os.link(src, dst)
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.ENOSYS, errno.EOPNOTSUPP):
            raise
        with src.open("rb") as source, dst.open("xb") as target:
            shutil.copyfileobj(source, target, 4 << 20)
            target.flush()
            os.fsync(target.fileno())
        shutil.copystat(src, dst)
        if digest(src) != expected:
            raise ValueError("Source changed while copying")
    if digest(dst) != expected:
        raise ValueError("Destination verification failed")
    src.unlink()


def finalize(conn, row):
    dst = Path(row["dst"])
    rel = str(dst.relative_to(row["destination_root"]))
    with conn:
        if row["media_id"] is not None:
            mid = row["media_id"]
            deleted = row["kind"] == "delete"
            state = (
                "deleted" if deleted else ("review" if rel.startswith("_REVIEW/NeedsManualCheck/") else "normal")
            )
            updated = conn.execute(
                """
                UPDATE media_items SET path=?, root=?, relative_path=?, normalized_path=?,
                    filename=?, sha256=?, missing_since=NULL, updated_at=CURRENT_TIMESTAMP,
                    risk_state=CASE WHEN risk_state='review' AND ?='normal' THEN 'review' ELSE ? END
                WHERE id=? AND path=?
            """,
                (
                    str(dst),
                    row["destination_root"],
                    rel,
                    rel,
                    dst.name,
                    row["sha256"],
                    state,
                    state,
                    mid,
                    row["src"],
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError("Media changed during operation")
            if deleted:
                conn.execute(
                    """INSERT OR REPLACE INTO media_tags(media_id,tag,category,source,state)
                    VALUES (?, 'Deleted','system','manual','confirmed')""",
                    (mid,),
                )
            elif row["reverse_of"]:
                conn.execute(
                    "DELETE FROM media_tags WHERE media_id=? AND tag='Deleted' AND source='manual'", (mid,)
                )
            conn.execute(
                "INSERT INTO media_operations(media_id,operation,detail) VALUES(?,?,?)", (mid, row["kind"], rel)
            )
        conn.execute("UPDATE file_moves SET state='done' WHERE id=?", (row["id"],))
        if row["reverse_of"]:
            conn.execute("UPDATE file_moves SET state='reversed' WHERE id=?", (row["reverse_of"],))


def move(
    root,
    src,
    dst,
    *,
    batch,
    source_root=None,
    destination_root=None,
    kind="move",
    reverse_of=None,
    expected=None,
    media_id=None,
):
    source_root = (source_root or root).resolve(strict=True)
    destination_root = (destination_root or root).resolve(strict=True)
    src = checked(source_root, src)
    dst = checked(destination_root, dst)
    if not src.is_file() or dst.exists():
        raise FileExistsError("Missing source or occupied destination")
    value = digest(src)
    if expected and value != expected:
        raise ValueError("File changed since previous operation")
    with journal(root) as conn:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM file_moves WHERE state='pending' AND library=? LIMIT 1", (str(root.resolve()),)
            ).fetchone():
                raise RuntimeError("Resolve unfinished moves before starting a new operation")
            if os.environ.get("APP_DB"):
                item = conn.execute(
                    "SELECT id,sha256,risk_state FROM media_items WHERE path=?", (str(src),)
                ).fetchone()
                if media_id is not None and (not item or item["id"] != media_id):
                    raise ValueError("Media identity changed")
                if item and item["sha256"] and item["sha256"] != value:
                    raise ValueError("Indexed media changed")
                if item and item["risk_state"] != "normal" and not reverse_of:
                    raise ValueError("Review or deleted media cannot be automatically moved")
                if conn.execute("SELECT 1 FROM media_items WHERE path=?", (str(dst),)).fetchone():
                    raise FileExistsError("Destination already indexed")
                media_id = item["id"] if item else None
            key = conn.execute(
                """INSERT INTO file_moves
                (batch,library,source_root,destination_root,src,dst,sha256,kind,state,media_id,reverse_of)
                VALUES(?,?,?,?,?,?,?,?,'pending',?,?)""",
                (
                    batch,
                    str(root.resolve()),
                    str(source_root),
                    str(destination_root),
                    str(src),
                    str(dst),
                    value,
                    kind,
                    media_id,
                    reverse_of,
                ),
            ).lastrowid
        row = conn.execute("SELECT * FROM file_moves WHERE id=?", (key,)).fetchone()
        dst.parent.mkdir(parents=True, exist_ok=True)
        transfer(src, dst, value)
        finalize(conn, row)
    return key


def reconcile(root, *, source_root=None):
    """Called under the library writer lock. Ambiguous copies are left untouched."""
    with journal(root) as conn:
        rows = conn.execute(
            "SELECT * FROM file_moves WHERE library=? AND state='pending'", (str(root.resolve()),)
        ).fetchall()
        for row in rows:
            src, dst = validate_paths(root, source_root, row)
            if not src.exists() and dst.is_file() and digest(dst) == row["sha256"]:
                finalize(conn, row)
            elif src.is_file() and not dst.exists() and digest(src) == row["sha256"]:
                with conn:
                    conn.execute(
                        "UPDATE file_moves SET state='cancelled', reverse_of=NULL WHERE id=?", (row["id"],)
                    )
            else:
                raise RuntimeError(f"Ambiguous file operation #{row['id']}; inspect both paths before retrying")
    return len(rows)


def validate_paths(root, source_root, row):
    allowed = {root.resolve(), (source_root or root).resolve()}
    if any(Path(row[key]) not in allowed for key in ("source_root", "destination_root")):
        raise ValueError("Move belongs to a different library")
    return (
        checked(Path(row["source_root"]), Path(row["src"])),
        checked(Path(row["destination_root"]), Path(row["dst"])),
    )


def undo(root, batch, *, source_root=None, limit=None, deleted_id=None):
    with journal(root) as conn:
        rows = conn.execute(
            """SELECT * FROM file_moves WHERE library=? AND batch=?
            AND state='done' AND reverse_of IS NULL ORDER BY id DESC""",
            (str(root.resolve()), batch),
        ).fetchall()
    if deleted_id is not None:
        rows = [row for row in rows if row["kind"] == "delete" and row["media_id"] == deleted_id]
    if not rows or (limit is not None and limit <= 0):
        raise ValueError("No reversible moves or invalid limit")
    reverse_batch = uuid4().hex
    for row in rows[:limit]:
        src, dst = validate_paths(root, source_root, row)
        move(
            root,
            dst,
            src,
            batch=reverse_batch,
            source_root=Path(row["destination_root"]),
            destination_root=Path(row["source_root"]),
            kind="restore",
            reverse_of=row["id"],
            expected=row["sha256"],
        )
    return len(rows[:limit])


@contextmanager
def writer(root: Path):
    import fcntl

    folder = checked(root, root / "_MANIFESTS")
    folder.mkdir(exist_ok=True)
    with checked(root, folder / ".tgmm-writer.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Library writer is already active") from exc
        yield
