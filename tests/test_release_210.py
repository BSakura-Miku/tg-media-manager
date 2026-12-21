"""Regression tests for 2.1 using disposable media and model roots."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app import (
    catalog, collections_routes, db, details, indexing, jobs, main, model_manager,
    search, speech, worker,
)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "media"
        self.models = base / "models"
        self.root.mkdir()
        self.whisper = self.models / "whisper"
        self.whisper.mkdir(parents=True)
        env = patch.dict(os.environ, APP_DB=str(base / "app.db"), MEDIA_ROOT=str(self.root),
                         MEDIA_OUTPUT_ROOT=str(self.root), MODEL_ROOT=str(self.models),
                         WHISPER_MODEL_ROOT=str(self.whisper), JOB_CANCEL_DIR=str(base / "cancel"))
        env.start()
        self.addCleanup(env.stop)
        db.init_db()

    def test_delete_refuses_redirected_model_and_marker(self):
        medium = self.whisper / "medium"
        medium.mkdir()
        file = medium / "model.bin"
        file.write_bytes(b"other model")
        small = self.whisper / "small"
        small.symlink_to(medium, target_is_directory=True)
        with self.assertRaises(ValueError):
            model_manager.delete_model("faster-whisper-small")
        self.assertEqual(file.read_bytes(), b"other model")
        small.unlink()
        small.mkdir()
        marker = self.models / ".tgmm-models/faster-whisper-small.ready"
        marker.parent.mkdir()
        marker.symlink_to(file)
        with self.assertRaises(ValueError):
            model_manager.delete_model("faster-whisper-small")
        self.assertTrue(small.is_dir())
        self.assertTrue(file.is_file())

    def test_worker_uses_download_directory_with_compose_environment(self):
        dedicated = self.whisper / "medium"
        legacy = self.whisper / "models--Systran--faster-whisper-medium"
        legacy.mkdir()
        with patch.dict(os.environ, jobs.hardware_env({})):
            self.assertEqual(Path(speech.resolve_whisper_model_root("medium")), self.whisper)
            dedicated.mkdir()
            (dedicated / "model.bin").write_bytes(b"sample")
            self.assertEqual(Path(speech.resolve_whisper_model_root("medium")), dedicated)
            self.assertEqual(Path(speech.resolve_whisper_model_root("small")), self.whisper / "small")

    def _force(self, remaining):
        for i in range(5):
            (self.root / f"{i}.jpg").write_bytes(b"data")
        indexing.rebuild_metadata_index(self.root)
        for i in range(remaining, 5):
            (self.root / f"{i}.jpg").unlink()
        jid = jobs.create_job("index-metadata", {"allow_shrink": True})
        worker.run_next()
        with db.connect() as conn:
            return conn.execute("SELECT status,warnings_json FROM jobs WHERE id=?", (jid,)).fetchone()

    def test_force_empty_scan_fails_without_hiding_records(self):
        self.assertEqual(self._force(0)["status"], "failed")
        self.assertEqual(catalog.media_query()["total"], 5)

    def test_force_nonempty_shrink_reports_job_warning(self):
        row = self._force(2)
        self.assertEqual(row["status"], "warning")
        self.assertIn("5 to 2", json.loads(row["warnings_json"])[0])
        self.assertEqual(catalog.media_query()["total"], 2)

    def test_shrink_option_must_be_boolean(self):
        with self.assertRaises(ValueError):
            jobs.normalize_job_options("index-metadata", {"allow_shrink": "false"})

    def test_authors_use_exact_visible_index_and_cover_without_actor_directory(self):
        from PIL import Image
        for i in range(3):
            Image.new("RGB", (48, 32), "white").save(self.root / f"sample{i}.jpg")
        indexing.rebuild_metadata_index(self.root)
        with db.connect() as conn:
            for i, name in enumerate(["Alex", "Alexandra", "ReviewOnly"]):
                conn.execute("UPDATE media_items SET author=?, risk_state=? WHERE filename=?",
                             (name, "review" if i == 2 else "normal", f"sample{i}.jpg"))
        authors = collections_routes.api_authors()
        self.assertEqual({row["name"] for row in authors}, {"Alex", "Alexandra"})
        self.assertEqual(details.media_for_author("Alex")["total"], 1)
        cover = main.api_author_thumbnail("Alex")
        self.assertEqual(cover.status_code, 200)
        self.assertTrue(Path(cover.path).is_file())

    def test_invalid_cues_are_not_indexed(self):
        bad = [{"text": "no time"}, {"text": "negative", "start": -1, "end": 1},
               {"text": "invalid", "start": 4, "end": 3}, {"text": "nan", "start": "nan", "end": 5},
               {"text": "invalid", "start": 0, "end": "inf"}, {"text": "a"*241, "start": 0, "end": 3}]
        self.assertEqual(search.chunk_transcript_segments(bad), [])
        self.assertEqual(speech.timed_transcript_segments(bad), [])

    def test_transcription_updates_timestamp_and_removes_obsolete_chunks(self):
        (self.root / "sample.mp4").write_bytes(b"video")
        indexing.rebuild_metadata_index(self.root)
        mid = catalog.media_query()["items"][0]["id"]
        def save(start):
            cue = {"text": "neon lighthouse"}
            if start is not None:
                cue.update(start=start, end=start + 7)
            with db.connect() as conn:
                speech.save_transcript(conn, mid, {"text": cue["text"], "segments": [cue]}, "mock")
        with patch.object(search, "bge_text_vector", return_value=[]), patch.object(
            search, "openclip_text_vector", return_value=([], "")
        ):
            save(60)
            search.rebuild_semantic_index(self.root, mode="text")
            save(120)
            hit = search.semantic_media_search("neon lighthouse")["items"][0]
            self.assertEqual(hit["matched_timestamp"]["start_seconds"], 120)
            save(None)
            with db.connect() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM media_subtitle_chunks").fetchone()[0], 0)
