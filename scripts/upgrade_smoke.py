"""Exercise an offline upgrade with two local images and a disposable fixture."""

import argparse
import subprocess
import tempfile
from pathlib import Path

SEED = """
import hashlib, json
from pathlib import Path
from backend.app import db, metadata
root = Path('/media')
path = root / 'fixture.mp4'
path.write_bytes(b'synthetic sample')
db.init_db()
metadata.rebuild_metadata_index(root)
metadata.set_manual_author(1, 'Manual')
metadata.set_media_favorite(1, True)
with db.connect() as conn:
    digest = hashlib.sha256(path.read_bytes()).hexdigest() if db.SCHEMA_VERSION >= 6 else "legacy-sampled-digest"
    conn.execute("UPDATE media_items SET sha256=?,hash8=?", (digest, digest[:8]))
    cues = json.dumps([{"start": 11, "end": 16, "text": "fixture subtitle"}])
    conn.execute("INSERT INTO media_transcripts(media_id,text,segments_json) VALUES (1, 'fixture subtitle',?)", (cues,))
if db.SCHEMA_VERSION == 10:
    from backend.app.subtitle_index import replace_chunks
    with db.connect() as conn:
        replace_chunks(conn, 1, json.loads(cues))
    db.snapshot('fixture-v10')
print('Initial schema', db.SCHEMA_VERSION)
"""

UPGRADE = """
from pathlib import Path
from backend.app import db, indexing, catalog, worker, jobs, fulltext, main
from backend.app.library_routes import library_status
from scripts.sqlite_backup import verify_backup
root = Path('/media')
db.init_db()
db.init_db()
backup, = list(Path('/data/backups').glob('*.sqlite3'))
verify_backup(backup)
with db.connect() as conn:
    import sqlite3
    with sqlite3.connect(backup) as previous:
        old_version = previous.execute("SELECT version FROM schema_version").fetchone()[0]
        old_hash = previous.execute("SELECT sha256 FROM media_items").fetchone()[0]
    assert conn.execute("SELECT sha256 FROM media_items").fetchone()[0] == (old_hash if old_version >= 6 else "")
    assert conn.execute("SELECT start_seconds FROM media_subtitle_chunks").fetchone()[0] == 11
jobs.create_job('index-metadata')
jobs.create_job('hash-backfill')
jobs.create_job('diagnose-search')
with worker.lease():
    while worker.run_next():
        pass
with db.connect() as conn:
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE status='done'").fetchone()[0] == 3
    assert conn.execute("PRAGMA integrity_check").fetchone()[0]=='ok'
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
item, = catalog.media_query(q='subtitle')['items']
assert item['author']=='Manual' and item['favorite'] and item['id']==1 and len(item['sha256'])==64
catalog.soft_delete_media(1)
indexing.rebuild_metadata_index(root)
assert catalog.media_query()['total']==0
catalog.restore_media(1)
assert catalog.media_query()['items'][0]['id']==1
status=library_status()
assert status['verified'] and len(status['history'])==2
print('Verified schema',db.SCHEMA_VERSION,'FTS',status['fulltext'],'upgrade, backup, queue, restore OK')
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("previous")
    parser.add_argument("candidate")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tgmm-upgrade-") as directory:
        base = Path(directory).resolve()
        cmd = [
            "docker",
            "run",
            "--rm",
            "-i",
            "--pull=never",
            "--network=none",
            "--platform",
            "linux/amd64",
            "--entrypoint",
            "python",
            "-e",
            "APP_DB=/data/test.sqlite3",
            "-e",
            "MEDIA_ROOT=/media",
            "-e",
            "MEDIA_OUTPUT_ROOT=/media",
            "-e",
            "MODEL_ROOT=/models",
        ]
        for folder in ("data", "media", "models"):
            (base / folder).mkdir()
            cmd += ["--mount", f"type=bind,src={base / folder},dst=/{folder}"]
        for image, script in [(args.previous, SEED), (args.candidate, UPGRADE)]:
            subprocess.run([*cmd, image, "-"], input=script, text=True, check=True, timeout=180)


if __name__ == "__main__":
    main()
