from __future__ import annotations

import errno
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app import db, details, diagnostics, indexing, jobs, main, model_manager, search, sources, speech, vectors, vision
from backend.core import file_operations


class BugfixRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.base = Path(self.tempdir.name).resolve()
        self.db_file = self.base / "app.sqlite3"
        self.root = self.base / "media"
        self.root.mkdir()
        self.env = patch.dict(
            os.environ,
            {
                "APP_DB": str(self.db_file),
                "MEDIA_ROOT": str(self.root),
                "MEDIA_OUTPUT_ROOT": str(self.root),
                "MODEL_ROOT": str(self.base / "models"),
                "JOB_CANCEL_DIR": str(self.base / "cancel"),
            },
            clear=False,
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        db.init_db()

    def _insert_media(self, rel_path: str, media_type: str = "video", original_name: str = "") -> int:
        full = self.root / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(b"data")
        with db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO media_items(path, root, relative_path, normalized_path, filename, original_name, ext, media_type, size_bytes, mtime)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(full),
                    str(self.root),
                    rel_path,
                    rel_path,
                    full.name,
                    original_name or full.name,
                    full.suffix,
                    media_type,
                    4,
                    100.0,
                ),
            )
            return int(cur.lastrowid)

    def test_semantic_search_reads_embedding_text_and_paginates(self) -> None:
        ids = []
        vec = vectors.hashed_text_vector("教室 自拍")
        blob = vectors.pack_vector(vec)
        for index in range(3):
            mid = self._insert_media(f"v{index}.mp4", "video")
            ids.append(mid)
            transcript_text = "教室自拍" if index != 1 else "户外公园 不要拍"
            with db.connect() as conn:
                conn.execute(
                    "INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, 'text', 'local-hash-128', ?, ?, ?)",
                    (mid, len(vec), blob, transcript_text),
                )
        with (
            patch.object(search, "bge_text_vector", return_value=[]),
            patch.object(search, "openclip_text_vector", return_value=([], "")),
        ):
            page1 = search.semantic_media_search(
                "教室 自拍",
                limit=1,
                offset=0,
                intent={"exclude": ["户外露出"]},
            )
            page2 = search.semantic_media_search(
                "教室 自拍",
                limit=1,
                offset=1,
                intent={"exclude": ["户外露出"]},
            )
            beyond = search.semantic_media_search(
                "教室 自拍",
                limit=1,
                offset=10,
                intent={"exclude": ["户外露出"]},
            )
        self.assertEqual(page1["total"], 2)
        self.assertEqual(page1["offset"], 0)
        self.assertEqual(len(page1["items"]), 1)
        self.assertEqual(page2["total"], 2)
        self.assertEqual(page2["offset"], 1)
        self.assertEqual(len(page2["items"]), 1)
        self.assertNotEqual(page1["items"][0]["id"], page2["items"][0]["id"])
        self.assertNotIn(ids[1], {page1["items"][0]["id"], page2["items"][0]["id"]})
        self.assertTrue(beyond["semantic"])
        self.assertEqual(beyond["total"], 2)
        self.assertEqual(beyond["items"], [])

    def test_semantic_search_fallback_uses_raw_query(self) -> None:
        mid = self._insert_media("needle_clip.mp4", "video")
        with (
            patch.object(search, "bge_text_vector", return_value=[]),
            patch.object(search, "openclip_text_vector", return_value=([], "")),
        ):
            result = search.semantic_media_search(
                "needle_clip expanded synonym noise",
                fallback_q="needle_clip",
                limit=10,
            )
        self.assertEqual([item["id"] for item in result["items"]], [mid])

    def test_transcribe_cancel_does_not_record_failure_and_cleans_wav(self) -> None:
        mid = self._insert_media("cancel.mp4", "video")
        created_wavs: list[Path] = []

        def fake_extract(_src: Path, wav: Path, _max_seconds: int | None = None) -> tuple[bool, str]:
            wav.write_bytes(b"wav")
            created_wavs.append(wav)
            return False, "cancelled"

        with (
            patch.dict(os.environ, {"TRANSCRIPT_ENGINE": "auto"}, clear=False),
            patch.object(speech, "sensevoice_command", return_value=None),
            patch.object(speech, "funasr_nano_command", return_value=None),
            patch.object(speech, "load_faster_whisper_model", return_value=object()),
            patch.object(speech, "extract_audio_wav", side_effect=fake_extract),
        ):
            result = speech.transcribe_videos(self.root, limit=1)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["errors"], [])
        self.assertTrue(created_wavs and not created_wavs[0].exists())
        with db.connect() as conn:
            status = conn.execute(
                "SELECT status FROM media_transcription_state WHERE media_id=?", (mid,)
            ).fetchone()["status"]
        self.assertEqual(status, "running")

        created_wavs.clear()

        def ok_extract(_src: Path, wav: Path, _max_seconds: int | None = None) -> tuple[bool, str]:
            wav.write_bytes(b"wav")
            created_wavs.append(wav)
            return True, ""

        with (
            patch.dict(os.environ, {"TRANSCRIPT_ENGINE": "sensevoice-gguf"}, clear=False),
            patch.object(speech, "sensevoice_command", return_value=["sv"]),
            patch.object(speech, "funasr_nano_command", return_value=None),
            patch.object(speech, "extract_audio_wav", side_effect=ok_extract),
            patch.object(speech, "audio_stream_start_offset", return_value=0.0),
            patch.object(
                speech,
                "transcribe_with_sensevoice_gguf",
                return_value={"ok": False, "cancelled": True, "error": "cancelled", "engine": "sensevoice-gguf"},
            ),
        ):
            result = speech.transcribe_videos(self.root, limit=1)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["errors"], [])
        self.assertTrue(created_wavs and not created_wavs[0].exists())

    def test_diagnostics_counts_vision_calibrated_and_mixed_text_vectors(self) -> None:
        m1 = self._insert_media("a.jpg", "photo")
        m2 = self._insert_media("b.jpg", "photo")
        blob = vectors.pack_vector([1.0, 0.0])
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO media_tags(media_id, tag, category, source, state) VALUES (?, 'custom', 'vision', 'vision-calibrated', 'confirmed')",
                (m1,),
            )
            conn.execute(
                "INSERT INTO media_embeddings(media_id, kind, model, dim, vector) VALUES (?, 'text', 'local-hash-128', 2, ?)",
                (m1, blob),
            )
            conn.execute(
                "INSERT INTO media_embeddings(media_id, kind, model, dim, vector) VALUES (?, 'bge_text', 'bge-small-zh-v1.5-onnx', 2, ?)",
                (m2, blob),
            )
        diag = diagnostics.media_index_diagnostics(self.root)
        coverage = {item["id"]: item for item in diag["coverage"]}
        self.assertEqual(diag["media"]["vision_labels"], 1)
        self.assertEqual(coverage["text_vectors"]["ready"], 2)
        self.assertEqual(coverage["text_vectors"]["percent"], 100)

    def test_media_by_relative_paths_no_filename_collision_and_handles_large_lists(self) -> None:
        target_id = self._insert_media("Actors/A/IMG_0001.jpg", "photo")
        self._insert_media("Actors/B/IMG_0001.jpg", "photo")
        many_paths = [f"Actors/Missing/f_{i}.jpg" for i in range(1200)] + ["Actors/A/IMG_0001.jpg"]
        result = details.media_by_relative_paths(self.root, many_paths, limit=50)
        self.assertEqual([item["id"] for item in result["items"]], [target_id])
        self.assertEqual(result["total"], 1)

    def test_all_downloadable_models_have_allowed_commands(self) -> None:
        for model_id in model_manager.MODEL_REGISTRY:
            self.assertIn(f"model-pull-{model_id}", jobs.ALLOWED_COMMANDS)

    def test_failed_job_step_does_not_mark_progress_100(self) -> None:
        job_id = jobs.create_job("hash-backfill")
        with patch.object(
            jobs,
            "backfill_media_hashes",
            return_value={"ok": False, "cancelled": False, "processed": 0, "failed": 1},
        ):
            jobs.run_job(job_id, "hash-backfill")
        with db.connect() as conn:
            row = conn.execute("SELECT status, progress, message FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["progress"], 0)
        self.assertNotIn("done", row["message"])

    def test_file_transfer_cleans_destination_on_verification_failure(self) -> None:
        src = self.root / "src.bin"
        dst = self.root / "dst.bin"
        src.write_bytes(b"hello")
        with patch.object(file_operations, "digest", return_value="bad-digest"):
            with self.assertRaisesRegex(ValueError, "verification failed"):
                file_operations.transfer(src, dst, "expected-digest")
        self.assertTrue(src.exists())
        self.assertFalse(dst.exists())

    @staticmethod
    def _make_tar(entries: list[tuple[str, bytes]]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name, content in entries:
                info = tarfile.TarInfo(name=name)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
        return buf.getvalue()
    def test_download_archive_extracts_multifile_and_rejects_traversal(self) -> None:
        spec = {
            "path": "funasr-nano/model.onnx",
            "archive_member": "",
            "url_env": "",
            "default_url": "https://models.example/pack.tar.gz",
        }
        good_tar = self._make_tar([("pack/model.onnx", b"onnx"), ("pack/tokens.txt", b"tok")])

        def fake_good(_url: str, target: Path, _name: str) -> int:
            target.write_bytes(good_tar)
            return len(good_tar)

        with (
            patch.object(model_manager, "validate_download_url", side_effect=lambda u: u),
            patch.object(model_manager, "_stream_download", side_effect=fake_good),
        ):
            result = model_manager._download_archive("funasr-nano-onnx", spec)
        self.assertTrue(result["ok"])
        self.assertEqual((Path(os.environ["MODEL_ROOT"]) / "funasr-nano/model.onnx").read_bytes(), b"onnx")
        self.assertEqual((Path(os.environ["MODEL_ROOT"]) / "funasr-nano/tokens.txt").read_bytes(), b"tok")

        bad_tar = self._make_tar([("../escape.onnx", b"bad")])

        def fake_bad(_url: str, target: Path, _name: str) -> int:
            target.write_bytes(bad_tar)
            return len(bad_tar)

        with (
            patch.object(model_manager, "validate_download_url", side_effect=lambda u: u),
            patch.object(model_manager, "_stream_download", side_effect=fake_bad),
        ):
            with self.assertRaisesRegex(RuntimeError, "unsafe path"):
                model_manager._download_archive("funasr-nano-onnx", spec)

    def test_transfer_does_not_remove_another_writers_destination(self):
        src, dst = self.root / "source", self.root / "target"
        src.write_bytes(b"original")
        digest = file_operations.digest
        expected = digest(src)

        def interfere(path):
            replacement = self.root / "other"
            replacement.write_bytes(b"concurrent write")
            replacement.replace(dst)
            return digest(path)

        with patch.object(file_operations, "digest", side_effect=interfere):
            with self.assertRaises((FileExistsError, ValueError)):
                file_operations.transfer(src, dst, expected)
        self.assertEqual(src.read_bytes(), b"original")
        self.assertEqual(dst.read_bytes(), b"concurrent write")

    def test_transfer_cross_device_only_publishes_verified_copy(self):
        src, dst = self.root / "source", self.root / "target"
        src.write_bytes(b"original")
        link = os.link
        digest = file_operations.digest
        expected = digest(src)

        def cross_device(source, target):
            if source == src:
                raise OSError(errno.EXDEV, "cross-device")
            link(source, target)

        def verify(path):
            if path != src:
                self.assertFalse(dst.exists())
            return digest(path)

        with patch.object(os, "link", side_effect=cross_device):
            with patch.object(file_operations, "digest", side_effect=verify):
                file_operations.transfer(src, dst, expected)
        self.assertEqual(dst.read_bytes(), b"original")
        self.assertEqual(list(self.root.iterdir()), [dst])

    def test_transfer_does_not_unlink_source_if_published_name_replaced(self):
        src, dst = self.root / "source", self.root / "target"
        src.write_bytes(b"original")
        link = os.link

        def replace_after_publish(source, target):
            link(source, target)
            if target == dst:
                other = self.root / "other"
                other.write_bytes(b"other")
                other.replace(dst)

        with patch.object(os, "link", side_effect=replace_after_publish):
            with self.assertRaises(ValueError):
                file_operations.transfer(src, dst, file_operations.digest(src))
        self.assertEqual(src.read_bytes(), b"original")
        self.assertEqual(dst.read_bytes(), b"other")

    def test_transfer_without_links_keeps_mtime_and_never_overwrites(self):
        src, dst = self.root / "source", self.root / "target"
        src.write_bytes(b"original")
        os.utime(src, (1000, 2000))
        with patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "unsupported")):
            file_operations.transfer(src, dst, file_operations.digest(src))
            self.assertEqual(dst.stat().st_mtime, 2000)
            src.write_bytes(b"new")
            with self.assertRaises(FileExistsError):
                file_operations.transfer(src, dst, file_operations.digest(src))
        self.assertEqual(src.read_bytes(), b"new")
        self.assertEqual(dst.read_bytes(), b"original")

    def test_transfer_detects_source_replacement_before_unlink(self):
        src, dst = self.root / "source", self.root / "target"
        src.write_bytes(b"original")
        digest = file_operations.digest
        expected = digest(src)

        def replace_source(path):
            actual = digest(path)
            other = self.root / "replacement"
            other.write_bytes(b"new source")
            other.replace(src)
            return actual

        with patch.object(file_operations, "digest", side_effect=replace_source):
            with self.assertRaises((OSError, ValueError)):
                file_operations.transfer(src, dst, expected)
        self.assertEqual(src.read_bytes(), b"new source")

    def _scan_with_late_error(self, error, count):
        paths = [self.root / f"v{i}.mp4" for i in range(4)]
        for path in paths:
            path.write_bytes(b"sample")
        indexing.rebuild_metadata_index(self.root)
        stat = Path.stat
        scanning = False

        def progress(stage, *_):
            nonlocal scanning
            if stage == "index-metadata":
                scanning = True

        def fail(path, *args, **kwargs):
            if scanning and path in paths[:count]:
                raise error
            return stat(path, *args, **kwargs)

        with patch.object(Path, "stat", fail):
            return indexing.rebuild_metadata_index(self.root, progress)

    def test_scan_aborts_without_hiding_files_on_io_errors(self):
        for error in (PermissionError(errno.EACCES, "denied"), OSError(errno.EIO, "I/O")):
            with self.subTest(error=error):
                with self.assertRaises(OSError):
                    self._scan_with_late_error(error, 1)
                self.assertEqual(search.media_query()["total"], 4)

    def test_scan_rechecks_drop_threshold_after_enumeration(self):
        with self.assertRaisesRegex(RuntimeError, "25%"):
            self._scan_with_late_error(FileNotFoundError(), 3)
        self.assertEqual(search.media_query()["total"], 4)

    def test_scan_counts_disappeared_files_separately(self):
        result = self._scan_with_late_error(FileNotFoundError(), 1)
        self.assertEqual(result["indexed"], 3)
        self.assertEqual(result["unchanged"], 3)
        self.assertEqual(result["disappeared"], 1)
        self.assertEqual(search.media_query()["total"], 3)

    def test_incomplete_model_archive_preserves_ready_installation(self):
        model = "funasr-nano-onnx"
        spec = model_manager.MODEL_REGISTRY[model]
        folder = self.base / "models/funasr-nano"
        folder.mkdir(parents=True)
        (folder / "model.onnx").write_bytes(b"previous")
        (folder / "tokens.txt").write_bytes(b"dictionary")

        for tokens in (None, b""):
            def download(url, target, name):
                files = [("pack/model.onnx", b"updated")]
                if tokens is not None:
                    files.append(("pack/tokens.txt", tokens))
                target.write_bytes(self._make_tar(files))
                return target.stat().st_size

            with (
                self.subTest(tokens=tokens),
                patch.object(model_manager, "_download_configuration", return_value=("fixture", "")),
                patch.object(model_manager, "_stream_download", side_effect=download),
            ):
                with self.assertRaisesRegex(RuntimeError, "tokens.txt"):
                    model_manager.pull_model(model)
                self.assertEqual((folder / "model.onnx").read_bytes(), b"previous")
                self.assertEqual((folder / "tokens.txt").read_bytes(), b"dictionary")
                self.assertEqual(model_manager._model_status(model, spec)["status"], "ready")

    def test_model_switch_failure_rolls_back_the_whole_package(self):
        folder = self.base / "models/funasr-nano"
        folder.mkdir(parents=True)
        (folder / "model.onnx").write_bytes(b"old")
        (folder / "tokens.txt").write_bytes(b"old-tokens")
        replace = Path.replace

        def interrupt(path, target):
            if target == folder and ".part-" in path.name:
                raise OSError("switch interrupted")
            return replace(path, target)

        def download(url, target, name):
            target.write_bytes(self._make_tar([("model.onnx", b"new"), ("tokens.txt", b"new-tokens")]))
            return target.stat().st_size

        with (
            patch.object(model_manager, "_download_configuration", return_value=("fixture", "")),
            patch.object(model_manager, "_stream_download", side_effect=download),
            patch.object(Path, "replace", interrupt),
        ):
            with self.assertRaisesRegex(OSError, "switch interrupted"):
                model_manager.pull_model("funasr-nano-onnx")
        self.assertEqual((folder / "model.onnx").read_bytes(), b"old")
        self.assertEqual((folder / "tokens.txt").read_bytes(), b"old-tokens")
        self.assertEqual(list(folder.parent.iterdir()), [folder])

    def test_missing_tokens_not_reported_ready_or_selected_for_transcription(self):
        model = "funasr-nano-onnx"
        spec = model_manager.MODEL_REGISTRY[model]
        folder = self.base / "models/funasr-nano"
        folder.mkdir(parents=True)
        (folder / "model.onnx").write_bytes(b"model")
        with (
            patch.dict(os.environ, FUNASR_NANO_COMMAND="", FUNASR_NANO_MODEL_DIR=str(folder)),
            patch.object(speech.shutil, "which", return_value="engine"),
        ):
            status = model_manager._model_status(model, spec)
            self.assertFalse(status["present"])
            self.assertIn("tokens.txt", status["missing_files"])
            self.assertIsNone(speech.funasr_nano_command(Path("demo.wav")))
            (folder / "tokens.txt").write_bytes(b"dictionary")
            ready = model_manager._model_status(model, spec)
            self.assertTrue(ready["present"])
            self.assertEqual(ready["size_note"], "complete model archive")
            self.assertIsNotNone(speech.funasr_nano_command(Path("demo.wav")))

    def test_delete_multifile_archive_removes_entire_package_directory(self) -> None:
        model = "funasr-nano-onnx"
        spec = model_manager.MODEL_REGISTRY[model]
        folder = self.base / "models/funasr-nano"
        folder.mkdir(parents=True)
        (folder / "model.onnx").write_bytes(b"model")
        (folder / "tokens.txt").write_bytes(b"dictionary")
        result = model_manager.delete_model(model)
        self.assertTrue(result["ok"])
        self.assertTrue(result["deleted"])
        self.assertFalse(folder.exists())
        status = model_manager._model_status(model, spec)
        self.assertFalse(status["present"])
        self.assertEqual(status["bytes"], 0)

    def test_semantic_exclusion_applies_to_whole_media_before_pagination(self):
        vec = vectors.hashed_text_vector("garden")
        allowed = self._insert_media("garden-a.mp4")
        blocked = self._insert_media("garden-b.mp4")
        with db.connect() as conn:
            for mid, kind, text in (
                (allowed, "tag", "garden"),
                (blocked, "tag", "garden"),
                (blocked, "subtitle", "户外公园"),
            ):
                conn.execute(
                    "INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, ?, 'test', ?, ?, ?)",
                    (mid, kind, len(vec), vectors.pack_vector(vec), text),
                )
        with (
            patch.object(search, "bge_text_vector", return_value=[]),
            patch.object(search, "openclip_text_vector", return_value=([], "")),
        ):
            for intent in ({"exclude": ["户外露出"]}, {"exclude_terms": ["公园"]}):
                with self.subTest(intent=intent):
                    result = search.semantic_media_search("garden", limit=1, intent=intent)
                    self.assertEqual(result["total"], 1)
                    self.assertEqual(result["items"][0]["id"], allowed)
                    self.assertEqual(search.semantic_media_search("garden", offset=1, intent=intent)["items"], [])

    def test_semantic_exclusions_survive_keyword_fallback_without_embeddings(self):
        allowed = self._insert_media("garden-a.mp4")
        blocked = self._insert_media("garden-b.mp4")
        with db.connect() as conn:
            conn.execute("INSERT INTO media_transcripts(media_id,text) VALUES (?, 'NOISE')", (blocked,))
        with (
            patch.object(search, "bge_text_vector", return_value=[]),
            patch.object(search, "openclip_text_vector", return_value=([], "")),
        ):
            result = search.semantic_media_search("garden", limit=1, intent={"exclude_terms": ["noise"]})
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["id"], allowed)

    def test_monitor_signature_is_order_independent_and_parse_filename_finds_scene(self) -> None:
        a = self.root / "a.jpg"
        b = self.root / "b.jpg"
        a.write_bytes(b"a")
        b.write_bytes(b"b")
        settings = {"media_root": str(self.root), "monitor_dirs": str(self.root)}
        with (
            patch.object(main, "monitor_target_dirs", return_value=[self.root]),
            patch.object(Path, "rglob", return_value=[a, b]),
        ):
            sig1 = main.monitor_signature(settings)
        with (
            patch.object(main, "monitor_target_dirs", return_value=[self.root]),
            patch.object(Path, "rglob", return_value=[b, a]),
        ):
            sig2 = main.monitor_signature(settings)
        self.assertEqual(sig1, sig2)

        parsed = sources.parse_filename("author_JK_卧室_1080p.mp4", self.root / "author_JK_卧室_1080p.mp4")
        self.assertEqual(parsed["scene"], "室内居家")


if __name__ == "__main__":
    unittest.main()
