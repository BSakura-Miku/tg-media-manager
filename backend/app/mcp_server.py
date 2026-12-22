from __future__ import annotations

import hmac
import json
import os
from starlette.concurrency import run_in_threadpool
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from .auth import env_bool
from .catalog import media_query
from .collections_routes import api_authors, api_face_author_suggestions, safe_actor_name
from .db import LibraryBusy, connect, library_gate
from .details import tag_graph
from .mcp_batches import apply_batch, require_visible
from .diagnostics import DIAGNOSTICS_BUCKETS, diagnostics_bucket_media, media_index_diagnostics
from .jobs import create_job, request_job_cancel
from .media_stats import summary as library_summary
from .model_manager import model_catalog
from .search import semantic_media_search
from .similarity import similarity_groups
from .sources import output_root, read_csv, configured_roots
from .db import get_settings

router = APIRouter()

PROTOCOL_VERSION = "2025-03-26"

MCP_SAFE_COMMANDS = frozenset(
    {
        "index-metadata",
        "metadata-backfill",
        "hash-backfill",
        "repair-thumbnails",
        "index-similarity",
        "index-semantic",
        "index-semantic-all",
        "index-semantic-text",
        "index-semantic-vision",
        "retag-vision-multilabel",
        "diagnose-search",
        "match-face-authors",
        "index-vision",
    }
)
JOB_TOOLS = {"start_job", "cancel_job"}
WRITE_TOOLS = {"batch_update_tags", "rollback_mcp_batch", "merge_tags", "confirm_face_author"}
READ_TOOLS = {
    "get_library_summary",
    "get_diagnostics",
    "get_diagnostics_bucket",
    "list_models",
    "search_media",
    "get_media_detail",
    "list_authors",
    "list_tag_graph",
    "list_face_author_suggestions",
    "list_similarity_groups",
    "list_jobs",
    "get_job_log",
}


def _permitted(name, args):
    if name in READ_TOOLS:
        return True
    if name in JOB_TOOLS:
        return env_bool("MCP_ALLOW_JOBS", False)
    if name == "manage_saved_searches":
        return args.get("action") == "list" or env_bool("MCP_ALLOW_WRITES", False)
    return name in WRITE_TOOLS and env_bool("MCP_ALLOW_WRITES", False)


def _tools():
    result = []
    for spec in TOOLS_SCHEMA:
        if spec["name"] == "manage_saved_searches" and not env_bool("MCP_ALLOW_WRITES", False):
            import copy

            spec = copy.deepcopy(spec)
            spec["inputSchema"]["properties"]["action"]["enum"] = ["list"]
            spec["description"] = "List saved searches."
        if _permitted(spec["name"], {"action": "list"}):
            result.append(spec)
    return result


def mcp_enabled() -> bool:
    return env_bool("MCP_ENABLED", False)


def _mcp_api_key() -> str:
    return os.environ.get("MCP_API_KEY", "").strip()


def _check_mcp_auth(request: Request) -> JSONResponse | None:
    if not mcp_enabled():
        return JSONResponse({"detail": "MCP endpoint is disabled"}, status_code=404)
    expected = _mcp_api_key()
    if not expected:
        return JSONResponse({"detail": "MCP_API_KEY is not configured"}, status_code=503)
    auth_header = request.headers.get("authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        return JSONResponse({"detail": "Missing Bearer token"}, status_code=401)
    provided = auth_header[7:].strip()
    if not provided or not hmac.compare_digest(provided.encode(), expected.encode()):
        return JSONResponse({"detail": "Invalid MCP API key"}, status_code=401)
    return None


def _strip_paths(item):
    return {
        k: v
        for k, v in item.items()
        if k
        in {
            "id",
            "media_id",
            "filename",
            "media_type",
            "author",
            "width",
            "height",
            "duration",
            "size_bytes",
            "resolution",
            "tags",
            "favorite",
            "semantic_score",
            "matched_timestamp",
            "match_reasons",
            "quality",
            "face_group",
            "suggested_author",
            "score",
            "matched_faces",
            "role",
            "state",
            "category",
        }
    }


def _suggestions(limit):
    root = output_root()
    with connect() as conn:
        allowed = {
            row[0]
            for row in conn.execute(
                "SELECT relative_path FROM media_items WHERE root=? AND risk_state='normal' AND missing_since IS NULL",
                (str(root),),
            )
        }
    return [_strip_paths(r) for r in api_face_author_suggestions(limit=1000) if r.get("sample_media") in allowed][
        :limit
    ]


def _detail(mid):
    with connect() as conn:
        conn.execute("BEGIN")
        require_visible(conn, str(output_root()), mid)
        item = _strip_paths(dict(conn.execute("SELECT * FROM media_items WHERE id=?", (mid,)).fetchone()))
        item["tags"] = [
            dict(r)
            for r in conn.execute(
                "SELECT tag,category,state,source,confidence FROM media_tags WHERE media_id=? AND state!='rejected'",
                (mid,),
            )
        ]
        row = conn.execute(
            "SELECT language,substr(text,1,500) as text FROM media_transcripts WHERE media_id=?", (mid,)
        ).fetchone()
        if row:
            item["transcript"] = dict(row)
        item["operations"] = [
            dict(r)
            for r in conn.execute(
                "SELECT operation,created_at FROM media_operations WHERE media_id=? ORDER BY id DESC LIMIT 20",
                (mid,),
            )
        ]
        return item


def _json_result(data: Any) -> dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(data, ensure_ascii=False, default=str),
            }
        ],
        "isError": False,
    }


