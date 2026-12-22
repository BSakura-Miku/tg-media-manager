from __future__ import annotations

import json
import os
import secrets
import threading
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend.app.db import connect, init_db, save_settings
from backend.app.main import app


class TestMcpServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_file = self.root / "app.db"
        self.key = secrets.token_urlsafe(32)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "APP_DB": str(self.db_file),
                "MEDIA_ROOT": str(self.root),
                "MEDIA_OUTPUT_ROOT": str(self.root),
                "BROWSE_ROOTS": str(self.root),
                "MCP_ENABLED": "true",
                "MCP_ALLOW_JOBS": "true",
                "MCP_ALLOW_WRITES": "true",
                "MCP_API_KEY": self.key,
            },
            clear=False,
        )
        self.env_patch.start()
        init_db()
        save_settings({"media_root": str(self.root), "output_root": str(self.root)})
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def _insert_media(self, rel_path: str) -> int:
        full = self.root / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(b"sample")
        with connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO media_items(
                    root, path, relative_path, filename, media_type, author,
                    width, height, size_bytes, mtime, risk_state
                ) VALUES (?, ?, ?, ?, 'photo', 'Alice', 1920, 1080, 6, 1000, 'normal')
                """,
                (str(self.root), str(full), rel_path, full.name),
            )
            return int(cur.lastrowid)

    def _rpc(self, method: str, params: dict | None = None, *, headers: dict | None = None, msg_id: int = 1):
        payload: dict = {"jsonrpc": "2.0", "id": msg_id, "method": method}
        if params is not None:
            payload["params"] = params
        hdrs = {"Authorization": "Bearer " + self.key} if headers is None else headers
        return self.client.post("/mcp", json=payload, headers=hdrs)

    def _call_tool(self, name: str, arguments: dict | None = None) -> tuple[dict, bool]:
        resp = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        self.assertEqual(resp.status_code, 200)
        result = resp.json()["result"]
        text = result["content"][0]["text"]
        if result["isError"]:
            return {"error": text}, True
        return json.loads(text), False

    def test_batch_rollback_is_exact_and_idempotent(self):
        mid = self._insert_media("x.jpg")
        for key in ("a", "b"):
            self.assertFalse(
                self._call_tool(
                    "batch_update_tags",
                    {"batch_id": key, "items": [{"media_id": mid, "tags": [key], "caption": key}]},
                )[1]
            )
        for _ in range(2):
            self.assertFalse(self._call_tool("rollback_mcp_batch", {"batch_id": "a"})[1])
        with connect() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT tag FROM media_tags")], ["b"])
            self.assertEqual(
                [r[0] for r in c.execute("SELECT detail FROM media_operations WHERE operation='vlm_caption'")],
                ["b"],
            )

    def test_repeated_tag_conflict_and_restore(self):
        mid = self._insert_media("x.jpg")
        for key in ("a", "b"):
            args = {"batch_id": key, "items": [{"media_id": mid, "tags": ["shared"], "category": key}]}
            self.assertFalse(self._call_tool("batch_update_tags", args)[1])
            self.assertTrue(self._call_tool("batch_update_tags", args)[1])
        self.assertTrue(self._call_tool("rollback_mcp_batch", {"batch_id": "a"})[1])
        self.assertFalse(self._call_tool("rollback_mcp_batch", {"batch_id": "b"})[1])
        with connect() as c:
            self.assertEqual(c.execute("SELECT category FROM media_tags").fetchone()[0], "a")

    def test_scope_and_rejections(self):
        visible = self._insert_media("ok.jpg")
        for n, change in enumerate(
            ("root='other'", "risk_state='review'", "risk_state='deleted'", "missing_since='now'")
        ):
            mid = self._insert_media(f"hidden{n}.jpg")
            with connect() as c:
                c.execute(f"UPDATE media_items SET {change} WHERE id=?", (mid,))
                c.execute("INSERT INTO media_tags(media_id,tag) VALUES (?, 'old')", (mid,))
            self.assertTrue(self._call_tool("get_media_detail", {"media_id": mid})[1])
            self.assertTrue(
                self._call_tool(
                    "batch_update_tags",
                    {"items": [{"media_id": visible, "tags": ["bad"]}, {"media_id": mid, "tags": ["bad"]}]},
                )[1]
            )
        with connect() as c:
            c.execute(
                "INSERT INTO media_tags(media_id,tag,source,state) VALUES (?, 'no','vlm','rejected')", (visible,)
            )
            c.execute(
                "INSERT INTO tag_feedback(media_id,tag,category,verdict) VALUES (?, 'never','custom',-1)",
                (visible,),
            )
        self._call_tool("batch_update_tags", {"items": [{"media_id": visible, "tags": ["no", "never", "old"]}]})
        self._call_tool("merge_tags", {"source_tags": ["old"], "target_tag": "no"})
        with connect() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM media_tags WHERE tag='old'").fetchone()[0], 5)
            self.assertFalse(
                c.execute(
                    "SELECT 1 FROM media_tags WHERE tag IN ('bad','never','no') AND state!='rejected'"
                ).fetchone()
            )

    def test_read_only_and_constrained_jobs(self):
        with mock.patch.dict(os.environ, {"MCP_ALLOW_JOBS": "false", "MCP_ALLOW_WRITES": "false"}):
            names = [t["name"] for t in self._rpc("tools/list").json()["result"]["tools"]]
            self.assertNotIn("start_job", names)
            self.assertNotIn("batch_update_tags", names)
            self.assertTrue(self._call_tool("manage_saved_searches", {"action": "create", "name": "no"})[1])
            self.assertTrue(self._call_tool("start_job", {"command": "index-similarity"})[1])
        for cmd in ("vlm-tag-batch", "vlm-tag-sample", "model-pull-recommended", "apply"):
            self.assertTrue(self._call_tool("start_job", {"command": cmd})[1])
        self.assertTrue(
            self._call_tool("start_job", {"command": "index-metadata", "options": {"allow_shrink": True}})[1]
        )
        with connect() as c:
            self.assertFalse(c.execute("SELECT 1 FROM jobs").fetchone())

    def test_private_detail_and_job_summary(self):
        mid = self._insert_media("x.jpg")
        with connect() as c:
            c.execute("INSERT INTO media_transcripts(media_id,text) VALUES (?,?)", (mid, "x" * 600))
            roots = json.dumps([str(self.root), str(self.root), os.getenv("MEDIA_SOURCE_DIRS", "")])
            sql = "INSERT INTO jobs(command,status,stdout,roots_json) VALUES ('index-metadata','done','private',?)"
            local = c.execute(sql, (roots,)).lastrowid
            other = c.execute(sql, ("[]",)).lastrowid
        data, err = self._call_tool("get_media_detail", {"media_id": mid})
        self.assertFalse(err)
        self.assertEqual(len(data["transcript"]["text"]), 500)
        self.assertNotIn("path", data)
        data, err = self._call_tool("get_job_log", {"job_id": local})
        self.assertFalse(err)
        self.assertNotIn("stdout", data)
        self.assertTrue(self._call_tool("get_job_log", {"job_id": other})[1])

    def test_no_write_via_notification(self):
        mid = self._insert_media("x.jpg")
        response = self._rpc(
            "tools/call",
            {"name": "batch_update_tags", "arguments": {"items": [{"media_id": mid, "tags": ["no"]}]}},
            msg_id=None,
        )
        self.assertEqual(response.status_code, 202)
        with connect() as c:
            self.assertFalse(c.execute("SELECT 1 FROM media_tags").fetchone())

    def test_rpc_off_event_loop(self):
        import asyncio
        from backend.app import mcp_server
        from starlette.requests import Request

        async def run():
            async def receive():
                return {"type": "http.request", "body": b'{"jsonrpc":"2.0","method":"ping","id":1}'}

            request = Request({"type": "http", "headers": []}, receive)
            with (
                mock.patch.object(mcp_server, "_check_mcp_auth", return_value=None),
                mock.patch.object(
                    mcp_server, "_dispatch_rpc", side_effect=lambda _: {"worker": threading.get_ident()}
                ),
            ):
                result = await mcp_server.mcp_post(request)
                self.assertNotEqual(threading.get_ident(), json.loads(result.body)["worker"])

        asyncio.run(run())

    def test_auth_gates_and_get_405(self) -> None:
        with mock.patch.dict(os.environ, {"MCP_ENABLED": "false"}):
            self.assertEqual(self._rpc("ping").status_code, 404)

        with mock.patch.dict(os.environ, {"MCP_ENABLED": "true", "MCP_API_KEY": ""}):
            self.assertEqual(self._rpc("ping").status_code, 503)

        self.assertEqual(self._rpc("ping", headers={}).status_code, 401)
        self.assertEqual(self._rpc("ping", headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(
            self.client.get("/mcp", headers={"Authorization": "Bearer " + self.key}).status_code,
            405,
        )

        # Valid MCP Bearer token works even when Web password auth is enabled.
        with mock.patch("backend.app.main.auth_enabled", return_value=True):
            resp = self._rpc("ping")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["result"], {})

    def test_initialize_tools_list_and_read_only_tools(self) -> None:
        mid = self._insert_media("Actors/Alice/Photos/p1.jpg")
        with connect() as conn:
            conn.execute(
                "INSERT INTO media_tags(media_id, tag, category, confidence, source, state) VALUES (?, '标签A', 'c', 1.0, 'manual', 'confirmed')",
                (mid,),
            )

        init_resp = self._rpc("initialize")
        self.assertEqual(init_resp.status_code, 200)
        self.assertEqual(init_resp.json()["result"]["protocolVersion"], "2025-03-26")

        notif = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"Authorization": "Bearer " + self.key},
        )
        self.assertEqual(notif.status_code, 202)

        list_resp = self._rpc("tools/list")
        names = {t["name"] for t in list_resp.json()["result"]["tools"]}
        for expected in (
            "get_library_summary",
            "search_media",
            "list_tag_graph",
            "list_models",
            "start_job",
            "batch_update_tags",
            "rollback_mcp_batch",
            "merge_tags",
            "manage_saved_searches",
            "confirm_face_author",
        ):
            self.assertIn(expected, names)

        summary_data, is_err = self._call_tool("get_library_summary")
        self.assertFalse(is_err)
        self.assertIsInstance(summary_data, dict)

        search_data, is_err = self._call_tool("search_media", {"q": "p1", "semantic": False})
        self.assertFalse(is_err)
        self.assertGreaterEqual(len(search_data.get("items") or []), 1)
        self.assertNotIn("path", search_data["items"][0])

        graph_data, is_err = self._call_tool("list_tag_graph")
        self.assertFalse(is_err)
        self.assertIn("nodes", graph_data)

        models_data, is_err = self._call_tool("list_models")
        self.assertFalse(is_err)
        self.assertIn("models", models_data)

    def test_start_job_whitelist_blocks_file_moving_commands(self) -> None:
        ok_data, is_err = self._call_tool("start_job", {"command": "retag-vision-multilabel"})
        self.assertFalse(is_err)
        self.assertTrue(ok_data["ok"])
        self.assertEqual(ok_data["command"], "retag-vision-multilabel")

        ok2, is_err2 = self._call_tool("start_job", {"command": "index-semantic-all"})
        self.assertFalse(is_err2)
        self.assertTrue(ok2["ok"])

        for forbidden in ("apply", "dedupe-organized", "clean-empty-dirs", "workflow-full-library"):
            err_data, is_err = self._call_tool("start_job", {"command": forbidden})
            self.assertTrue(is_err, f"{forbidden} must be rejected by MCP")
            self.assertIn("not permitted", err_data["error"])

    def test_batch_update_tags_rollback_merge_and_saved_searches(self) -> None:
        mid = self._insert_media("Actors/Alice/Photos/p2.jpg")
        with connect() as conn:
            conn.execute(
                "INSERT INTO media_tags(media_id, tag, category, confidence, source, state) VALUES (?, '手工标签', 'custom', 1.0, 'manual', 'confirmed')",
                (mid,),
            )

        res, is_err = self._call_tool(
            "batch_update_tags",
            {
                "batch_id": "batch-test-1",
                "items": [
                    {
                        "media_id": mid,
                        "tags": ["手工标签", "白裙子", "白色连衣裙"],
                        "caption": "室内自然光拍摄的白色连衣裙穿搭",
                    }
                ],
            },
        )
        self.assertFalse(is_err)
        self.assertEqual(res["batch_id"], "batch-test-1")
        self.assertEqual(res["tags_added"], 2)
        self.assertEqual(res["captions_added"], 1)

        with connect() as conn:
            tags = {
                (str(r["tag"]), str(r["source"]))
                for r in conn.execute("SELECT tag, source FROM media_tags WHERE media_id=?", (mid,)).fetchall()
            }
            self.assertIn(("手工标签", "manual"), tags)
            self.assertIn(("白裙子", "mcp"), tags)
            self.assertIn(("白色连衣裙", "mcp"), tags)
            cap = conn.execute(
                "SELECT detail FROM media_operations WHERE media_id=? AND operation='vlm_caption'",
                (mid,),
            ).fetchone()
            self.assertIsNotNone(cap)

        merge_res, is_err = self._call_tool(
            "merge_tags",
            {"source_tags": ["白裙子"], "target_tag": "白色连衣裙"},
        )
        self.assertFalse(is_err)
        self.assertEqual(merge_res["migrated"], 1)
        self.assertTrue(self._call_tool("rollback_mcp_batch", {"batch_id": "batch-test-1"})[1])
        self.assertFalse(self._call_tool("rollback_mcp_batch", {"batch_id": merge_res["batch_id"]})[1])

        rb_res, is_err = self._call_tool("rollback_mcp_batch", {"batch_id": "batch-test-1"})
        self.assertFalse(is_err)
        self.assertEqual(rb_res["removed_tags"], 2)

        with connect() as conn:
            remaining = {
                (str(r["tag"]), str(r["source"]))
                for r in conn.execute("SELECT tag, source FROM media_tags WHERE media_id=?", (mid,)).fetchall()
            }
            self.assertEqual(remaining, {("手工标签", "manual")})

        # Saved searches CRUD
        created, is_err = self._call_tool(
            "manage_saved_searches",
            {"action": "create", "name": "高分写真", "filters": {"media_type": "photo", "resolution": "4K"}},
        )
        self.assertFalse(is_err)
        sid = created["id"]
        listed, is_err = self._call_tool("manage_saved_searches", {"action": "list"})
        self.assertFalse(is_err)
        self.assertEqual([s["id"] for s in listed["saved_searches"]], [sid])
        deleted, is_err = self._call_tool("manage_saved_searches", {"action": "delete", "search_id": sid})
        self.assertFalse(is_err)
        self.assertEqual(deleted["deleted_id"], sid)


if __name__ == "__main__":
    unittest.main()
