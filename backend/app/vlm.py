from __future__ import annotations

import base64
import http.client
import io
import ipaddress
import socket
import json
import os
import re
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .auth import env_bool
from .db import connect, get_settings, init_db
from .sources import CancelCheck, ProgressCallback, output_root
from .thumbnail_tools import thumbnail_path

_CJK_QUERY_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_QUERY_TRANSLATION_LOCK = threading.Lock()
_QUERY_TRANSLATION_CACHE: dict[tuple[str, str, str], str] = {}
_QUERY_TRANSLATION_CACHE_MAX = 256


def vlm_endpoint_configured(settings: dict | None = None) -> tuple[str, str]:
    settings = settings if settings is not None else get_settings()
    url = str(settings.get("vlm_api_url") or os.environ.get("VLM_API_URL", "")).strip()
    model = str(settings.get("vlm_model") or os.environ.get("VLM_MODEL", "")).strip() or "qwen2.5-vl"
    return url, model


def validate_vlm_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("VLM API URL is empty")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("VLM API URL must be an http(s) URL with a host")
    if parsed.query or parsed.fragment or parsed.port == 0:
        raise ValueError("VLM API URL must be a base URL without query parameters or fragments")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("VLM API URL must not embed credentials")
    if env_bool("APP_LOCAL_ONLY", False) or env_bool("ALLOW_CUSTOM_VLM_URL", False):
        return cleaned
    if parsed.scheme != "https":
        raise ValueError("External VLM endpoints require HTTPS")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "metadata.google.internal"} or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Private/local VLM URL requires APP_LOCAL_ONLY=true or ALLOW_CUSTOM_VLM_URL=true")
    try:
        addr = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return cleaned
    if not addr.is_global or addr.is_multicast:
        raise ValueError("Non-public VLM URL requires local endpoint permission")
    return cleaned


def _open_chat(request, timeout):
    # Resolve once and connect to that address. Keep the hostname for TLS and never follow redirects.
    parsed = urllib.parse.urlsplit(validate_vlm_url(request.full_url))
    tls = parsed.scheme == "https"
    port = parsed.port or (443 if tls else 80)
    addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    if not addresses:
        raise ValueError("No address for VLM endpoint")
    if not (env_bool("APP_LOCAL_ONLY", False) or env_bool("ALLOW_CUSTOM_VLM_URL", False)):
        for info in addresses:
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global or ip.is_multicast:
                raise ValueError("VLM endpoint resolved to a non-public address")
    connection = http.client.HTTPSConnection if tls else http.client.HTTPConnection
    pinned_ip = addresses[0][4][0]
    conn = connection(parsed.hostname, port, timeout=timeout)
    conn._create_connection = lambda address, *args, **kwargs: socket.create_connection((pinned_ip, port), *args, **kwargs)
    try:
        conn.request("POST", parsed.path, request.data, dict(request.header_items()))
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Unexpected VLM response status")
        body = response.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024:
            raise ValueError("Oversized VLM response")
        return io.BytesIO(body)
    except http.client.HTTPException as exc:
        raise ValueError("Invalid VLM response") from exc
    finally:
        conn.close()


def _chat_content(body):
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return ""
    return content if isinstance(content, str) else ""


def _parse_vlm_json(content: str) -> dict:
    raw = (content or "").strip()
    if not raw:
        return {"caption": "", "tags": []}
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.S)
    if fenced:
        raw = fenced.group(1)
    else:
        brace = re.search(r"\{.*\}", raw, flags=re.S)
        if brace:
            raw = brace.group(0)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"caption": "", "tags": []}
    if not isinstance(data, dict):
        return {"caption": "", "tags": []}
    caption = str(data.get("caption") or "").strip()[:300]
    tags_raw = data.get("tags") or []
    tags: list[str] = []
    if isinstance(tags_raw, list):
        for item in tags_raw:
            t = str(item or "").strip()[:24]
            if t and t not in tags:
                tags.append(t)
    return {"caption": caption, "tags": tags[:12]}


def _chat_completions_endpoint(api_url: str) -> str:
    endpoint = api_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        if endpoint.endswith("/v1"):
            endpoint += "/chat/completions"
        else:
            endpoint += "/v1/chat/completions"
    return endpoint