def _error_result(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": str(message)}],
        "isError": True,
    }


TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "get_library_summary",
        "description": "Get overall media library statistics (counts, storage, keywords, vision pipeline rows).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_diagnostics",
        "description": "Get media index capability coverage diagnostics (metadata, tags, thumbnails, vectors, subtitles).",
        "inputSchema": {
            "type": "object",
            "properties": {"refresh": {"type": "boolean", "default": False}},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_diagnostics_bucket",
        "description": "List media items missing a specific diagnostic capability bucket.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bucket": {"type": "string", "enum": sorted(set(DIAGNOSTICS_BUCKETS) - {"review"})},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "required": ["bucket"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_models",
        "description": "List registered local AI models, readiness status, and disk usage.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "search_media",
        "description": "Search media library metadata (pure text, no raw images returned).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "default": ""},
                "semantic": {"type": "boolean", "default": True},
                "media_type": {"type": "string", "enum": ["all", "photo", "video"], "default": "all"},
                "tag": {"type": "string", "default": ""},
                "author": {"type": "string", "default": ""},
                "face_group": {"type": "string", "default": ""},
                "favorite": {"type": "string", "enum": ["", "true", "false"], "default": ""},
                "has_subtitles": {"type": "string", "enum": ["", "true", "false"], "default": ""},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 30},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_media_detail",
        "description": "Get structured metadata, tags, operations, and transcript snippet for a single media item.",
        "inputSchema": {
            "type": "object",
            "properties": {"media_id": {"type": "integer", "minimum": 1}},
            "required": ["media_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_authors",
        "description": "List authors and their visible media/face group counts.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_tag_graph",
        "description": "Get tag nodes and co-occurrence edges for taxonomy cleanup and governance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit_nodes": {"type": "integer", "minimum": 5, "maximum": 180, "default": 80},
                "limit_edges": {"type": "integer", "minimum": 0, "maximum": 500, "default": 150},
                "min_edge": {"type": "integer", "minimum": 1, "maximum": 50, "default": 2},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_face_author_suggestions",
        "description": "List face-group to author attribution suggestions generated by local face prototypes.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_similarity_groups",
        "description": "List exact duplicate, perceptual hash, and visual near-duplicate groups.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_jobs",
        "description": "List recent background jobs and their status/progress.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_job_log",
        "description": "Fetch structured progress, counts and timestamps for a job in the current library.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "integer", "minimum": 1}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "start_job",
        "description": "Enqueue a safe non-file-moving background job (AI tagging, indexing, diagnostics).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "enum": sorted(MCP_SAFE_COMMANDS)},
                "options": {"type": "object"},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel_job",
        "description": "Request cancellation for a queued or running job.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "integer", "minimum": 1}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "batch_update_tags",
        "description": "Auditably add/update MCP-sourced tags and optional captions on media items without overwriting manual tags.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 100,
                    "items": {
                        "type": "object",
                        "properties": {
                            "media_id": {"type": "integer", "minimum": 1},
                            "tags": {"type": "array", "items": {"type": "string"}},
                            "state": {"type": "string", "enum": ["confirmed", "pending"], "default": "confirmed"},
                            "category": {"type": "string", "default": "mcp_curated"},
                            "caption": {"type": "string", "default": ""},
                        },
                        "required": ["media_id"],
                    },
                },
                "batch_id": {"type": "string"},
            },
            "required": ["items"],
            "additionalProperties": False,
        },
    },
    {
        "name": "rollback_mcp_batch",
        "description": "Rollback tags inserted by a specific MCP batch_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"batch_id": {"type": "string", "minLength": 1}},
            "required": ["batch_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "merge_tags",
        "description": "Merge synonym/fragmented non-manual tags into a canonical target tag.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_tags": {"type": "array", "minItems": 1, "maxItems": 50, "items": {"type": "string"}},
                "target_tag": {"type": "string", "minLength": 1},
            },
            "required": ["source_tags", "target_tag"],
            "additionalProperties": False,
        },
    },
    {
        "name": "manage_saved_searches",
        "description": "List, create, or delete saved searches in the web library UI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "delete"]},
                "name": {"type": "string"},
                "filters": {"type": "object"},
                "search_id": {"type": "integer", "minimum": 1},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "confirm_face_author",
        "description": "Confirm a face group's author name (same action as UI face naming).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "face_group": {"type": "string"},
                "actor_name": {"type": "string"},
            },
            "required": ["face_group", "actor_name"],
            "additionalProperties": False,
        },
    },
]


