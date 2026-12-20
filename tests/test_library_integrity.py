import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app import db, jobs, sources
from backend.app import metadata as media
from backend.core import tg_media_library as core


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "library"
        self.root.mkdir()
        self.env = patch.dict(
            os.environ,
            {
                "APP_DB": str(self.root.parent / "test.sqlite3"),
                "MEDIA_ROOT": str(self.root),
                "MEDIA_OUTPUT_ROOT": str(self.root),
                "JOB_CANCEL_DIR": str(self.root.parent / "cancel"),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        db.init_db()
        self.path = self.root / "one.mp4"
        self.path.write_bytes(b"one")

    def index(self):
        return media.rebuild_metadata_index(self.root)

    def items(self):
        with db.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM media_items ORDER BY id")]

    def test_unavailable_or_replaced_mount(self):
        self.index()
        before = self.items()
        self.root.rename(self.root.with_name("offline"))
        with self.assertRaises(OSError):
            self.index()
        self.root.mkdir()
        with self.assertRaises(OSError):
            self.index()
        self.assertEqual(before, self.items())

    def test_missing_reappears_with_favorite_and_author(self):
        for i in range(4):
            (self.root / f"{i}.jpg").write_bytes(bytes([i]))
        self.index()
        item = next(i for i in self.items() if i["filename"] == self.path.name)
        media.set_manual_author(item["id"], "Manual")
        media.set_media_favorite(item["id"], True)
        self.path.unlink()
        self.index()
        self.assertEqual(media.media_query()["total"], 4)
        self.path.write_bytes(b"one")
        self.index()
        result = media.media_query(favorite="yes")["items"]
        self.assertTrue(any(i["id"] == item["id"] and i["author"] == "Manual" and i["favorite"] for i in result))
        self.assertTrue(list((self.root.parent / "backups").glob("*.manifest.json")))

    def test_deleted_and_review_never_resurface(self):
        self.index()
        media.soft_delete_media(self.items()[0]["id"])
        review = self.root / "_REVIEW/NeedsManualCheck/AgeReview/test.mp4"
        review.parent.mkdir(parents=True)
        review.write_bytes(b"review")
        self.index()
        self.assertEqual(media.media_query()["total"], 0)
        self.assertEqual(media.transcription_candidates(self.root), [])
        self.assertCountEqual([i["risk_state"] for i in self.items()], ["deleted", "review"])

    def test_sampling_is_not_proof_of_identity(self):
        sample = b"a" * core.HASH_CHUNK
        other = self.root / "other.mp4"
        for i, path in enumerate([self.path, other]):
            path.write_bytes(sample + bytes([i]) + sample)
            quick = core.partial_hash(path)
            with db.connect() as conn:
                media.upsert_media(conn, self.root, path, "video", {"hash": quick}, {})
        self.assertEqual(len({i["quick_hash"] for i in self.items()}), 1)
        self.assertEqual(media.backfill_media_hashes(self.root)["updated"], 2)
        self.assertEqual(media.rebuild_similarity_index(self.root)["groups"], 0)

    def test_stale_plan_never_moves(self):
        cfg = core.Config(self.root)
        cfg.manifests.mkdir()
        (cfg.manifests / "move_plan.csv").write_text(
            "action,original_path,planned_path,hash,size_bytes\nmove,one.mp4,new.mp4,stale,3\n"
        )
        with self.assertRaisesRegex(ValueError, "Source changed"):
            core.apply_plan(cfg, None, False)
        self.assertTrue(self.path.is_file())

    def test_workflow_orders(self):
        steps = jobs.ALLOWED_COMMANDS["workflow-full-library"]
        self.assertLess(steps.index(["__metadata_backfill__"]), steps.index(["__similarity_index__"]))
        self.assertLess(steps.index(["__metadata_index__"]), steps.index(["__transcribe__"]))

    def test_batch_restore_keeps_id_and_transcript(self):
        self.index()
        mid = self.items()[0]["id"]
        media.set_media_favorite(mid, True)
        with db.connect() as conn:
            conn.execute("INSERT INTO media_transcripts(media_id,text) VALUES (?, 'demo')", (mid,))
        cfg = core.Config(self.root)
        dest = self.root / "Actors/A/Videos/one.mp4"
        cfg.move(self.path, dest)
        cfg.move(dest, dest.with_name("two.mp4"))
        self.index()
        self.assertEqual(core.operations.undo(self.root, cfg.batch), 2)
        self.index()
        self.assertEqual(self.items()[0]["id"], mid)
        self.assertEqual(media.media_query()["items"][0]["favorite"], 1)
        with db.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT text FROM media_transcripts WHERE media_id=?", (mid,)).fetchone()[0], "demo"
            )
        self.assertEqual(self.path.read_bytes(), b"one")

    def test_delete_restore_and_conflict(self):
        self.index()
        mid = self.items()[0]["id"]
        media.soft_delete_media(mid)
        self.path.write_bytes(b"other")
        with self.assertRaises(FileExistsError):
            media.restore_media(mid)
        self.assertEqual(self.path.read_bytes(), b"other")
        self.path.unlink()
        media.restore_media(mid)
        self.assertEqual(media.media_query()["items"][0]["id"], mid)

    def test_interrupted_finalization_and_modified_rollback(self):
        self.index()
        cfg = core.Config(self.root)
        dest = self.root / "new.mp4"
        with patch.object(core.operations, "finalize", side_effect=OSError("interrupt")):
            with self.assertRaises(OSError):
                cfg.move(self.path, dest)
        self.assertEqual(core.operations.reconcile(self.root), 1)
        self.assertEqual(self.items()[0]["path"], str(dest))
        dest.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            core.operations.undo(self.root, cfg.batch)

    def test_external_rename_verified_only(self):
        self.index()
        media.backfill_media_hashes(self.root)
        mid = self.items()[0]["id"]
        self.path.rename(self.root / "new.mp4")
        self.index()
        self.assertEqual([item["id"] for item in self.items()], [mid])

    def test_root_boundary_and_lock(self):
        with self.assertRaises(ValueError):
            core.Config(self.root).move(self.path, self.root.parent / "outside.mp4")
        with core.operations.writer(self.root):
            with self.assertRaises(RuntimeError):
                self.index()

    def test_incremental_scan_and_constant_source_reads(self):
        for i in range(35):
            (self.root / f"{i}.jpg").write_bytes(b"abc")
        self.index()
        with patch.object(sources, "read_csv", wraps=sources.read_csv) as reads:
            result = self.index()
        self.assertEqual(result["unchanged"], 36)
        self.assertEqual(sum(c.args[0].name == "manifest_all.csv" for c in reads.call_args_list), 1)
        self.path.write_bytes(b"changed")
        self.assertEqual(self.index()["changed"], 1)

    def test_seeded_cursor_and_library_boundary(self):
        for i in range(20):
            (self.root / f"{i}.jpg").write_bytes(bytes([i]))
        self.index()
        other = self.root.parent / "other"
        other.mkdir()
        (other / "outside.jpg").write_bytes(b"xyz")
        media.rebuild_metadata_index(other)

        def page(**kw):
            return [i["id"] for i in media.media_query(randomize=True, random_seed=75, **kw)["items"]]

        all_ids = page()
        self.assertEqual(len(all_ids), 21)
        self.assertEqual(page(limit=7, after_id=all_ids[6]), all_ids[7:14])
        self.assertEqual(page(limit=7, offset=7), all_ids[7:14])

    def test_durable_queue_cancel_and_restart(self):
        from backend.app import worker

        first = jobs.create_job("index-metadata")
        second = jobs.create_job("scan")
        with self.assertRaises(RuntimeError):
            jobs.create_job("scan")
        jobs.request_job_cancel(second)
        self.assertEqual(worker.claim()["id"], first)
        self.assertIsNone(worker.claim())
        worker.recover()
        self.assertTrue(worker.run_next())
        self.assertFalse(worker.run_next())
        with db.connect() as conn:
            self.assertEqual(
                [tuple(i) for i in conn.execute("SELECT status,attempts FROM jobs ORDER BY id")],
                [("done", 2), ("cancelled", 0)],
            )

    def test_never_replays_interrupted_moves(self):
        from backend.app import worker

        jobs.create_job("apply")
        worker.claim()
        worker.recover()
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT status FROM jobs").fetchone()[0], "interrupted")

    def test_worker_lease_and_checkpoint(self):
        from backend.app import worker

        with worker.lease():
            with self.assertRaises(BlockingIOError):
                with worker.lease():
                    pass
        key = jobs.create_job("workflow-transcribe-sample")
        with db.connect() as conn:
            conn.execute("UPDATE jobs SET checkpoint=1 WHERE id=?", (key,))
        with (
            patch.object(jobs, "rebuild_metadata_index") as skipped,
            patch.object(jobs, "transcribe_videos", return_value={"ok": True, "failed": 0}) as transcribe,
        ):
            worker.run_next()
        skipped.assert_not_called()
        transcribe.assert_called_once()
        with db.connect() as conn:
            self.assertEqual(tuple(conn.execute("SELECT status,checkpoint FROM jobs").fetchone()), ("done", 2))

    def test_fulltext_tracks_manual_changes_and_unicode(self):
        from backend.app import fulltext

        self.index()
        fulltext.refresh()
        self.assertEqual(media.media_query(q="one")["total"], 1)
        mid = self.items()[0]["id"]
        media.set_manual_author(mid, "测试作者")
        self.assertEqual(media.media_query(q="试作者")["total"], 1)
        fulltext.refresh()
        self.assertEqual(media.media_query(q="试作者")["total"], 1)
        self.assertEqual(media.media_query(q="试作")["total"], 1)
        media.set_manual_author(mid, "another")
        self.assertEqual(media.media_query(q="试作者")["total"], 0)
        fulltext.refresh()
        self.assertEqual(media.media_query(q="another")["total"], 1)

    def test_diagnostics_job(self):
        from backend.app import worker

        self.index()
        jobs.create_job("diagnose-search")
        worker.run_next()
        with db.connect() as conn:
            row = conn.execute("SELECT status,stderr FROM jobs").fetchone()
        self.assertEqual(row["status"], "done", row["stderr"])

    def test_worker_waits_for_manual_operation(self):
        from backend.app import worker

        jobs.create_job("index-metadata")
        with db.library_gate():
            self.assertFalse(worker.run_next())
        self.assertTrue(worker.run_next())
        self.assertEqual(len(self.items()), 1)

    def test_path_replacement_does_not_inherit_user_data(self):
        self.index()
        media.backfill_media_hashes(self.root)
        mid = self.items()[0]["id"]
        media.set_media_favorite(mid, True)
        self.path.write_bytes(b"new file at same path")
        self.index()
        (item,) = media.media_query()["items"]
        self.assertNotEqual(mid, item["id"])
        self.assertFalse(item["favorite"])
        self.assertIsNotNone(self.items()[0]["missing_since"])

    def test_real_cli_scan_apply_and_rollback(self):
        import subprocess
        import sys

        from PIL import Image

        source = self.root / "incoming"
        source.mkdir()
        picture = source / "sample.jpg"
        Image.new("RGB", (12, 12)).save(picture)
        content = picture.read_bytes()
        args = [sys.executable, str(Path(core.__file__)), "--root", str(self.root), "--source-dirs", "incoming"]
        env = dict(os.environ, TGMM_BATCH="test-batch")
        for step in (["scan"], ["apply"]):
            subprocess.run(args + step, check=True, capture_output=True, env=env)
        self.assertFalse(picture.exists())
        self.index()
        subprocess.run(args + ["rollback", "--batch", "test-batch"], check=True, capture_output=True, env=env)
        self.assertEqual(picture.read_bytes(), content)
