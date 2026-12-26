from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

from backend.app.db import connect, init_db, save_settings
from backend.app.face_authors import match_faces_to_authors
from backend.app.jobs import ALLOWED_COMMANDS, PIPELINE_STAGES
from backend.app.search import (
    openclip_text_vector,
    openclip_text_vectors_batch,
    rebuild_semantic_index,
    semantic_media_search,
    understand_search_query,
)
from backend.app.model_manager import MODEL_REGISTRY
from backend.app.fulltext import enabled as fts_enabled, refresh as fts_refresh
from backend.app.settings_store import SettingsRequest, default_settings, persist_settings
from backend.app.similarity import _rank_key, hamming_distance_hex, rebuild_similarity_index
from backend.app.speech import build_multipoint_ffmpeg_command, save_transcript, subtitle_semantic_tags
from backend.app.vectors import pack_vector
from backend.app.vision import retag_vision_multilabel
from backend.app.vision_taxonomy import (
    is_multilingual_openclip_model,
    load_vision_prompts,
    translate_visual_query_to_english,
)
from backend.app.vlm import (
    _QUERY_TRANSLATION_CACHE,
    _parse_vlm_json,
    tag_media_with_vlm,
    translate_visual_query_with_llm,
    validate_vlm_url,
)


class TestAiTaggingAndSearch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_file = self.root / "app.db"
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "APP_DB": str(self.db_file),
                "MEDIA_ROOT": str(self.root),
                "MEDIA_OUTPUT_ROOT": str(self.root),
                "BROWSE_ROOTS": str(self.root),
            },
            clear=False,
        )
        self.env_patch.start()
        init_db()
        save_settings({"media_root": str(self.root), "output_root": str(self.root)})

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def _insert_media(
        self,
        rel_path: str,
        *,
        media_type: str = "photo",
        author: str = "",
        width: int = 1000,
        height: int = 1000,
        size_bytes: int = 1000,
        duration: float | None = None,
    ) -> int:
        full = self.root / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        if not full.exists():
            full.write_bytes(b"fake-media")
        with connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO media_items(
                    root, path, relative_path, filename, media_type, author,
                    width, height, size_bytes, duration, mtime, risk_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1000, 'normal')
                """,
                (
                    str(self.root),
                    str(full),
                    rel_path,
                    full.name,
                    media_type,
                    author,
                    width,
                    height,
                    size_bytes,
                    duration,
                ),
            )
            return int(cur.lastrowid)

    def test_mp4_recovery_tag_is_searchable_idempotent_and_scoped(self):
        from backend.app.catalog import media_query
        from backend.app.vision import import_vision_outputs

        mid = self._insert_media("broken.mp4", media_type="video")
        self._insert_media("normal.mp4", media_type="video")
        manifests = self.root / "_MANIFESTS"
        manifests.mkdir(exist_ok=True)
        index = manifests / "frame_index.csv"
        index.write_text("media_path,frames,recovery\nbroken.mp4,recovered_123.jpg,mp4_avc\n"
                         "normal.mp4,frame_01.jpg,\n", encoding="utf-8")
        for _ in range(2):
            import_vision_outputs(self.root)
            self.assertEqual([i["id"] for i in media_query(tag="视频损坏")["items"]], [mid])
        fts_refresh()
        self.assertEqual(media_query(q="视频损坏")["total"], 1)
        with connect() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM media_tags WHERE source='media-health'").fetchone()[0], 1)
            c.execute("INSERT INTO media_tags (media_id,tag,source) VALUES (?, '视频损坏', 'manual')", (mid,))
        index.write_text("media_path,frames,recovery\nbroken.mp4,frame_01.jpg,\n", encoding="utf-8")
        import_vision_outputs(self.root)
        with connect() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT source FROM media_tags WHERE media_id=?", (mid,))], ["manual"])

    def test_damage_marker_respects_rejection_and_failed_retry(self):
        from backend.app.vision import sync_recovery_tag

        mid = self._insert_media("broken.mp4", media_type="video")
        with connect() as c:
            row = {"frames": "recovered_123.jpg", "recovery": "mp4_avc"}
            sync_recovery_tag(c, mid, row)
            sync_recovery_tag(c, mid, {"frames": "", "recovery": "", "error": "no_frames"})
            sync_recovery_tag(c, mid, {"frames": "legacy.jpg"})
            self.assertEqual(c.execute("SELECT state FROM media_tags WHERE media_id=?", (mid,)).fetchone()[0], "confirmed")
            c.execute("UPDATE media_tags SET state='rejected' WHERE media_id=?", (mid,))
            sync_recovery_tag(c, mid, row)
            self.assertEqual([r[0] for r in c.execute("SELECT state FROM media_tags WHERE media_id=?", (mid,))], ["rejected"])

    def test_caption_search_before_and_after_fts_refresh(self):
        from backend.app.catalog import media_query
        mid = self._insert_media("photo.jpg")
        with connect() as c:
            c.execute("INSERT INTO media_operations(media_id,operation,detail) VALUES (?,'vlm_caption','garden sunset')", (mid,))
        for _ in range(2):
            self.assertEqual(media_query(q="garden")["total"], 1)
            self.assertEqual(media_query(q="ga")["total"], 1)
            fts_refresh()

    def test_retranscribe_clears_previous_theme_but_preserves_rejections(self):
        mid = self._insert_media("movie.mp4", media_type="video")
        with connect() as c:
            for tag, state in (("old","pending"), ("never","rejected")):
                c.execute("INSERT INTO media_tags(media_id,tag,source,state) VALUES (?,?,'subtitle-semantic',?)", (mid,tag,state))
            save_transcript(c,mid,{"text":"","segments":[]}, "test")
            rows = c.execute("SELECT tag FROM media_tags WHERE source='subtitle-semantic'").fetchall()
            self.assertEqual([r[0] for r in rows], ["never"])

    def test_checked_group_refuses_changed_copy_or_missing_keeper(self):
        from backend.app.catalog import soft_delete_media
        ids = [self._insert_media("copy%d.jpg" % n) for n in range(3)]
        save_settings({"enable_perceptual_hash":"false"})
        with mock.patch.dict(os.environ, {"ENABLE_QUICK_HASH":"true"}):
            rebuild_similarity_index(self.root)
        with connect() as c:
            gid = c.execute("SELECT id FROM similarity_groups WHERE kind='exact'").fetchone()[0]
        (self.root/"copy1.jpg").write_bytes(b"other-file")
        with self.assertRaises((RuntimeError,ValueError)):
            soft_delete_media(ids[1], exact_group=gid)
        self.assertTrue((self.root/"copy1.jpg").exists())
        soft_delete_media(ids[2], exact_group=gid)
        self.assertFalse((self.root/"copy2.jpg").exists())
        (self.root/"copy0.jpg").unlink()
        with self.assertRaises((RuntimeError,ValueError)):
            soft_delete_media(ids[1], exact_group=gid)

    def test_hash_buckets_do_not_lose_four_distributed_bits(self):
        for n in range(2):
            self._insert_media("p%d.jpg" % n)
        save_settings({"enable_perceptual_hash":"true"})
        with mock.patch("backend.app.similarity.dhash",side_effect=["0000000000000000","0001000100010001"]):
            rebuild_similarity_index(self.root)
        with connect() as c:
            self.assertEqual(c.execute("select count(*) from similarity_groups where kind='image_phash'").fetchone()[0],1)

    def test_large_clip_group_and_invalid_vectors(self):
        from backend.app.similarity import visual_pairs
        rows = [{"vector": pack_vector([0.,0.])} for _ in range(4001)]
        rows[0] = rows[-1] = {"vector":pack_vector([1.,0.])}
        rows[2] = {"vector":pack_vector([float("nan"),0.])}
        self.assertEqual(list(visual_pairs(rows,2,.95)), [(0,4000)])

    def test_face_suggestions_expire_without_prototypes(self):
        mid = self._insert_media("x.jpg")
        folder = self.root / "_MANIFESTS"
        folder.mkdir(exist_ok=True)
        path = folder / "face_author_suggestions.csv"
        path.write_text("face_group,suggested_author\ng1,old\n")
        with connect() as c:
            c.execute("INSERT INTO media_tags(media_id,tag,source) VALUES (?,'old','face-author')",(mid,))
        match_faces_to_authors(self.root)
        with path.open(encoding="utf-8-sig") as f:
            self.assertEqual(list(csv.DictReader(f)), [])
        with connect() as c:
            self.assertFalse(c.execute("SELECT 1 FROM media_tags WHERE source='face-author'").fetchone())

    def test_ingest_clusters_before_matching(self):
        steps = [item[0] for item in ALLOWED_COMMANDS["workflow-ingest-ai"]]
        self.assertLess(steps.index("face-scan"),steps.index("face-cluster"))
        self.assertLess(steps.index("face-cluster"),steps.index("__face_author_match__"))

    def test_vlm_caption_only_is_not_sent_twice(self):
        self._insert_media("p.jpg")
        save_settings({"vlm_api_url":"https://vlm.example.com/v1"})
        with mock.patch("backend.app.vlm._call_vlm",return_value={"caption":"test","tags":[]}) as call:
            tag_media_with_vlm(self.root)
            tag_media_with_vlm(self.root)
        self.assertEqual(call.call_count,1)

    def test_vlm_rejects_outside_files(self):
        self._insert_media("p.jpg")
        save_settings({"vlm_api_url":"https://vlm.example.com/v1"})
        with tempfile.TemporaryDirectory() as d:
            outside = Path(d)/"other.jpg"
            outside.write_bytes(b"outside")
            (self.root/"p.jpg").unlink()
            (self.root/"p.jpg").symlink_to(outside)
            with mock.patch("backend.app.vlm._call_vlm",return_value={"tags":[]}) as call:
                tag_media_with_vlm(self.root)
            call.assert_not_called()

    def test_openclip_mismatched_space_and_cancel_do_not_erase_tags(self):
        mid = self._insert_media("photo.jpg")
        with connect() as c:
            c.execute("INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, 'clip_image', 'old', 2, ?, '')",
                      (mid, pack_vector([1., 0.])))
            c.execute("INSERT INTO media_tags(media_id,tag,source) VALUES (?,'previous','openclip-multi')", (mid,))
        with mock.patch("backend.app.search._load_openclip_text_backend",return_value={"model":"different"}):
            self.assertFalse(retag_vision_multilabel(self.root)["ok"])
        cancelled = mock.Mock(side_effect=[False,True])
        result = retag_vision_multilabel(self.root, text_encoder=lambda texts, model: [[1.,0.]] * len(texts),
                                         cancel_check=cancelled)
        self.assertTrue(result["cancelled"])
        with connect() as c:
            self.assertEqual(c.execute("SELECT tag FROM media_tags").fetchone()[0],"previous")

    def test_vlm_transport_and_invalid_output(self):
        from backend.app.vlm import _open_chat, _chat_content
        import urllib.request
        with mock.patch.dict(os.environ, {"APP_LOCAL_ONLY":"false","ALLOW_CUSTOM_VLM_URL":"false"}):
            with self.assertRaises(ValueError):
                validate_vlm_url("https://vlm.example.com/?query=value")
            request = urllib.request.Request("https://vlm.example.com/v1/chat/completions")
            with mock.patch("socket.getaddrinfo", return_value=[(2,1,6,"",("127.0.0.1",443))]):
                with self.assertRaises(ValueError):
                    _open_chat(request,1)
        self.assertEqual(_chat_content({"choices":[]}),"")
        self.assertEqual(_parse_vlm_json("[]")["tags"],[])

    def test_vlm_translation_is_opt_in(self):
        from backend.app.search import openclip_text_vector
        with mock.patch("backend.app.search._load_openclip_text_backend",return_value={"model":"ViT-L-14"}), \
             mock.patch("backend.app.vlm.translate_visual_query_with_llm",return_value="garden") as translate, \
             mock.patch("backend.app.search.translate_visual_query_to_english",return_value="garden"):
            openclip_text_vector("花园")
            translate.assert_not_called()
            save_settings({"vlm_translate_queries":"true"})
            openclip_text_vector("花园")
            translate.assert_called_once()

    def test_vision_taxonomy_dimensions_and_translation(self) -> None:
        entries = load_vision_prompts()
        dims = {item["dimension"] for item in entries}
        tags = {item["tag"] for item in entries}
        self.assertGreaterEqual(len(entries), 60)
        self.assertGreaterEqual(len(dims), 8)
        self.assertIn("堆堆袜", tags)
        self.assertIn("白色穿搭", tags)

        en_socks = translate_visual_query_to_english("找一个穿着堆堆袜的女性").lower()
        self.assertIn("loose socks", en_socks)
        self.assertIn("woman", en_socks)

        en_white = translate_visual_query_to_english("穿着白色的女性").lower()
        self.assertIn("white", en_white)
        self.assertIn("woman", en_white)

    def test_retag_vision_multilabel_preserves_manual_and_rejected(self) -> None:
        media_id = self._insert_media("Actors/A/Photos/sock.jpg")
        vec = [1.0, 0.0, 0.0, 0.0]
        with connect() as conn:
            conn.execute(
                "INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, 'clip_image', 'stub', 4, ?, '')",
                (media_id, pack_vector(vec)),
            )
            conn.execute(
                "INSERT INTO media_tags(media_id, tag, category, confidence, source, state) VALUES (?, '手工标签', 'custom', 1.0, 'manual', 'confirmed')",
                (media_id,),
            )
            conn.execute(
                "INSERT INTO media_tags(media_id, tag, category, confidence, source, state) VALUES (?, '堆堆袜', 'legwear_footwear', 0.9, 'openclip-multi', 'rejected')",
                (media_id,),
            )

        def fake_encoder(texts: list[str], _model_name: str = "") -> list[list[float]]:
            out = []
            for text in texts:
                low = text.lower()
                if "loose socks" in low or "slouch socks" in low:
                    out.append([1.0, 0.0, 0.0, 0.0])
                elif "white clothing" in low or "white outfit" in low:
                    out.append([0.95, 0.1, 0.0, 0.0])
                else:
                    out.append([0.0, 1.0, 0.0, 0.0])
            return out

        res = retag_vision_multilabel(
            self.root,
            min_score=0.5,
            max_tags=6,
            text_encoder=fake_encoder,
        )
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["tags_assigned"], 1)
        with connect() as conn:
            rows = conn.execute(
                "SELECT tag, source, state FROM media_tags WHERE media_id=?",
                (media_id,),
            ).fetchall()
        by_tag = {str(r["tag"]): (str(r["source"]), str(r["state"])) for r in rows}
        self.assertEqual(by_tag.get("手工标签"), ("manual", "confirmed"))
        self.assertEqual(by_tag.get("堆堆袜"), ("openclip-multi", "rejected"))
        self.assertIn("白色穿搭", by_tag)
        self.assertEqual(by_tag["白色穿搭"][0], "openclip-multi")

    def test_semantic_search_clip_cjk_query_without_tags(self) -> None:
        media_id = self._insert_media("Actors/Unlabeled/Photos/img1.jpg")
        with connect() as conn:
            conn.execute(
                "INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, 'clip_image', 'stub-clip', 4, ?, '')",
                (media_id, pack_vector([1.0, 0.0, 0.0, 0.0])),
            )

        understanding = understand_search_query("穿着堆堆袜的女性")
        self.assertEqual(understanding.get("intent", {}).get("must") or [], [])

        captured_queries: list[str] = []

        def fake_text_vec(text: str) -> tuple[list[float], str]:
            captured_queries.append(text)
            return ([1.0, 0.0, 0.0, 0.0], "stub-clip")

        with mock.patch("backend.app.search.openclip_text_vector", side_effect=fake_text_vec):
            res = semantic_media_search("穿着堆堆袜的女性", limit=10)
        self.assertGreaterEqual(res["total"], 1)
        first = res["items"][0]
        self.assertEqual(first["id"], media_id)
        reasons = " ".join(first.get("match_reasons") or [])
        self.assertIn("画面语义", reasons)

        # Verify openclip_text_vector translates CJK before encoding
        tokenized_inputs: list[str] = []

        class _FakeNoGrad:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _FakeTensor:
            def __init__(self, vals):
                self.vals = vals

            def to(self, _device):
                return self

            def norm(self, dim=-1, keepdim=True):
                return 1.0

            def __itruediv__(self, _other):
                return self

            def detach(self):
                return self

            def cpu(self):
                return self

            def tolist(self):
                return self.vals

            def __getitem__(self, idx):
                return _FakeTensor(self.vals[idx])

        class _FakeTorch:
            @staticmethod
            def no_grad():
                return _FakeNoGrad()

        class _FakeModel:
            @staticmethod
            def encode_text(_tokens):
                return _FakeTensor([[0.1, 0.2]])

        def _fake_tokenizer(texts):
            tokenized_inputs.extend(texts)
            return _FakeTensor(texts)

        fake_backend = {
            "torch": _FakeTorch(),
            "tokenizer": _fake_tokenizer,
            "device": "cpu",
            "model_instance": _FakeModel(),
            "model": "stub-clip",
        }
        with mock.patch("backend.app.search._load_openclip_text_backend", return_value=fake_backend):
            vec, model_name = openclip_text_vector("穿着白色的女性")
        self.assertEqual(vec, [0.1, 0.2])
        self.assertEqual(model_name, "stub-clip")
        called_text = tokenized_inputs[0].lower()
        self.assertIn("white", called_text)
        self.assertIn("woman", called_text)

    def test_speech_empty_tags_subtitle_themes_and_multipoint_ffmpeg(self) -> None:
        video_id = self._insert_media("Actors/B/Videos/clip.mp4", media_type="video", duration=120.0)
        silent_id = self._insert_media("Actors/B/Videos/silent.mp4", media_type="video", duration=60.0)
        with connect() as conn:
            save_transcript(
                conn,
                video_id,
                {"text": "", "segments": [], "language": "zh", "engine": "sensevoice-gguf", "tag_text": "<|BGM|>"},
                "SenseVoiceSmall.gguf",
                include_text_tags=True,
            )
            save_transcript(
                conn,
                silent_id,
                {"text": "", "segments": [], "language": "zh", "engine": "sensevoice-gguf", "tag_text": ""},
                "SenseVoiceSmall.gguf",
                include_text_tags=True,
            )
            tags = {
                str(r["tag"])
                for r in conn.execute("SELECT tag FROM media_tags WHERE media_id=?", (video_id,)).fetchall()
            }
            silent_tags = {
                str(r["tag"])
                for r in conn.execute("SELECT tag FROM media_tags WHERE media_id=?", (silent_id,)).fetchall()
            }
        self.assertIn("纯背景音乐", tags)
        self.assertIn("无对白", silent_tags)

        def fake_embed(text: str) -> list[float]:
            if "闲聊" in text or "日常" in text or "聊" in text:
                return [1.0, 0.0, 0.0]
            return [0.0, 1.0, 0.0]

        with mock.patch("backend.app.search.bge_text_vector", side_effect=fake_embed):
            theme_tags = subtitle_semantic_tags("今天我们日常闲聊一下")
        self.assertTrue(theme_tags)

        cmd = build_multipoint_ffmpeg_command(
            self.root / "in.mp4",
            self.root / "out.wav",
            120.0,
            sample_seconds=10,
            points=3,
        )
        self.assertIn("-filter_complex", cmd)
        idx = cmd.index("-filter_complex")
        self.assertIn("concat=n=3", cmd[idx + 1])

    def test_face_author_matching_space_isolation(self) -> None:
        m_known = self._insert_media("Actors/Alice/Photos/a1.jpg", author="Alice")
        m_unknown_same = self._insert_media("Review/u1.jpg", author="")
        m_unknown_diff_space = self._insert_media("Review/u2.jpg", author="")
        self.assertNotEqual(m_known, m_unknown_same)

        manifests = self.root / "_MANIFESTS"
        manifests.mkdir(parents=True, exist_ok=True)
        with (manifests / "face_index.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["media_path", "frame_path", "bbox", "face_index", "embedding_space", "embedding"])
            w.writeheader()
            w.writerow({
                "media_path": "Actors/Alice/Photos/a1.jpg",
                "frame_path": "f1.jpg",
                "bbox": "0,0,10,10",
                "face_index": "0",
                "embedding_space": "buffalo_l",
                "embedding": json.dumps([1.0, 0.0, 0.0, 0.0]),
            })
            w.writerow({
                "media_path": "Review/u1.jpg",
                "frame_path": "f2.jpg",
                "bbox": "0,0,10,10",
                "face_index": "0",
                "embedding_space": "buffalo_l",
                "embedding": json.dumps([0.99, 0.05, 0.0, 0.0]),
            })
            w.writerow({
                "media_path": "Review/u2.jpg",
                "frame_path": "f3.jpg",
                "bbox": "0,0,10,10",
                "face_index": "0",
                "embedding_space": "other_model",
                "embedding": json.dumps([1.0, 0.0, 0.0, 0.0]),
            })
        with (manifests / "face_groups.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["face_group", "media_path", "frame_path", "bbox", "face_index"])
            w.writeheader()
            w.writerow({"face_group": "FG_SAME", "media_path": "Review/u1.jpg", "frame_path": "f2.jpg", "bbox": "0,0,10,10", "face_index": "0"})
            w.writerow({"face_group": "FG_DIFF", "media_path": "Review/u2.jpg", "frame_path": "f3.jpg", "bbox": "0,0,10,10", "face_index": "0"})

        res = match_faces_to_authors(self.root, threshold=0.65)
        self.assertTrue(res["ok"])
        self.assertEqual(res["suggestions"], 1)
        self.assertEqual(res["tagged_media"], 1)

        with (manifests / "face_author_suggestions.csv").open("r", encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["face_group"], "FG_SAME")
        self.assertEqual(rows[0]["suggested_author"], "Alice")

        with connect() as conn:
            u1_tags = conn.execute("SELECT tag, category, source FROM media_tags WHERE media_id=?", (m_unknown_same,)).fetchall()
            u2_tags = conn.execute("SELECT tag FROM media_tags WHERE media_id=?", (m_unknown_diff_space,)).fetchall()
        self.assertEqual(len(u1_tags), 1)
        self.assertEqual(str(u1_tags[0]["category"]), "author_candidate")
        self.assertEqual(str(u1_tags[0]["source"]), "face-author")
        self.assertEqual(u2_tags, [])

    def test_similarity_hamming_duration_guard_and_quality_ranking(self) -> None:
        self.assertEqual(hamming_distance_hex("ff00", "ff00"), 0)
        self.assertEqual(hamming_distance_hex("ff00", "fe00"), 1)
        self.assertEqual(hamming_distance_hex("0000", "ffff"), 16)

        # Quality rank sorts ascending (smaller tuple = preferred keep copy).
        # Higher resolution beats larger file size; transcript beats missing transcript at same res.
        low_res_big = {"id": 1, "width": 640, "height": 480, "size_bytes": 999999}
        high_res_small = {"id": 2, "width": 1920, "height": 1080, "size_bytes": 1000}
        self.assertLess(_rank_key(high_res_small, "quality", set()), _rank_key(low_res_big, "quality", set()))
        same_res_sub = {"id": 3, "width": 1920, "height": 1080, "size_bytes": 500}
        self.assertLess(_rank_key(same_res_sub, "quality", {3}), _rank_key(high_res_small, "quality", {3}))

        # Visual near-duplicate video duration guard: 10s vs 60s must NOT group even with identical vector.
        v1 = self._insert_media("Actors/V/v1.mp4", media_type="video", duration=10.0)
        v2 = self._insert_media("Actors/V/v2.mp4", media_type="video", duration=60.0)
        v3 = self._insert_media("Actors/V/v3.mp4", media_type="video", duration=11.0)
        with connect() as conn:
            for vid in (v1, v2, v3):
                conn.execute(
                    "INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, 'clip_image', 'stub', 4, ?, '')",
                    (vid, pack_vector([1.0, 0.0, 0.0, 0.0])),
                )
        res = rebuild_similarity_index(self.root)
        self.assertGreaterEqual(res["groups"], 1)
        with connect() as conn:
            members = conn.execute(
                """
                SELECT g.kind, m.media_id
                FROM similarity_groups g
                JOIN similarity_members m ON m.group_id = g.id
                WHERE g.kind = 'visual_near_dup'
                """
            ).fetchall()
        grouped_ids = {int(r["media_id"]) for r in members}
        self.assertEqual(grouped_ids, {v1, v3})

    def test_vlm_json_url_guard_and_mocked_tagging(self) -> None:
        parsed = _parse_vlm_json('```json\n{"caption": "白裙堆堆袜", "tags": ["白色穿搭", "堆堆袜", "堆堆袜"]}\n```')
        self.assertEqual(parsed["caption"], "白裙堆堆袜")
        self.assertEqual(parsed["tags"], ["白色穿搭", "堆堆袜"])

        with mock.patch.dict(os.environ, {"APP_LOCAL_ONLY": "false", "ALLOW_CUSTOM_VLM_URL": "false"}):
            with self.assertRaises(ValueError):
                validate_vlm_url("http://127.0.0.1:11434/v1")
            self.assertEqual(validate_vlm_url("https://vlm.example.com/v1"), "https://vlm.example.com/v1")

        media_id = self._insert_media("Actors/C/Photos/c1.jpg")
        from PIL import Image
        Image.new("RGB", (24, 24)).save(self.root / "Actors/C/Photos/c1.jpg")
        save_settings({"vlm_api_url": "https://vlm.example.com/v1", "vlm_model": "test-vl"})
        fake_response_body = json.dumps({
            "choices": [{"message": {"content": '{"caption":"穿着白色堆堆袜","tags":["堆堆袜","白色穿搭"]}'}}]
        }).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch.dict(os.environ, {"APP_LOCAL_ONLY": "false", "ALLOW_CUSTOM_VLM_URL": "false"}):
            with mock.patch("backend.app.vlm._open_chat", return_value=_FakeResp(fake_response_body)):
                res = tag_media_with_vlm(self.root, limit=5)
        self.assertTrue(res["ok"])
        self.assertEqual(res["processed"], 1)
        self.assertEqual(res["tags_added"], 2)
        with connect() as conn:
            tags = conn.execute(
                "SELECT tag, category, source, state FROM media_tags WHERE media_id=? AND source='vlm'",
                (media_id,),
            ).fetchall()
        self.assertEqual({str(r["tag"]) for r in tags}, {"堆堆袜", "白色穿搭"})
        self.assertTrue(all(str(r["category"]) == "vlm_open" and str(r["state"]) == "pending" for r in tags))

    def test_settings_and_jobs_registration(self) -> None:
        for cmd in (
            "workflow-ingest-ai",
            "retag-vision-multilabel",
            "match-face-authors",
            "vlm-tag-sample",
            "vlm-tag-batch",
            "model-pull-siglip2-vit-l-256",
            "model-pull-siglip2-so400m-378",
            "model-pull-siglip2-vit-b-256",
            "model-pull-faster-whisper-large-v3-turbo",
            "model-pull-openclip-xlm-roberta-b32",
            "model-pull-openclip-xlm-roberta-h14",
        ):
            self.assertIn(cmd, ALLOWED_COMMANDS)
        for stage in ("__vision_multitag__", "__face_author_match__", "__vlm_tag_sample__", "__vlm_tag_batch__"):
            self.assertIn(stage, PIPELINE_STAGES)

        cfg = persist_settings(
            SettingsRequest(
                media_root=str(self.root),
                output_root=str(self.root),
                audio_tag_mode="sensevoice-multipoint",
                vision_multitag_threshold=0.01,  # clamped to 0.10
                vision_multitag_max=99,  # clamped to 20
                face_author_threshold=0.99,  # clamped to 0.95
                similarity_visual_threshold=0.50,  # clamped to 0.85
                similarity_keep_strategy="quality",
                monitor_workflow="workflow-ingest-ai",
                bge_subtitle_autotag=False,
                enable_perceptual_hash=True,
                vlm_api_url="https://vlm.example.com/v1",
                vlm_model="qwen2.5-vl",
            )
        )
        self.assertEqual(cfg["audio_tag_mode"], "sensevoice-multipoint")
        self.assertAlmostEqual(cfg["vision_multitag_threshold"], 0.10)
        self.assertEqual(cfg["vision_multitag_max"], 20)
        self.assertAlmostEqual(cfg["face_author_threshold"], 0.95)
        self.assertAlmostEqual(cfg["similarity_visual_threshold"], 0.85)
        self.assertEqual(cfg["similarity_keep_strategy"], "quality")
        self.assertEqual(cfg["monitor_workflow"], "workflow-ingest-ai")
        self.assertFalse(cfg["bge_subtitle_autotag"])
        self.assertEqual(default_settings()["vlm_model"], "qwen2.5-vl")

        with mock.patch.dict(os.environ, {"APP_LOCAL_ONLY": "false", "ALLOW_CUSTOM_VLM_URL": "false"}):
            with self.assertRaises(HTTPException):
                persist_settings(
                    SettingsRequest(
                        media_root=str(self.root),
                        output_root=str(self.root),
                        vlm_api_url="http://127.0.0.1:11434/v1",
                    )
                )


    def test_multilingual_openclip_sends_raw_chinese(self) -> None:
        self.assertTrue(is_multilingual_openclip_model("openclip:xlm-roberta-base-ViT-B-32:laion5b_s13b_b90k"))
        self.assertFalse(is_multilingual_openclip_model("openclip:ViT-L-14:laion2b_s32b_b82k"))

        tokenized: list[str] = []

        class _NoGrad:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _Tensor:
            def __init__(self, vals):
                self.vals = vals

            def to(self, _dev):
                return self

            def norm(self, dim=-1, keepdim=True):
                return 1.0

            def __itruediv__(self, _other):
                return self

            def detach(self):
                return self

            def cpu(self):
                return self

            def tolist(self):
                return self.vals

            def __getitem__(self, idx):
                return _Tensor(self.vals[idx])

        fake_backend = {
            "torch": type("T", (), {"no_grad": staticmethod(lambda: _NoGrad())})(),
            "tokenizer": lambda texts: (tokenized.extend(texts) or _Tensor(texts)),
            "device": "cpu",
            "model_instance": type("M", (), {"encode_text": staticmethod(lambda _t: _Tensor([[0.3, 0.4]]))})(),
            "model": "openclip:xlm-roberta-base-ViT-B-32:laion5b_s13b_b90k",
        }
        raw_query = "撑着透明雨伞走在雨中的短发女孩"
        with mock.patch("backend.app.search._load_openclip_text_backend", return_value=fake_backend):
            vec, model_name = openclip_text_vector(raw_query)
        self.assertEqual(vec, [0.3, 0.4])
        self.assertIn("xlm-roberta", model_name)
        self.assertEqual(tokenized, [raw_query])

    def test_llm_query_translation_and_cache(self) -> None:
        _QUERY_TRANSLATION_CACHE.clear()
        save_settings({"vlm_api_url": "https://vlm.example.com/v1", "vlm_model": "qwen2.5-vl"})
        query = "撑着透明雨伞走在雨中的短发女孩"
        fake_body = json.dumps({
            "choices": [{"message": {"content": '"short-haired girl holding a clear umbrella walking in the rain"'}}]
        }).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch.dict(os.environ, {"APP_LOCAL_ONLY": "false", "ALLOW_CUSTOM_VLM_URL": "false"}):
            with mock.patch("backend.app.vlm._open_chat", return_value=_FakeResp(fake_body)) as urlopen_mock:
                first = translate_visual_query_with_llm(query)
                second = translate_visual_query_with_llm(query)
        self.assertEqual(first, "short-haired girl holding a clear umbrella walking in the rain")
        self.assertEqual(second, first)
        self.assertEqual(urlopen_mock.call_count, 1)

    def test_offline_bge_fallback_for_unseen_cjk(self) -> None:
        def fake_embed(text: str) -> list[float]:
            if "荧光" in text or "霓虹" in text or "neon" in text.lower():
                return [1.0, 0.0, 0.0]
            return [0.0, 1.0, 0.0]

        result = translate_visual_query_to_english("荧光氛围", semantic_fallback=fake_embed)
        self.assertTrue(result.lower().startswith("a photo of"))
        self.assertIn("neon", result.lower())

    def test_vlm_caption_indexed_into_semantic_and_fts(self) -> None:
        media_id = self._insert_media("Actors/D/Photos/rain.jpg")
        from PIL import Image
        Image.new("RGB", (24, 24)).save(self.root / "Actors/D/Photos/rain.jpg")
        save_settings({"vlm_api_url": "https://vlm.example.com/v1", "vlm_model": "test-vl"})
        caption_text = "撑着透明雨伞走在霓虹雨夜街头的短发女孩"
        fake_response_body = json.dumps({
            "choices": [{"message": {"content": json.dumps({"caption": caption_text, "tags": ["雨夜", "透明雨伞"]}, ensure_ascii=False)}}]
        }).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch.dict(os.environ, {"APP_LOCAL_ONLY": "false", "ALLOW_CUSTOM_VLM_URL": "false"}):
            with mock.patch("backend.app.vlm._open_chat", return_value=_FakeResp(fake_response_body)):
                res = tag_media_with_vlm(self.root, limit=5)
        self.assertTrue(res["ok"])

        sem_res = rebuild_semantic_index(self.root, mode="text")
        self.assertGreaterEqual(sem_res["text"], 1)
        with connect() as conn:
            emb_row = conn.execute(
                "SELECT text FROM media_embeddings WHERE media_id=? AND kind IN ('text','bge_text') LIMIT 1",
                (media_id,),
            ).fetchone()
            self.assertIsNotNone(emb_row)
            self.assertIn("透明雨伞", str(emb_row["text"]))

        fts_refresh()
        with connect() as conn:
            if fts_enabled(conn):
                hit = conn.execute(
                    "SELECT rowid FROM media_fts WHERE media_fts MATCH '\"透明雨伞\"'"
                ).fetchall()
                self.assertIn(media_id, [int(r["rowid"]) for r in hit])

    def test_mixed_clip_models_score_separately(self):
        models = ["openclip:ViT-L-14:laion2b_s32b_b82k", "openclip:ViT-L-16-SigLIP2-256:webli",
                  "openclip:ViT-SO400M-14-SigLIP2-378:webli"]
        vectors = {model:[float(i == n) for i in range(3)] for n,model in enumerate(models)}
        for i,model in enumerate(models):
            mid = self._insert_media(f"{i}.jpg")
            with connect() as c:
                c.execute("INSERT INTO media_embeddings(media_id,kind,model,dim,vector,text) VALUES (?,'clip_image',?,3,?,'')",
                          (mid,model,pack_vector(vectors[model])))
        def query(text,expected_model="",**kwargs):
            label = expected_model or models[1]
            return vectors[label],label
        with mock.patch("backend.app.search.openclip_text_vector",side_effect=query), mock.patch("backend.app.search.bge_text_vector",return_value=[]):
            result = semantic_media_search("waterfall")
            self.assertEqual(result["total"],3)
            self.assertEqual(len({row["id"] for row in result["items"]}),3)

    def test_siglip_missing_logits_preserve_tags(self):
        mid=self._insert_media("sig.jpg")
        with connect() as c:
            c.execute("INSERT INTO media_embeddings(media_id,kind,model,dim,vector,text) VALUES (?,'clip_image','openclip:ViT-L-16-SigLIP2-256:webli',2,?,'')",(mid,pack_vector([1.,0.])))
            c.execute("INSERT INTO media_tags(media_id,tag,source) VALUES (?,'original','openclip-multi')",(mid,))
        for params in (None,(float("nan"),0.),(0.,0.)):
            result=retag_vision_multilabel(self.root,min_score=.8,text_encoder=lambda texts,_:[[.2,.96**.5]]*len(texts),logit_params=params)
            self.assertFalse(result["ok"])
            with connect() as c:
                self.assertEqual([r[0] for r in c.execute("SELECT tag FROM media_tags")],["original"])

    def test_siglip2_defaults_registry_and_sigmoid_scoring(self) -> None:
        cfg = default_settings()
        self.assertEqual(cfg["openclip_model"], "ViT-L-16-SigLIP2-256")
        self.assertEqual(cfg["openclip_pretrained"], "webli")
        self.assertEqual(cfg["openclip_strong_model"], "ViT-SO400M-14-SigLIP2-378")
        self.assertEqual(cfg["openclip_strong_pretrained"], "webli")

        for mid in ("siglip2-vit-l-256", "siglip2-so400m-378", "siglip2-vit-b-256", "faster-whisper-large-v3-turbo"):
            self.assertIn(mid, MODEL_REGISTRY)
        self.assertTrue(MODEL_REGISTRY["siglip2-vit-l-256"]["recommended"])
        self.assertFalse(MODEL_REGISTRY["openclip-vit-l"]["recommended"])

        # Verify expected_model parsing forwards model/pretrained override to loader.
        with mock.patch("backend.app.search._load_openclip_text_backend", return_value=None) as loader_mock:
            out = openclip_text_vectors_batch(["test"], expected_model="openclip:ViT-L-16-SigLIP2-256:webli")
        self.assertEqual(out, [])
        loader_mock.assert_called_once_with("ViT-L-16-SigLIP2-256", "webli")

        # Verify SigLIP 2 sigmoid scoring inside retag_vision_multilabel.
        media_id = self._insert_media("Actors/Sig/Photos/s1.jpg")
        with connect() as conn:
            conn.execute(
                "INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, 'clip_image', 'openclip:ViT-L-16-SigLIP2-256:webli', 4, ?, '')",
                (media_id, pack_vector([1.0, 0.0, 0.0, 0.0])),
            )

        def sig_encoder(texts: list[str], _model: str) -> list[list[float]]:
            return [[1.0, 0.0, 0.0, 0.0] if "white" in t.lower() else [0.0, 1.0, 0.0, 0.0] for t in texts]

        # With logit_scale=100.0, logit_bias=-10.0, dot=1.0 -> sigmoid(90) ~= 1.0, dot=0.0 -> sigmoid(-10) ~= 0.0.
        res = retag_vision_multilabel(
            self.root,
            min_score=0.5,
            max_tags=6,
            text_encoder=sig_encoder,
            logit_params=(100.0, -10.0),
        )
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["tags_assigned"], 1)
        with connect() as conn:
            rows = conn.execute(
                "SELECT tag, confidence, state FROM media_tags WHERE media_id=? AND source='openclip-multi'",
                (media_id,),
            ).fetchall()
        self.assertTrue(any(float(r["confidence"]) >= 0.9 for r in rows))

    def test_semantic_search_two_pass_pagination_and_diagnostics_openclip_multi(self) -> None:
        from backend.app.diagnostics import media_index_diagnostics

        ids = [self._insert_media(f"Actors/S/Photos/m{i}.jpg") for i in range(4)]
        with connect() as conn:
            for idx, mid in enumerate(ids):
                vec = [1.0 - idx * 0.05, idx * 0.05, 0.0, 0.0]
                conn.execute(
                    "INSERT INTO media_embeddings(media_id, kind, model, dim, vector, text) VALUES (?, 'text', 'local-hash-128', 4, ?, ?)",
                    (mid, pack_vector(vec), f"sample item {idx}"),
                )
            conn.execute(
                "INSERT INTO media_tags(media_id, tag, category, confidence, source, state) VALUES (?, 'JK学生', 'clothing_style', 0.9, 'openclip-multi', 'confirmed')",
                (ids[2],),
            )
            conn.execute(
                "INSERT INTO media_tags(media_id, tag, category, confidence, source, state) VALUES (?, 'JK学生', 'clothing_style', 0.9, 'openclip-multi', 'confirmed')",
                (ids[3],),
            )

        with mock.patch("backend.app.search.hashed_text_vector", return_value=[1.0, 0.0, 0.0, 0.0]):
            with mock.patch("backend.app.search.bge_text_vector", return_value=[]):
                # Fast path (no intent): exact total + paginated slice + match_reasons.
                page1 = semantic_media_search("sample", limit=2, offset=0)
                page2 = semantic_media_search("sample", limit=2, offset=2)
                self.assertEqual(page1["total"], 4)
                self.assertEqual([item["id"] for item in page1["items"]], [ids[0], ids[1]])
                self.assertEqual([item["id"] for item in page2["items"]], [ids[2], ids[3]])
                self.assertTrue(page1["items"][0]["match_reasons"])

                # Intent path (must/prefer): filters strictly via hydrated tags.
                filtered = semantic_media_search(
                    "sample",
                    limit=10,
                    offset=0,
                    intent={"must": ["JK学生"], "prefer": []},
                )
                self.assertEqual(filtered["total"], 2)
                self.assertEqual([item["id"] for item in filtered["items"]], [ids[2], ids[3]])

        diag = media_index_diagnostics(self.root, bypass_cache=True)
        cov = {item["id"]: item for item in diag["coverage"]}
        self.assertEqual(cov["vision_labels"]["ready"], 2)


if __name__ == "__main__":
    unittest.main()