def _handle_tool_call(name, arguments):
    if not _permitted(name, arguments):
        return _error_result("Tool not permitted")
    try:
        return _execute(name, arguments)
    except (ValueError, LibraryBusy) as exc:
        return _error_result(str(exc))


def _execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "get_library_summary":
        return _json_result(
            {
                k: v
                for k, v in library_summary().items()
                if k in {"media_types", "media_storage", "vision", "analysis"}
            }
        )

    if name == "get_diagnostics":
        refresh = bool(arguments.get("refresh", False))
        data = media_index_diagnostics(output_root(), bypass_cache=refresh)
        return _json_result({k: data[k] for k in ("media", "coverage", "embeddings", "generated_at")})

    if name == "get_diagnostics_bucket":
        bucket = str(arguments.get("bucket") or "")
        if bucket == "review" or bucket not in DIAGNOSTICS_BUCKETS:
            return _error_result(f"Unknown diagnostics bucket: {bucket}")
        limit = max(1, min(200, int(arguments.get("limit") or 50)))
        offset = max(0, int(arguments.get("offset") or 0))
        data = diagnostics_bucket_media(bucket, output_root(), limit=limit, offset=offset)
        if isinstance(data.get("items"), list):
            data["items"] = [_strip_paths(item) for item in data["items"] if isinstance(item, dict)]
        return _json_result(data)

    if name == "list_models":
        return _json_result(
            {
                "models": [
                    {k: m[k] for k in ("id", "name", "status", "bytes", "recommended")}
                    for m in model_catalog()["models"]
                ]
            }
        )

    if name == "search_media":
        q = str(arguments.get("q") or "").strip()
        semantic = bool(arguments.get("semantic", True))
        media_type = str(arguments.get("media_type") or "all")
        tag = str(arguments.get("tag") or "")
        author = str(arguments.get("author") or "")
        face_group = str(arguments.get("face_group") or "")
        favorite = str(arguments.get("favorite") or "")
        has_subtitles = str(arguments.get("has_subtitles") or "")
        limit = max(1, min(100, int(arguments.get("limit") or 30)))
        offset = max(0, int(arguments.get("offset") or 0))
        if semantic and q:
            data = semantic_media_search(
                q=q,
                allow_external_translation=False,
                media_type=media_type,
                tag=tag,
                author=author,
                face_group=face_group,
                favorite=favorite,
                has_subtitles=has_subtitles,
                limit=limit,
                offset=offset,
            )
        else:
            data = media_query(
                q=q,
                media_type=media_type,
                tag=tag,
                author=author,
                face_group=face_group,
                favorite=favorite,
                has_subtitles=has_subtitles,
                limit=limit,
                offset=offset,
            )
        if isinstance(data.get("items"), list):
            data["items"] = [_strip_paths(item) for item in data["items"] if isinstance(item, dict)]
        return _json_result(data)

    if name == "get_media_detail":
        return _json_result(_detail(arguments["media_id"]))

    if name == "list_authors":
        limit = max(1, min(500, int(arguments.get("limit") or 100)))
        return _json_result({"authors": api_authors()[:limit]})

    if name == "list_tag_graph":
        limit_nodes = max(5, min(180, int(arguments.get("limit_nodes") or 80)))
        limit_edges = max(0, min(500, int(arguments.get("limit_edges") or 150)))
        min_edge = max(1, min(50, int(arguments.get("min_edge") or 2)))
        return _json_result(tag_graph(limit_nodes=limit_nodes, limit_edges=limit_edges, min_edge=min_edge))

    if name == "list_face_author_suggestions":
        limit = max(1, min(500, int(arguments.get("limit") or 100)))
        return _json_result({"suggestions": _suggestions(limit)})

    if name == "list_similarity_groups":
        limit = max(1, min(200, int(arguments.get("limit") or 50)))
        data = similarity_groups(limit=limit)
        for group in data["groups"]:
            group["items"] = [_strip_paths(r) for r in group["items"]]
            group.pop("signature", None)
        return _json_result(data)

    if name in {"list_jobs", "get_job_log", "cancel_job"}:
        roots = json.dumps(configured_roots(get_settings()))
        with connect() as conn:
            sql = """SELECT id,command,status,stage,progress,processed,total,success_count,failed_count,
                            skipped_count,created_at,started_at,finished_at FROM jobs WHERE roots_json=?"""
            if name == "list_jobs":
                limit = max(1, min(100, int(arguments.get("limit") or 20)))
                return _json_result(
                    {"jobs": [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", (roots, limit))]}
                )
            row = conn.execute(sql + " AND id=?", (roots, arguments["job_id"])).fetchone()
            if row is None:
                raise ValueError("Job unavailable")
            if name == "get_job_log":
                return _json_result(dict(row))
            if row["command"] not in MCP_SAFE_COMMANDS:
                raise ValueError("Job cancellation not permitted")
        request_job_cancel(row["id"])
        return _json_result({"ok": True, "job_id": row["id"]})

    if name == "start_job":
        command = str(arguments.get("command") or "").strip()
        if command not in MCP_SAFE_COMMANDS:
            return _error_result(
                f"Command '{command}' is not permitted via MCP. Only non-file-moving commands are allowed."
            )
        options = arguments.get("options", {})
        if not isinstance(options, dict) or set(options) - (
            {"limit"} if command == "metadata-backfill" else set()
        ):
            return _error_result("Job options not permitted")
        try:
            job_id = create_job(command, options)
        except (ValueError, RuntimeError) as exc:
            return _error_result(str(exc))
        return _json_result({"ok": True, "job_id": job_id, "command": command})

    if name in {"batch_update_tags", "rollback_mcp_batch", "merge_tags"}:
        with library_gate():
            return _json_result(apply_batch(name, arguments))

    if name == "manage_saved_searches":
        action = str(arguments.get("action") or "")
        allowed_filters = {
            "q",
            "media_type",
            "tag",
            "author",
            "face_group",
            "favorite",
            "has_subtitles",
            "min_duration",
            "max_duration",
            "resolution",
            "semantic",
        }
        if action == "list":
            with connect() as conn:
                rows = conn.execute(
                    "SELECT id, name, filters_json, created_at, updated_at FROM saved_searches ORDER BY updated_at DESC, id DESC LIMIT 100"
                ).fetchall()
            out = []
            for row in rows:
                item = dict(row)
                try:
                    item["filters"] = json.loads(item.pop("filters_json") or "{}")
                except json.JSONDecodeError:
                    item["filters"] = {}
                out.append(item)
            return _json_result({"saved_searches": out})
        if action == "create":
            sname = str(arguments.get("name") or "").strip()[:80]
            if not sname:
                return _error_result("name is required to create a saved search")
            raw_filters = arguments.get("filters") if isinstance(arguments.get("filters"), dict) else {}
            filters = {k: v for k, v in raw_filters.items() if k in allowed_filters and v not in (None, "")}
            with connect() as conn:
                cur = conn.execute(
                    "INSERT INTO saved_searches (name, filters_json, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
                    (sname, json.dumps(filters, ensure_ascii=False, sort_keys=True)),
                )
                saved_id = int(cur.lastrowid)
                conn.execute(
                    "INSERT INTO media_operations(operation,detail) VALUES ('mcp_save_search',?)", (str(saved_id),)
                )
            return _json_result({"ok": True, "id": saved_id, "name": sname, "filters": filters})
        if action == "delete":
            sid = arguments.get("search_id")
            if not sid:
                return _error_result("search_id is required to delete a saved search")
            with connect() as conn:
                if not conn.execute("DELETE FROM saved_searches WHERE id=?", (int(sid),)).rowcount:
                    raise ValueError("Saved search unavailable")
                conn.execute(
                    "INSERT INTO media_operations(operation,detail) VALUES ('mcp_delete_search',?)", (str(sid),)
                )
            return _json_result({"ok": True, "deleted_id": int(sid)})
        return _error_result(f"Unsupported action: {action}")

    if name == "confirm_face_author":
        face_group = str(arguments.get("face_group") or "").strip()
        actor_name = str(arguments.get("actor_name") or "").strip()
        if not face_group.startswith("FaceGroup_"):
            return _error_result("face_group must start with 'FaceGroup_'")
        try:
            cleaned_actor = safe_actor_name(actor_name)
        except Exception:
            return _error_result("Invalid or unavailable face group")
        from . import main as main_module

        req = main_module.FaceNameRequest(face_group=face_group, actor_name=cleaned_actor)
        try:
            with library_gate():
                if not any(
                    r.get("face_group") == face_group and r.get("suggested_author") == cleaned_actor
                    for r in _suggestions(1000)
                ):
                    return _error_result("No current suggestion for this group and author")
                root = output_root()
                members = {
                    r.get("media_path")
                    for r in read_csv(root / "_MANIFESTS" / "face_groups.csv")
                    if r.get("face_group") == face_group
                }
                with connect() as conn:
                    visible = {
                        r[0]
                        for r in conn.execute(
                            "SELECT relative_path FROM media_items WHERE root=? AND risk_state='normal' AND missing_since IS NULL",
                            (str(root),),
                        )
                    }
                if not members or not members <= visible:
                    return _error_result("Face group unavailable")
                result = main_module.api_name_face_group(req)
                result = {"ok": True, "job_id": result["job_id"]}
                with connect() as conn:
                    conn.execute(
                        "INSERT INTO media_operations(operation,detail) VALUES ('mcp_face_confirm',?)",
                        (str(result["job_id"]),),
                    )
        except LibraryBusy as exc:
            return _error_result(str(exc))
        except Exception:
            return _error_result("Invalid or unavailable face group")
        return _json_result(result)

    return _error_result(f"Unknown tool: {name}")


def _dispatch_rpc(msg: Any) -> dict[str, Any] | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if msg_id is None or method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "tg-media-manager-mcp", "version": os.environ.get("APP_SEMVER", "2.2.1")},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _tools()}}
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not tool_name:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "Missing tool name"}}
        try:
            result = _handle_tool_call(tool_name, arguments)
        except Exception:
            result = _error_result("Tool failed or arguments invalid")
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


@router.get("/mcp")
def mcp_get(request: Request) -> Response:
    auth_error = _check_mcp_auth(request)
    if auth_error is not None:
        return auth_error
    return JSONResponse({"detail": "Streamable HTTP MCP expects POST requests"}, status_code=405)


@router.post("/mcp")
async def mcp_post(request: Request) -> Response:
    auth_error = _check_mcp_auth(request)
    if auth_error is not None:
        return auth_error
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
        )
    if isinstance(payload, list) and len(payload) > 32:
        return JSONResponse({"detail": "Batch too large"}, status_code=413)
    return await run_in_threadpool(_respond, payload)


def _respond(payload):
    if isinstance(payload, list):
        responses = [resp for item in payload if (resp := _dispatch_rpc(item)) is not None]
        if not responses:
            return Response(status_code=202)
        return JSONResponse(responses)
    response = _dispatch_rpc(payload)
    if response is None:
        return Response(status_code=202)
    return JSONResponse(response)