def translate_visual_query_with_llm(query: str, *, timeout: float = 4.0) -> str:
    """Translate any arbitrary Chinese visual query into a concise English OpenCLIP prompt."""
    cleaned = (query or "").strip()
    if not cleaned or not _CJK_QUERY_RE.search(cleaned):
        return ""
    api_url, model = vlm_endpoint_configured()
    if not api_url:
        return ""
    try:
        api_url = validate_vlm_url(api_url)
    except ValueError:
        return ""
    cache_key = (api_url, model, cleaned)
    with _QUERY_TRANSLATION_LOCK:
        if cache_key in _QUERY_TRANSLATION_CACHE:
            return _QUERY_TRANSLATION_CACHE[cache_key]
    endpoint = _chat_completions_endpoint(api_url)
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 96,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Translate the user's Chinese visual media search query into one concise English "
                    "description suitable for OpenCLIP image-text retrieval (max 40 words). "
                    "Output only the English visual description, with no quotes or explanation."
                ),
            },
            {"role": "user", "content": cleaned},
        ],
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _open_chat(request, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        content = _chat_content(body)
        translated = " ".join(str(content or "").strip().strip('"\'').splitlines()).strip()[:240]
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return ""
    if not translated:
        return ""
    with _QUERY_TRANSLATION_LOCK:
        if len(_QUERY_TRANSLATION_CACHE) >= _QUERY_TRANSLATION_CACHE_MAX:
            _QUERY_TRANSLATION_CACHE.pop(next(iter(_QUERY_TRANSLATION_CACHE)))
        _QUERY_TRANSLATION_CACHE[cache_key] = translated
    return translated


def _call_vlm(api_url: str, model: str, image_path: Path, timeout: int = 45) -> dict:
    endpoint = _chat_completions_endpoint(api_url)
    from PIL import Image, ImageOps
    with Image.open(image_path) as image:
        image.thumbnail((1024, 1024))
        frame = ImageOps.exif_transpose(image).convert("RGB")
        buffer = io.BytesIO()
        frame.save(buffer, format="JPEG", quality=88)
        image_bytes = buffer.getvalue()
    b64 = base64.b64encode(image_bytes).decode("ascii")
    mime = "image/jpeg"
    payload = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 256,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "请用开放自然的中文全面描述画面中的所有可见要素：主体人物/物体、动作姿态、服装款式与颜色材质、"
                            "鞋袜与配饰、手中或周围道具、室内外场景环境、光线氛围与拍摄角度；不要局限于固定分类。"
                            '请严格输出 JSON：{"caption":"完整自然的中文画面描述","tags":["标签1","标签2"]}（最多12个短标签）。'
                        ),
                    },
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }
        ],
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _open_chat(request, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8", errors="replace"))
    content = _chat_content(body)
    return _parse_vlm_json(str(content))


def tag_media_with_vlm(
    root: Path | None = None,
    *,
    limit: int = 20,
    progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict:
    init_db()
    root = root or output_root()
    api_url, model = vlm_endpoint_configured()
    if not api_url:
        return {"ok": False, "error": "VLM API URL is not configured", "processed": 0, "tags_added": 0}
    validate_vlm_url(api_url)
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT m.id, m.path, m.relative_path, m.media_type
            FROM media_items m
            WHERE m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
              AND NOT EXISTS (
                  SELECT 1 FROM media_tags t WHERE t.media_id=m.id AND t.source='vlm'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM media_operations o WHERE o.media_id=m.id AND o.operation='vlm_caption'
              )
            ORDER BY m.mtime DESC, m.id DESC
            """,
            (str(root),),
        ).fetchall()
    total = min(len(rows), max(1, min(200, int(limit or 20))))
    processed = tags_added = failed = 0
    if progress:
        progress("vlm-tag-sample", 0, total, model)
    for row in rows:
        if processed >= total:
            break
        if cancel_check and cancel_check():
            return {"ok": False, "cancelled": True, "processed": processed, "tags_added": tags_added, "failed": failed}
        media_id = int(row["id"])
        thumb = thumbnail_path(root, media_id)
        image_path = thumb if thumb.exists() else (Path(row["path"]) if row["media_type"] == "photo" else None)
        if image_path is None or not image_path.is_file():
            continue
        if image_path.is_symlink() or not image_path.resolve().is_relative_to(root.resolve()):
            continue
        processed += 1
        try:
            parsed = _call_vlm(api_url, model, image_path)
            if not parsed.get("caption") and not parsed.get("tags"):
                raise ValueError("No usable VLM output")
            with connect() as conn:
                for tag in parsed.get("tags") or []:
                    if conn.execute("SELECT 1 FROM media_tags WHERE media_id=? AND tag=? AND (state='rejected' OR source='manual')", (media_id,tag)).fetchone():
                        continue
                    tags_added += conn.execute(
                        """
                        INSERT OR IGNORE INTO media_tags (media_id, tag, category, confidence, source, state)
                        VALUES (?, ?, 'vlm_open', 0.72, 'vlm', 'pending')
                        """,
                        (media_id, tag),
                    ).rowcount
                if parsed.get("caption"):
                    conn.execute(
                        "INSERT INTO media_operations (media_id, operation, detail) VALUES (?, 'vlm_caption', ?)",
                        (media_id, parsed["caption"]),
                    )
                    try:
                        conn.execute(
                            "INSERT INTO search_dirty(id) VALUES (?) ON CONFLICT DO NOTHING",
                            (media_id,),
                        )
                    except sqlite3.OperationalError:
                        pass
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            failed += 1
        if progress:
            progress("vlm-tag-sample", processed, total, str(row["relative_path"] or ""))
    return {
        "ok": failed == 0 or processed > failed,
        "processed": processed,
        "tags_added": tags_added,
        "failed": failed,
        "model": model,
    }
