from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, Response

from backend.app import auth, collections_routes, db, diagnostics, fulltext, indexing, jobs, library_routes, main, media_stats, model_manager, search, settings_store, speech, taxonomy, vectors, vision


class OptimizationWavesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = (Path(self.tmp.name) / "library").resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "_MANIFESTS").mkdir(parents=True, exist_ok=True)
        self.db_path = Path(self.tmp.name).resolve() / "app.sqlite3"
        self.models_dir = (Path(self.tmp.name) / "models").resolve()
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "APP_DB": str(self.db_path),
                "MEDIA_ROOT": str(self.root),
                "MEDIA_OUTPUT_ROOT": str(self.root),
                "MODEL_ROOT": str(self.models_dir),
                "BROWSE_ROOTS": str(Path(self.tmp.name).resolve()),
            },
            clear=False,
        )
        self.env_patch.start()
        db.init_db()
        db.save_settings({"media_root": str(self.root), "output_root": str(self.root)})
        diagnostics.invalidate_diagnostics_cache()

    def tearDown(self) -> None:
        diagnostics.invalidate_diagnostics_cache()
        self.env_patch.stop()
        self.tmp.cleanup()

    def _insert_media(
        self,
        rel_path: str,
        media_type: str = "video",
        author: str = "",
        width: int | None = None,
        height: int | None = None,
        duration: float | None = None,
        resolution: str = "",
        risk_state: str = "normal",
    ) -> int:
        full = self.root / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(b"data")
        with db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO media_items
                (path, root, relative_path, filename, original_name, ext, media_type, size_bytes, mtime, author, width, height, duration, resolution, risk_state)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(full),
                    str(self.root),
                    rel_path,
                    full.name,
                    full.name,
                    full.suffix,
                    media_type,
                    4,
                    1700000000.0,
                    author,
                    width,
                    height,
                    duration,
                    resolution,
                    risk_state,
                ),
            )
            return int(cur.lastrowid)

    # --- Wave 1 ---
    def test_authors_endpoint_aggregates_from_sqlite(self) -> None:
        self._insert_media("Actors/Alice/Photos/a1.jpg", media_type="photo", author="Alice")
        self._insert_media("Actors/Alice/Videos/a2.mp4", media_type="video", author="Alice")
        self._insert_media("Actors/Bob/Videos/b1.mp4", media_type="video", author="Bob")
        with patch.object(collections_routes, "actor_counts", side_effect=AssertionError("should not walk disk")):
            rows = collections_routes.api_authors()
        by_name = {r["name"]: r for r in rows}
        self.assertEqual(by_name["Alice"]["photos"], 1)
        self.assertEqual(by_name["Alice"]["videos"], 1)
        self.assertEqual(by_name["Alice"]["files"], 2)
        self.assertTrue(by_name["Alice"]["has_thumbnail"])
        self.assertEqual(by_name["Bob"]["photos"], 0)
        self.assertEqual(by_name["Bob"]["videos"], 1)
        self.assertFalse(by_name["Bob"]["has_thumbnail"])

    def test_diagnostics_ttl_cache_and_bypass(self) -> None:
        self._insert_media("v1.mp4", media_type="video")
        first = diagnostics.media_index_diagnostics(self.root)
        self.assertEqual(first["media"]["total"], 1)
        self._insert_media("v2.mp4", media_type="video")
        cached = diagnostics.media_index_diagnostics(self.root)
        self.assertEqual(cached["media"]["total"], 1)
        refreshed = diagnostics.media_index_diagnostics(self.root, bypass_cache=True)
        self.assertEqual(refreshed["media"]["total"], 2)

    def test_vision_calibrator_status_streams_count(self) -> None:
        emb = self.root / "_MANIFESTS" / "vision_embeddings.jsonl"
        emb.write_text('{"media_path":"a"}\n\n{"media_path":"b"}\n', encoding="utf-8")
        status = vision.vision_calibrator_status(self.root)
        self.assertEqual(status["embedding_rows"], 2)

    def test_media_stats_csv_count_and_storage_derived_types(self) -> None:
        csv_file = self.root / "_MANIFESTS" / "sample.csv"
        csv_file.write_text("col1,col2\n1,2\n3,4\n\n", encoding="utf-8")
        self.assertEqual(media_stats.csv_count(csv_file), 2)
        self._insert_media("p1.jpg", media_type="photo")
        self._insert_media("v1.mp4", media_type="video")
        with patch.object(media_stats, "indexed_media_counts", side_effect=AssertionError("should derive from storage")):
            with media_stats._SUMMARY_LOCK:
                media_stats._SUMMARY_CACHE = None
            data = media_stats.summary()
        self.assertEqual(data["media_types"]["photo"], 1)
        self.assertEqual(data["media_types"]["video"], 1)

    def test_batch_cosine_scores_numpy_and_fallback(self) -> None:
        q = vectors.hashed_text_vector("户外 露出 制服", dim=128)
        v1 = vectors.hashed_text_vector("户外 露出", dim=128)
        v2 = vectors.hashed_text_vector("室内 厨房 吃饭", dim=128)
        blobs = [vectors.pack_vector(v1), b"bad", None, vectors.pack_vector(v2)]
        expected = [
            vectors.cosine_similarity(q, v1),
            0.0,
            0.0,
            vectors.cosine_similarity(q, v2),
        ]
        actual_default = vectors.batch_cosine_scores(q, blobs, 128)
        with patch.dict(sys.modules, {"numpy": None}):
            actual_fallback = vectors.batch_cosine_scores(q, blobs, 128)
        for exp, a, b in zip(expected, actual_default, actual_fallback):
            self.assertAlmostEqual(exp, a, places=5)
            self.assertAlmostEqual(exp, b, places=5)

    def test_fulltext_update_trigger_is_targeted(self) -> None:
        media_id = self._insert_media("clip.mp4", author="Alice")
        with db.connect() as conn:
            if not fulltext.enabled(conn):
                self.skipTest("FTS5 trigram not available in this sqlite build")
            conn.execute("DELETE FROM search_dirty")
            conn.execute("UPDATE media_items SET size_bytes=999, mtime=1700000100.0 WHERE id=?", (media_id,))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM search_dirty WHERE id=?", (media_id,)).fetchone()[0], 0)
            conn.execute("UPDATE media_items SET author='Bob' WHERE id=?", (media_id,))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM search_dirty WHERE id=?", (media_id,)).fetchone()[0], 1)

    def test_schema_v9_to_v10_migration(self) -> None:
        legacy_db = Path(self.tmp.name) / "legacy.sqlite3"
        with patch.dict(os.environ, {"APP_DB": str(legacy_db)}):
            db.init_db()
            with db.connect() as conn:
                conn.execute("DROP TABLE IF EXISTS media_subtitle_chunks")
                conn.execute("UPDATE schema_version SET version=9 WHERE id=1")
            db.init_db()
            with db.connect() as conn:
                version = conn.execute("SELECT version FROM schema_version WHERE id=1").fetchone()[0]
                self.assertEqual(version, 10)
                has_table = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_subtitle_chunks'"
                ).fetchone()
                self.assertIsNotNone(has_table)

    # --- Wave 2 ---
    def test_chunk_transcript_segments_and_timestamped_search(self) -> None:
        segments = [
            {"start": 0.0, "end": 10.0, "text": "大家好欢迎收看"},
            {"start": 10.5, "end": 20.0, "text": "今天我们在海边聊天"},
            {"start": 60.0, "end": 75.0, "text": "秘密关键词 霓虹灯夜景 特别片段"},
        ]
        chunks = search.chunk_transcript_segments(segments, max_chars=320, max_seconds=45.0)
        self.assertEqual(len(chunks), 2)
        self.assertAlmostEqual(chunks[0]["start_seconds"], 0.0)
        self.assertAlmostEqual(chunks[1]["start_seconds"], 60.0)

        media_id = self._insert_media("talk.mp4", media_type="video", duration=120.0)
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO media_transcripts (media_id, language, text, segments_json) VALUES (?, 'zh', ?, ?)",
                (media_id, " ".join(s["text"] for s in segments), json.dumps(segments, ensure_ascii=False)),
            )
        search.rebuild_semantic_index(self.root, mode="text")
        res = search.semantic_media_search("霓虹灯夜景 特别片段", limit=10)
        self.assertGreaterEqual(res["total"], 1)
        hit = next(item for item in res["items"] if item["id"] == media_id)
        self.assertIn("matched_timestamp", hit)
        self.assertAlmostEqual(hit["matched_timestamp"]["start_seconds"], 60.0)
        self.assertTrue(any("字幕命中 01:00" in r for r in hit["match_reasons"]))

    def test_diagnostics_bucket_media_drilldown(self) -> None:
        self._insert_media("nodims.mp4", media_type="video", width=None, height=None)
        self._insert_media("ok.mp4", media_type="video", width=1920, height=1080, duration=30.0, resolution="1080p")
        self._insert_media("risk.mp4", media_type="video", risk_state="review")

        dims = diagnostics.diagnostics_bucket_media("missing_dimensions", self.root)
        self.assertEqual({item["filename"] for item in dims["items"]}, {"nodims.mp4", "ok.mp4", "risk.mp4"} - {"ok.mp4", "risk.mp4"})
        rev = diagnostics.diagnostics_bucket_media("review", self.root)
        self.assertEqual([item["filename"] for item in rev["items"]], ["risk.mp4"])
        with self.assertRaises(ValueError):
            diagnostics.diagnostics_bucket_media("not_a_bucket", self.root)

    def test_force_rebuild_and_allow_shrink(self) -> None:
        for idx in range(5):
            self._insert_media(f"f{idx}.jpg", media_type="photo")
        with self.assertRaises(RuntimeError):
            indexing._check_scan_count(10, 2, allow_shrink=False)
        warn = indexing._check_scan_count(10, 2, allow_shrink=True)
        self.assertIn("allow_shrink=True", warn)

        self.assertEqual(jobs.normalize_job_options("index-metadata", {"allow_shrink": True}), {"allow_shrink": True})
        with self.assertRaises(HTTPException) as ctx:
            library_routes.api_force_rebuild(library_routes.ForceRebuildRequest(confirm=False))
        self.assertEqual(ctx.exception.status_code, 400)
        with patch.object(library_routes, "create_job", return_value=77) as mocked:
            resp = library_routes.api_force_rebuild(library_routes.ForceRebuildRequest(confirm=True))
        mocked.assert_called_once_with("index-metadata", options={"allow_shrink": True})
        self.assertEqual(resp["id"], 77)

    def test_whisper_dedicated_dirs_and_legacy_fallback(self) -> None:
        small_dir = self.models_dir / "whisper" / "small"
        medium_dir = self.models_dir / "whisper" / "medium"
        small_dir.mkdir(parents=True)
        medium_dir.mkdir(parents=True)
        (small_dir / "model.bin").write_bytes(b"s")
        (medium_dir / "model.bin").write_bytes(b"m")
        self.assertEqual(speech.resolve_whisper_model_root("small"), str(small_dir))
        deleted = model_manager.delete_model("faster-whisper-small")
        self.assertTrue(deleted["deleted"])
        self.assertFalse(small_dir.exists())
        self.assertTrue(medium_dir.exists())
        # Legacy fallback when dedicated dir is absent
        legacy = self.models_dir / "whisper" / "models--Systran--faster-whisper-tiny"
        legacy.mkdir(parents=True)
        self.assertEqual(speech.resolve_whisper_model_root("tiny"), str(self.models_dir / "whisper"))

    # --- Wave 3 ---
    def test_taxonomy_loader_canonical_tags(self) -> None:
        rules = taxonomy.load_tag_rules()
        tags = {tag for _cat, tag, _kws in rules}
        self.assertIn("户外露出", tags)
        self.assertNotIn("露出户外", tags)
        kw_cats = dict(taxonomy.load_keyword_categories())
        self.assertIn("户外露出", kw_cats)

    def test_trusted_proxies_and_change_password_rate_limit(self) -> None:
        with patch.dict(os.environ, {"APP_TRUSTED_PROXIES": "10.0.0.0/8"}):
            untrusted = SimpleNamespace(
                client=SimpleNamespace(host="203.0.113.5"),
                headers={"x-forwarded-for": "1.2.3.4"},
            )
            trusted = SimpleNamespace(
                client=SimpleNamespace(host="10.1.2.3"),
                headers={"x-forwarded-for": "198.51.100.9, 10.1.2.3"},
            )
            self.assertEqual(auth._login_client_key(untrusted), "203.0.113.5")
            self.assertEqual(auth._login_client_key(trusted), "198.51.100.9")

        with patch.dict(os.environ, {"APP_PASSWORD": "correct-password-123"}):
            auth.auth_credential()
            for _ in range(5):
                with self.assertRaises(HTTPException) as ctx:
                    main.api_auth_change_password(
                        main.PasswordChangeRequest(current_password="wrong", new_password="new-password-456"),
                        Response(),
                    )
                self.assertEqual(ctx.exception.status_code, 401)
            with self.assertRaises(HTTPException) as ctx:
                main.api_auth_change_password(
                    main.PasswordChangeRequest(current_password="wrong", new_password="new-password-456"),
                    Response(),
                )
            self.assertEqual(ctx.exception.status_code, 429)

    def test_sensevoice_command_security_restriction(self) -> None:
        req_custom = settings_store.SettingsRequest(
            media_root=str(self.root),
            output_root=str(self.root),
            sensevoice_gguf_command="echo pwned {audio}",
        )
        with patch.dict(os.environ, {"APP_LOCAL_ONLY": "false", "ALLOW_CUSTOM_ASR_COMMAND": "false"}):
            with self.assertRaises(HTTPException) as ctx:
                settings_store.persist_settings(req_custom)
            self.assertEqual(ctx.exception.status_code, 400)
            req_bad_bin = settings_store.SettingsRequest(
                media_root=str(self.root),
                output_root=str(self.root),
                sensevoice_gguf_bin="/tmp/evil-bin",
            )
            with self.assertRaises(HTTPException) as ctx2:
                settings_store.persist_settings(req_bad_bin)
            self.assertEqual(ctx2.exception.status_code, 400)
        with patch.dict(os.environ, {"APP_LOCAL_ONLY": "true"}):
            saved = settings_store.persist_settings(req_custom)
            self.assertEqual(saved["sensevoice_gguf_command"], "echo pwned {audio}")
        with patch.dict(os.environ, {"APP_LOCAL_ONLY": "false", "ALLOW_CUSTOM_ASR_COMMAND": "true"}):
            saved2 = settings_store.persist_settings(req_custom)
            self.assertEqual(saved2["sensevoice_gguf_command"], "echo pwned {audio}")
