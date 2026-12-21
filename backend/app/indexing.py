from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections import defaultdict
from pathlib import Path

from backend.core import file_operations as operations
from backend.core.tg_media_library import flags_for

from .db import connect, get_settings, init_db, snapshot

try:
    from PIL import Image
except Exception:
    Image = None
from .sources import (
    CancelCheck,
    ProgressCallback,
    SourceIndex,
    check_library,
    infer_author_from_path,
    infer_source_from_path,
    iter_media_files,
    looks_like_normalized_media_name,
    output_root,
    parse_filename,
    safe_relative,
    tags_for,
    trace_original_source,
)
from .vision import import_vision_outputs


def upsert_media(
    conn, root: Path, path: Path, media_type: str, manifest: dict, applied: dict,
    index=None, signature="", *, file_stat: os.stat_result | None = None,
) -> int:
    stat = file_stat if file_stat is not None else path.stat()
    rel_path = safe_relative(root, path)
    parsed = parse_filename(path.name, path)
    width = int(float(manifest["width"])) if manifest.get("width") else None
    height = int(float(manifest["height"])) if manifest.get("height") else None
    duration = float(manifest["duration"]) if manifest.get("duration") else None
    existing = conn.execute("SELECT * FROM media_items WHERE path=?", (str(path),)).fetchone()
    same = (
        existing is not None
        and existing["size_bytes"] == stat.st_size
        and (
            existing["mtime_ns"] == stat.st_mtime_ns
            if existing["mtime_ns"] is not None
            else existing["mtime"] == stat.st_mtime
        )
    )
    if existing and not same and existing["sha256"]:
        if sha256_file(path) == existing["sha256"]:
            same = True
        else:
            # Keep all user data with the old identity when a pathname is reused.
            old_path = str(root / "_MANIFESTS" / "missing" / str(existing["id"]))
            conn.execute(
                """UPDATE media_items SET path=?,missing_since=CURRENT_TIMESTAMP
                         WHERE id=?""",
                (old_path, existing["id"]),
            )
            conn.execute(
                "INSERT INTO media_operations(media_id,operation,detail) VALUES(?, 'replaced', ?)",
                (existing["id"], rel_path),
            )
            existing = None
            manifest, applied = {}, {}
            width = height = duration = None
    sha256 = existing["sha256"] if same else ""
    quick = manifest.get("hash") or (existing["quick_hash"] if same else "")
    hash8 = manifest.get("hash8") or (existing["hash8"] if same else "") or quick[:8] or sha256[:8]
    original_trace = trace_original_source(root, rel_path, sha256, hash8, path.name, index)
    traced_original = (
        original_trace.get("display_original_name")
        or manifest.get("original_name")
        or Path(applied.get("original_path", "")).name
        or path.name
    )
    existing_original = str(existing["original_name"] or "") if existing is not None else ""
    if existing_original and not looks_like_normalized_media_name(existing_original):
        original_name = existing_original
    elif existing_original and (not traced_original or looks_like_normalized_media_name(traced_original)):
        original_name = existing_original
    else:
        original_name = traced_original
    if same:
        width = width if width is not None else existing["width"]
        height = height if height is not None else existing["height"]
        duration = duration if duration is not None else existing["duration"]
    resolution = (
        parsed.get("resolution")
        or (f"{width}x{height}" if width and height else "")
        or (existing["resolution"] if existing is not None else "")
    )
    author = infer_author_from_path(root, path) or manifest.get("canonical_actor", "") or parsed.get("author", "")
    manual = existing["manual_author"] if existing else None
    if manual is not None:
        author = manual
    state = parsed["risk_state"]
    if (
        rel_path.startswith("_REVIEW/NeedsManualCheck/")
        or "needs_age_review" in manifest.get("flags", "")
        or "needs_age_review" in flags_for(original_name)
        or (existing and existing["risk_state"] == "review")
    ):
        state = "review"
    if rel_path.startswith("_REVIEW/Deleted/") or (existing and existing["risk_state"] == "deleted"):
        state = "deleted"
    source = infer_source_from_path(root, path)
    row = {
        "path": str(path),
        "root": str(root),
        "relative_path": rel_path,
        "filename": path.name,
        "original_name": original_name,
        "ext": path.suffix.lower(),
        "media_type": media_type,
        "size_bytes": stat.st_size,
        "mtime": stat.st_mtime,
        "sha256": sha256,
        "hash8": hash8,
        "width": width,
        "height": height,
        "duration": duration,
        "resolution": resolution,
        "author": author,
        "person": parsed.get("person", ""),
        "platform": parsed.get("platform", ""),
        "series": parsed.get("series", ""),
        "code": parsed.get("code", ""),
        "scene": parsed.get("scene", ""),
        "quality": parsed.get("quality", ""),
        "source": source,
        "normalized_path": rel_path,
        "risk_state": state,
        "missing_since": None,
        "mtime_ns": stat.st_mtime_ns,
        "quick_hash": quick,
        "index_signature": signature,
    }
    columns = list(row.keys())
    placeholders = ",".join("?" for _ in columns)
    update = ",".join(f"{col}=excluded.{col}" for col in columns if col != "path")
    update += ",updated_at=CURRENT_TIMESTAMP"
    conn.execute(
        f"INSERT INTO media_items ({','.join(columns)}) VALUES ({placeholders}) ON CONFLICT(path) DO UPDATE SET {update}",
        [row[col] for col in columns],
    )
    media_id = int(conn.execute("SELECT id FROM media_items WHERE path=?", (str(path),)).fetchone()["id"])
    conn.execute("DELETE FROM media_tags WHERE media_id=? AND source IN ('filename', 'path')", (media_id,))
    tag_rows = tags_for(path.name, rel_path, parsed)
    if author and manual is None:
        tag_rows.append(
            {"tag": author, "category": "author", "confidence": 1.0, "source": "path", "state": "confirmed"}
        )
    for item in tag_rows:
        conn.execute(
            """
            INSERT OR REPLACE INTO media_tags (media_id, tag, category, confidence, source, state)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (media_id, item["tag"], item["category"], item["confidence"], item["source"], item["state"]),
        )
    return media_id


def rebuild_metadata_index(
    root: Path | None = None,
    progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
    *,
    allow_shrink: bool = False,
) -> dict:
    init_db()
    root = root or output_root()
    with operations.writer(root):
        operations.reconcile(
            root, source_root=Path(get_settings().get("media_root") or os.getenv("MEDIA_ROOT") or root)
        )
        return _rebuild(root, progress, cancel_check, allow_shrink=allow_shrink)


def reconcile_renames(root, entries):
    """Match only unambiguous, fully hashed external renames."""
    with connect() as conn:
        old = {
            r["path"]: r
            for r in conn.execute(
                "SELECT id,path,size_bytes,sha256,risk_state FROM media_items WHERE root=?", (str(root),)
            )
        }
    paths = {str(path) for path, _ in entries}
    missing = defaultdict(list)
    for name in old.keys() - paths:
        row = old[name]
        if row["sha256"] and row["risk_state"] == "normal":
            missing[(row["size_bytes"], row["sha256"])].append(row)
    if not missing:
        return
    candidates = defaultdict(list)
    sizes = {k[0] for k in missing}
    for name in paths - old.keys():
        path = Path(name)
        try:
            size = path.stat().st_size
            if size in sizes:
                candidates[(size, sha256_file(path))].append(path)
        except FileNotFoundError:
            continue
    with connect() as conn:
        for key, rows in missing.items():
            if len(rows) != 1 or len(candidates[key]) != 1:
                continue
            row, path = rows[0], candidates[key][0]
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            conn.execute(
                """UPDATE media_items SET path=?,mtime=?,mtime_ns=?,relative_path=?,filename=?
                         WHERE id=? AND path=?""",
                (
                    str(path),
                    stat.st_mtime,
                    stat.st_mtime_ns,
                    str(path.relative_to(root)),
                    path.name,
                    row["id"],
                    row["path"],
                ),
            )
            conn.execute(
                "INSERT INTO media_operations(media_id,operation,detail) VALUES(?, 'external_rename', ?)",
                (row["id"], str(path.relative_to(root))),
            )


def _check_scan_count(previous: int, total: int, *, allow_shrink: bool = False) -> str:
    if previous and not total:
        raise RuntimeError("Scan count dropped to zero in an indexed library; verify the mount before retrying")
    if previous and total < previous * 0.75:
        if allow_shrink:
            return f"Scan count dropped from {previous} to {total}; proceeded because allow_shrink=True"
        raise RuntimeError("Scan count dropped by more than 25%; verify mount before reconciliation")
    return ""


def _rebuild(root, progress, cancel_check, *, allow_shrink: bool = False):
    with connect() as conn:
        previous = conn.execute(
            "SELECT COUNT(*) FROM media_items WHERE root=? AND missing_since IS NULL", (str(root),)
        ).fetchone()[0]
    identity = check_library(root, previous)
    sources = SourceIndex(root)
    indexed = 0
    started = time.time()
    entries = list(iter_media_files(root))
    total = len(entries)
    warnings: list[str] = []
    shrink_warning = _check_scan_count(previous, total, allow_shrink=allow_shrink)
    if shrink_warning:
        warnings.append(shrink_warning)
    if previous:
        day = time.strftime("%Y-%m-%d")
        if get_settings().get("snapshot_day") != day:
            from .db import save_settings

            snapshot(day)
            save_settings({"snapshot_day": day})
    reconcile_renames(root, entries)
    with connect() as conn:
        signatures = dict(
            conn.execute(
                """SELECT path,index_signature FROM media_items
            WHERE root=? AND missing_since IS NULL""",
                (str(root),),
            )
        )
    changed = 0
    if progress:
        progress("index-metadata", 0, total, "")
    seen_paths: set[str] = set()
    batch_size = 100
    for batch_start in range(0, total, batch_size):
        if cancel_check and cancel_check():
            with connect() as conn:
                conn.execute(
                    "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
                    ("rebuild_metadata_index_cancelled", f"indexed={indexed}/{total} root={root}"),
                )
            return {
                "indexed": indexed,
                "total": total,
                "cancelled": True,
                "root": str(root),
                "elapsed_seconds": round(time.time() - started, 3),
            }
        batch = entries[batch_start : batch_start + batch_size]
        last_rel_path = ""
        with connect() as conn:
            for path, media_type in batch:
                rel_path = safe_relative(root, path)
                applied = sources.moves.get(rel_path, {})
                manifest = sources.originals.get(applied.get("original_path", rel_path), {})
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    continue
                fingerprint = (rel_path, stat.st_size, stat.st_mtime_ns, manifest, applied)
                signature = hashlib.sha256(repr(fingerprint).encode()).hexdigest()
                if signatures.get(str(path)) != signature:
                    upsert_media(
                        conn, root, path, media_type, manifest, applied, sources, signature, file_stat=stat
                    )
                    changed += 1
                seen_paths.add(str(path))
                indexed += 1
                last_rel_path = rel_path
        if progress:
            progress("index-metadata", indexed, total, last_rel_path)
    # Files can disappear between enumeration and processing. Recheck before hiding anything.
    post_warning = _check_scan_count(previous, len(seen_paths), allow_shrink=allow_shrink)
    if post_warning and post_warning not in warnings:
        warnings.append(post_warning)
    with connect() as conn:
        if check_library(root, previous) != identity:
            raise RuntimeError("Library changed during scan")
        if seen_paths:
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS scan_seen_paths (path TEXT PRIMARY KEY)")
            conn.execute("DELETE FROM scan_seen_paths")
            conn.executemany(
                "INSERT OR IGNORE INTO scan_seen_paths(path) VALUES (?)", ((path,) for path in seen_paths)
            )
            conn.execute(
                """
                UPDATE media_items SET missing_since=COALESCE(missing_since,CURRENT_TIMESTAMP)
                WHERE root=?
                  AND NOT EXISTS (SELECT 1 FROM scan_seen_paths seen WHERE seen.path=media_items.path)
                """,
                (str(root),),
            )
        conn.execute(
            "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
            ("rebuild_metadata_index", f"indexed={indexed} root={root}"),
        )
    vision = import_vision_outputs(root, progress=progress, cancel_check=cancel_check)
    if vision.get("cancelled"):
        return {
            "indexed": indexed,
            "total": total,
            "vision": vision,
            "cancelled": True,
            "root": str(root),
            "elapsed_seconds": round(time.time() - started, 3),
        }
    if progress:
        progress("index-metadata", total, total, "")
    return {
        "indexed": indexed,
        "changed": changed,
        "unchanged": indexed - changed,
        "disappeared": total - indexed,
        "total": total,
        "vision": vision,
        "warnings": warnings,
        "root": str(root),
        "elapsed_seconds": round(time.time() - started, 3),
    }


def parse_frame_rate(value: str) -> float | None:
    if not value:
        return None
    if "/" in value:
        left, right = value.split("/", 1)
        try:
            denominator = float(right)
            if denominator:
                return round(float(left) / denominator, 4)
        except Exception:
            return None
    try:
        return round(float(value), 4)
    except Exception:
        return None


def probe_photo_metadata(path: Path) -> dict:
    if Image is None:
        return {"probe_status": "failed", "probe_error": "Pillow is not available"}
    with Image.open(path) as image:
        width, height = image.size
        return {
            "width": int(width),
            "height": int(height),
            "duration": None,
            "resolution": f"{int(width)}x{int(height)}",
            "codec": "",
            "frame_rate": None,
            "bit_rate": None,
            "container": (image.format or path.suffix.lstrip(".")).lower(),
            "probe_status": "ok",
            "probe_error": "",
        }


def probe_video_metadata(path: Path, timeout: int = 30) -> dict:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if result.returncode != 0:
        return {
            "probe_status": "failed",
            "probe_error": (result.stderr or result.stdout or "ffprobe failed")[-500:],
        }
    payload = json.loads(result.stdout or "{}")
    video_stream = next(
        (stream for stream in payload.get("streams", []) if stream.get("codec_type") == "video"), {}
    )
    fmt = payload.get("format", {})
    width = int(video_stream.get("width") or 0) or None
    height = int(video_stream.get("height") or 0) or None
    duration_value = fmt.get("duration") or video_stream.get("duration")
    try:
        duration = float(duration_value) if duration_value not in (None, "", "N/A") else None
    except Exception:
        duration = None
    bit_rate_value = fmt.get("bit_rate") or video_stream.get("bit_rate")
    try:
        bit_rate = int(float(bit_rate_value)) if bit_rate_value not in (None, "", "N/A") else None
    except Exception:
        bit_rate = None
    return {
        "width": width,
        "height": height,
        "duration": duration,
        "resolution": f"{width}x{height}" if width and height else "",
        "codec": video_stream.get("codec_name") or "",
        "frame_rate": parse_frame_rate(
            video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or ""
        ),
        "bit_rate": bit_rate,
        "container": fmt.get("format_name") or path.suffix.lstrip("."),
        "probe_status": "ok" if width or height or duration else "partial",
        "probe_error": "",
    }


def probe_media_metadata(path: Path, media_type: str) -> dict:
    try:
        if media_type == "photo":
            return probe_photo_metadata(path)
        if media_type == "video":
            return probe_video_metadata(path)
    except subprocess.TimeoutExpired:
        return {"probe_status": "failed", "probe_error": "ffprobe timeout"}
    except Exception as exc:
        return {"probe_status": "failed", "probe_error": str(exc)[:500]}
    return {"probe_status": "skipped", "probe_error": "unsupported media type"}


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def backfill_media_hashes(
    root: Path | None = None,
    limit: int | None = None,
    progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict:
    """Incrementally fill full SHA256/hash8 for media that do not have both values."""
    init_db()
    root = root or output_root()
    sql = """
        SELECT id, path, sha256, hash8
        FROM media_items
        WHERE root=? AND missing_since IS NULL AND risk_state='normal' AND (sha256='' OR hash8='')
        ORDER BY id
    """
    params: list[object] = [str(root)]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(max(0, int(limit)))
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    total = len(rows)
    processed = updated = failed = 0
    if progress:
        progress("hash-backfill", 0, total, "")
    for row in rows:
        if cancel_check and cancel_check():
            return {
                "ok": False,
                "cancelled": True,
                "processed": processed,
                "total": total,
                "updated": updated,
                "failed": failed,
                "root": str(root),
            }
        path = Path(row["path"])
        processed += 1
        try:
            digest = str(row["sha256"] or "") or sha256_file(path)
            short = str(row["hash8"] or "") or digest[:8]
            with connect() as conn:
                conn.execute(
                    "UPDATE media_items SET sha256=?, hash8=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (digest, short, int(row["id"])),
                )
            updated += 1
        except OSError:
            failed += 1
        if progress and (processed == total or processed % 25 == 0):
            progress("hash-backfill", processed, total, safe_relative(root, path))
    return {
        "ok": failed == 0,
        "processed": processed,
        "total": total,
        "updated": updated,
        "failed": failed,
        "root": str(root),
    }


def backfill_media_metadata(
    root: Path | None = None,
    limit: int | None = None,
    only_missing: bool = True,
    progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict:
    init_db()
    root = root or output_root()
    params: list[object] = [str(root)]
    where = "root=? AND missing_since IS NULL AND risk_state='normal'"
    if only_missing:
        where += """
            AND (
                width IS NULL
                OR height IS NULL
                OR resolution=''
                OR (media_type='video' AND (duration IS NULL OR duration <= 0))
                OR sha256=''
                OR hash8=''
            )
        """
    sql = f"""
        SELECT id, path, media_type, width, height, duration, resolution, sha256, hash8
        FROM media_items
        WHERE {where}
        ORDER BY id
    """
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    total = len(rows)
    processed = 0
    updated = 0
    failed = 0
    skipped = 0
    hashed = 0
    hash_failed = 0
    started = time.time()
    if progress:
        progress("metadata-backfill", 0, total, "")
    for row in rows:
        if cancel_check and cancel_check():
            return {
                "ok": False,
                "cancelled": True,
                "processed": processed,
                "total": total,
                "updated": updated,
                "failed": failed,
                "skipped": skipped,
                "root": str(root),
                "elapsed_seconds": round(time.time() - started, 3),
            }
        media_id = int(row["id"])
        path = Path(row["path"])
        media_type = row["media_type"]
        processed += 1
        needs_probe = (
            row["width"] is None
            or row["height"] is None
            or not row["resolution"]
            or (media_type == "video" and (row["duration"] is None or float(row["duration"] or 0) <= 0))
        )
        if not path.exists():
            failed += 1
            meta = {"probe_status": "failed", "probe_error": "file missing"}
        elif needs_probe:
            meta = probe_media_metadata(path, media_type)
            if meta.get("probe_status") in {"ok", "partial"}:
                updated += 1
            elif meta.get("probe_status") == "skipped":
                skipped += 1
            else:
                failed += 1
        else:
            meta = {"probe_status": "unchanged", "probe_error": ""}
        sha256 = str(row["sha256"] or "")
        hash8 = str(row["hash8"] or "")
        if path.exists() and (not sha256 or not hash8):
            try:
                sha256 = sha256 or sha256_file(path)
                hash8 = hash8 or sha256[:8]
                hashed += 1
            except OSError:
                hash_failed += 1
        width = meta.get("width")
        height = meta.get("height")
        duration = meta.get("duration")
        resolution = meta.get("resolution") or (f"{width}x{height}" if width and height else "")
        with connect() as conn:
            if needs_probe:
                conn.execute(
                    """
                INSERT INTO media_metadata (
                    media_id, width, height, duration, resolution, codec, frame_rate,
                    bit_rate, container, probe_status, probe_error, probed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(media_id) DO UPDATE SET
                    width=excluded.width,
                    height=excluded.height,
                    duration=excluded.duration,
                    resolution=excluded.resolution,
                    codec=excluded.codec,
                    frame_rate=excluded.frame_rate,
                    bit_rate=excluded.bit_rate,
                    container=excluded.container,
                    probe_status=excluded.probe_status,
                    probe_error=excluded.probe_error,
                    probed_at=CURRENT_TIMESTAMP
                """,
                    (
                        media_id,
                        width,
                        height,
                        duration,
                        resolution,
                        meta.get("codec") or "",
                        meta.get("frame_rate"),
                        meta.get("bit_rate"),
                        meta.get("container") or "",
                        meta.get("probe_status") or "failed",
                        meta.get("probe_error") or "",
                    ),
                )
            if meta.get("probe_status") in {"ok", "partial"}:
                conn.execute(
                    """
                    UPDATE media_items
                    SET width=COALESCE(?, width),
                        height=COALESCE(?, height),
                        duration=COALESCE(?, duration),
                        resolution=CASE WHEN ? != '' THEN ? ELSE resolution END,
                        updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (width, height, duration, resolution, resolution, media_id),
                )
            if sha256 != str(row["sha256"] or "") or hash8 != str(row["hash8"] or ""):
                conn.execute(
                    "UPDATE media_items SET sha256=?, hash8=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (sha256, hash8, media_id),
                )
        if progress and (processed == total or processed % 25 == 0):
            progress("metadata-backfill", processed, total, safe_relative(root, path))
    if progress:
        progress("metadata-backfill", total, total, "")
    return {
        "ok": failed == 0 and hash_failed == 0,
        "processed": processed,
        "total": total,
        "updated": updated,
        "failed": failed,
        "skipped": skipped,
        "hashed": hashed,
        "hash_failed": hash_failed,
        "root": str(root),
        "elapsed_seconds": round(time.time() - started, 3),
    }
