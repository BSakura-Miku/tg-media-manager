from __future__ import annotations

import os
import base64
import hashlib
import hmac
import json
import math
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi import Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .sources import output_root
from .db import LibraryBusy, library_gate, connect, get_settings, init_db, save_settings
from .auth import (
    AuthRequest,
    PasswordChangeRequest,
    _login_client_key,
    _login_rate_limit,
    _password_hash,
    _password_hash_valid,
    _set_auth_cookie,
    auth_credential,
    auth_enabled,
    auth_security_status,
    auth_session_ttl,
    auth_session_valid,
    auth_signing_key,
    env_bool,
    issue_auth_token,
    perform_change_password,
    perform_login,
    perform_logout,
    verify_auth_password,
)
from .settings_store import (
    SettingsRequest,
    clean_path_value,
    default_settings,
    path_in_allowed_roots,
    persist_settings,
)
from .jobs import ALLOWED_COMMANDS, create_job
from .job_routes import api_jobs as api_jobs, router as job_routes
from .library_routes import router as library_routes
from .model_routes import (
    ModelManifestRequest,
    ModelSourceRequest,
    api_delete_model,
    api_models,
    api_save_model_manifest_source,
    api_save_model_source,
    router as model_routes,
)
from .collections_routes import (
    SavedSearchRequest,
    actor_counts,
    actor_has_thumbnail,
    api_authors,
    api_delete_saved_search,
    api_diagnostics,
    api_diagnostics_bucket,
    api_save_search,
    api_saved_searches,
    api_tag_graph,
    router as collections_routes,
    safe_actor_name,
)
from .mcp_server import router as mcp_router
from .thumbnail_tools import (
    MEDIA_THUMB_CACHE,
    THUMB_HEALTH_VERSION,
    THUMB_SIZE,
    cached_thumbnail_is_healthy,
    mark_thumbnail_healthy,
    remove_thumbnail_health_marker,
    thumbnail_health_marker,
    thumbnail_signature,
)
from .media_stats import summary
from .diagnostics import media_index_diagnostics
from .vision import vision_calibrator_status
from .catalog import add_manual_media_tag, media_query, set_tag_feedback, set_manual_author, set_media_favorite
from .search import parse_natural_search, semantic_media_search, understand_search_query
from .details import media_by_relative_paths, media_detail, media_for_author, risk_queue, similar_media, tag_graph
from .speech import subtitle_for_media
from .similarity import mime_for, similarity_groups
from .model_manager import (
    MODEL_REGISTRY,
    delete_model,
    model_catalog,
    sha256_setting_key,
    source_setting_key,
    validate_download_url,
)

try:
    from PIL import Image, ImageChops, ImageOps
except Exception:
    Image = None
    ImageChops = None
    ImageOps = None


@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    os.environ.setdefault("APP_DB", "/data/tg_media_manager.sqlite3")
    init_db()
    for warning in auth_security_status()["security_warnings"]:
        print(f"TGMM_SECURITY_WARNING {warning}", flush=True)
    worker = None
    if os.getenv("TGMM_WORKER_MODE", "embedded") == "embedded":
        import sys
        worker = subprocess.Popen([sys.executable, "-m", "backend.app.worker"])
    try:
        yield
    finally:
        if worker is not None:
            worker.terminate()
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()


app = FastAPI(title="TG Media Manager", lifespan=app_lifespan)
app.include_router(job_routes)
app.include_router(library_routes)
app.include_router(model_routes)
app.include_router(collections_routes)
app.include_router(mcp_router)


def configured_cors_origins() -> list[str]:
    return [origin.strip() for origin in os.environ.get("APP_CORS_ORIGINS", "").split(",") if origin.strip()]


_cors_origins = configured_cors_origins()
if _cors_origins:
    allow_any_origin = "*" in _cors_origins and env_bool("APP_CORS_ALLOW_ANY", False)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if allow_any_origin else [origin for origin in _cors_origins if origin != "*"],
        allow_credentials=not allow_any_origin,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Accept", "Authorization", "Content-Type"],
    )


def parse_optional_float(value: str | float | int | None, minimum: float = 0) -> float | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"Invalid number: {value}")
    if parsed < minimum:
        raise HTTPException(status_code=422, detail=f"Number must be >= {minimum}")
    return parsed


class JobRequest(BaseModel):
    command: str


class FaceNameRequest(BaseModel):
    face_group: str
    actor_name: str


class FaceMergeRequest(BaseModel):
    source_group: str
    target_group: str


class FaceMergeNamedRequest(BaseModel):
    actor_name: str = ""


class ActorRenameRequest(BaseModel):
    old_name: str
    new_name: str


class ActorExcludeRequest(BaseModel):
    actor_name: str


class TagFeedbackRequest(BaseModel):
    tag: str
    category: str = ""
    verdict: str
    note: str = ""


class FavoriteRequest(BaseModel):
    favorite: bool = True


class ManualTagRequest(BaseModel):
    tag: str
    category: str = ""


class ManualAuthorRequest(BaseModel):
    author: str = ""


@app.middleware("http")
async def serialize_library_changes(request: Request, call_next):
    path = request.url.path
    manual = path.startswith(("/api/authors/", "/api/face-groups/", "/api/models/")) or (
        path.startswith("/api/media/") and (request.method == "DELETE" or path.endswith(("/restore", "/rebuild"))))
    if manual and request.method in ("POST","DELETE"):
        try:
            with library_gate():
                return await call_next(request)
        except LibraryBusy as exc:
            return JSONResponse({"detail":str(exc)},status_code=409)
    return await call_next(request)


@app.middleware("http")
async def optional_password_gate(request: Request, call_next):
    if not auth_enabled():
        return await call_next(request)
    path = request.url.path
    if path.startswith("/assets") or path in {"/api/auth/login", "/api/auth/status", "/api/health", "/api/version", "/mcp"}:
        return await call_next(request)
    cookie = request.cookies.get("tgmm_auth", "")
    if auth_session_valid(cookie):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Authentication required"}, status_code=401)
    return await call_next(request)


@app.get("/api/auth/status")
def api_auth_status(request: Request) -> dict:
    status = auth_security_status()
    status["authenticated"] = not status["enabled"] or auth_session_valid(request.cookies.get("tgmm_auth", ""))
    status["request_is_local"] = bool(request.client and request.client.host in {"127.0.0.1", "::1", "localhost"})
    return status


@app.post("/api/auth/login")
def api_auth_login(req: AuthRequest, request: Request, response: Response) -> dict:
    return perform_login(req, request, response)


@app.post("/api/auth/change-password")
def api_auth_change_password(
    req: PasswordChangeRequest,
    response: Response,
    request: Request = None,  # type: ignore[assignment]
) -> dict:
    return perform_change_password(req, response, request)


@app.post("/api/auth/logout")
def api_auth_logout(response: Response) -> dict:
    return perform_logout(response)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/version")
def api_version() -> dict:
    app_version = os.environ.get("APP_SEMVER", "2.2.0").lstrip("v") or "2.2.0"
    build_commit = os.environ.get("APP_VERSION", "dev")
    build_time = os.environ.get("APP_BUILT_AT", "")
    return {
        "version": f"v{app_version}",
        "app_version": app_version,
        "build_commit": build_commit,
        "build_time": build_time,
        "image": os.environ.get("APP_IMAGE", ""),
        "built_at": build_time,
    }


@app.get("/api/system/hardware")
def api_system_hardware() -> dict:
    def run(args: list[str]) -> str:
        try:
            return subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=8).stdout[-4000:]
        except Exception as exc:
            return repr(exc)

    settings = default_settings()
    return {
        "compute_device": settings.get("compute_device", "auto"),
        "ffmpeg_hwaccel": settings.get("ffmpeg_hwaccel") or os.environ.get("FFMPEG_HWACCEL", ""),
        "ffmpeg_hw_device": os.environ.get("FFMPEG_HW_DEVICE", ""),
        "face_providers": settings.get("face_providers") or os.environ.get("FACE_PROVIDERS", ""),
        "openvino_device": settings.get("openvino_device") or os.environ.get("OPENVINO_DEVICE", ""),
        "whisper_device": settings.get("whisper_device") or os.environ.get("WHISPER_DEVICE", ""),
        "dri_exists": Path("/dev/dri").exists(),
        "dri": run(["sh", "-lc", "ls -la /dev/dri 2>/dev/null || true"]),
        "ffmpeg_hwaccels": run(["ffmpeg", "-hide_banner", "-hwaccels"]),
        "vainfo": run(["sh", "-lc", "vainfo --display drm --device ${FFMPEG_HW_DEVICE:-/dev/dri/renderD128} 2>&1 | head -80 || true"]),
        "clinfo": run(["sh", "-lc", "clinfo 2>&1 | head -120 || true"]),
        "onnxruntime": run([sys.executable, "-c", "import onnxruntime as ort; print('\\n'.join(ort.get_available_providers()))"]),
    }


@app.get("/api/summary")
def api_summary() -> dict:
    return summary()


def enqueue_job(command: str, options: dict | None = None) -> dict:
    try:
        job_id = create_job(command, options=options) if options is not None else create_job(command)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "queued": True, "id": job_id, "command": command}


@app.post("/api/media/metadata-backfill", status_code=202)
def api_metadata_backfill(limit: int = Query(200, ge=1, le=5000)) -> dict:
    return enqueue_job("metadata-backfill", {"limit": limit})


@app.post("/api/jobs")
def api_create_job(req: JobRequest) -> dict:
    if req.command not in ALLOWED_COMMANDS:
        raise HTTPException(status_code=400, detail="Unsupported command")
    try:
        job_id = create_job(req.command)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"id": job_id}


@app.get("/api/commands")
def api_commands() -> dict:
    return {"commands": sorted(ALLOWED_COMMANDS)}


def read_csv(path: Path) -> list[dict]:
    import csv
    from io import StringIO
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\x00", "")
    return list(csv.DictReader(StringIO(text)))


def parse_face_area(value) -> float:
    try:
        parsed = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return parsed if math.isfinite(parsed) and parsed > 0 else 0.0


def parse_face_bbox(value) -> tuple[float, float, float, float] | None:
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        coords = [float(item) for item in parsed]
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if len(coords) != 4 or any(not math.isfinite(coord) for coord in coords):
        return None
    left, top, right, bottom = coords
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def render_face_thumbnail(image_path: Path, bbox_value) -> bytes | None:
    if Image is None or ImageOps is None:
        return None
    bbox = parse_face_bbox(bbox_value)
    if bbox is None:
        return None
    try:
        with Image.open(image_path) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            width, height = image.size
            left, top, right, bottom = bbox
            if right <= 0 or bottom <= 0 or left >= width or top >= height:
                return None
            face_width = right - left
            face_height = bottom - top
            side = max(face_width, face_height) * 1.55
            side_pixels = max(1, int(math.ceil(side)))
            center_x = (left + right) / 2
            center_y = (top + bottom) / 2 - face_height * 0.05
            crop_left = int(math.floor(center_x - side_pixels / 2))
            crop_top = int(math.floor(center_y - side_pixels / 2))
            crop_right = crop_left + side_pixels
            crop_bottom = crop_top + side_pixels
            if crop_right <= crop_left or crop_bottom <= crop_top:
                return None
            image = image.crop((crop_left, crop_top, crop_right, crop_bottom))
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            image.thumbnail((512, 512), resampling)
            output = BytesIO()
            image.save(output, "JPEG", quality=88, optimize=True)
            return output.getvalue()
    except Exception:
        return None


def core_script_path() -> str:
    script = os.environ.get("CORE_SCRIPT", "/app/backend/core/tg_media_library.py")
    local_script = Path(__file__).resolve().parents[1] / "core" / "tg_media_library.py"
    if not Path(script).exists() and local_script.exists():
        script = str(local_script)
    return script


def run_core_command(command: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    settings = default_settings()
    import sys
    args = [sys.executable, core_script_path(), "--root", settings["media_root"], "--output-root", settings["output_root"], *command]
    env = {k:v for k,v in os.environ.items() if k not in {"APP_SECRET","APP_PASSWORD","MCP_API_KEY"}}
    return subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,env=env)


def ffmpeg_hw_prefix() -> list[str]:
    settings = get_settings()
    mode = (settings.get("ffmpeg_hwaccel") or os.environ.get("FFMPEG_HWACCEL", "")).strip().lower()
    if mode in {"", "none", "false", "0", "off"}:
        return []
    device = settings.get("ffmpeg_hw_device") or os.environ.get("FFMPEG_HW_DEVICE", "/dev/dri/renderD128")
    if mode in {"vaapi", "auto"} and Path(device).exists():
        return ["-hwaccel", "vaapi", "-hwaccel_device", device]
    if mode == "qsv":
        return ["-hwaccel", "qsv"]
    return []


THUMB_CACHE_HEADERS = {"Cache-Control": "private, max-age=86400"}
_FRAME_INDEX_CACHE: dict[str, object] = {"mtime": -1.0, "rows": {}}
_FRAME_INDEX_LOCK = threading.Lock()


def frame_index_rows(root: Path) -> dict[str, dict]:
    path = root / "_MANIFESTS" / "frame_index.csv"
    try:
        stat = path.stat()
        key = (str(root), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {}
    with _FRAME_INDEX_LOCK:
        if _FRAME_INDEX_CACHE.get("key") == key:
            return dict(_FRAME_INDEX_CACHE.get("rows") or {})
        rows = {row.get("media_path", ""): row for row in read_csv(path) if row.get("media_path")}
        _FRAME_INDEX_CACHE["key"] = key
        _FRAME_INDEX_CACHE["rows"] = rows
        return dict(rows)


def cached_media_record(media_id: int) -> dict:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT id, path, root, relative_path, filename, media_type, resolution, quality
            FROM media_items
            WHERE id=? AND root=? AND risk_state='normal' AND missing_since IS NULL
            """,
            (media_id,str(output_root())),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Media not found")
    data = dict(row)
    root = Path(data.get("root") or output_root()).resolve()
    path = Path(data["path"]).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Media path is outside library root") from exc
    if not path.exists():
        raise HTTPException(status_code=404, detail="Media file missing")
    data["path"] = str(path)
    data["root"] = str(root)
    return data


def frame_preview_paths(root: Path, relative_path: str) -> tuple[list[Path], Path | None]:
    row = frame_index_rows(root).get(relative_path, {})
    frames = []
    for item in (row.get("frames") or "").split("|"):
        if not item:
            continue
        frame = (root / item).resolve()
        try:
            frame.relative_to(root)
        except ValueError:
            continue
        if frame.exists():
            frames.append(frame)
    sheet = None
    sheet_rel = row.get("contact_sheet") or ""
    if sheet_rel:
        candidate = (root / sheet_rel).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            candidate = None
        if candidate and candidate.exists():
            sheet = candidate
    return frames, sheet


def trim_near_black_border(image):
    try:
        gray = ImageOps.grayscale(image)
        width, height = gray.size
        pixels = gray.load()

        def row_has_content(y: int) -> bool:
            values = [pixels[x, y] for x in range(width)]
            return max(values) > 34 or (sum(values) / max(1, width)) > 14

        def col_has_content(x: int) -> bool:
            values = [pixels[x, y] for y in range(height)]
            return max(values) > 34 or (sum(values) / max(1, height)) > 14

        top = next((y for y in range(height) if row_has_content(y)), 0)
        bottom = next((y for y in range(height - 1, -1, -1) if row_has_content(y)), height - 1) + 1
        left = next((x for x in range(width) if col_has_content(x)), 0)
        right = next((x for x in range(width - 1, -1, -1) if col_has_content(x)), width - 1) + 1
    except Exception:
        return image
    crop_width = max(1, right - left)
    crop_height = max(1, bottom - top)
    if crop_width < width * 0.12 or crop_height < height * 0.04:
        return image
    if crop_width * crop_height < width * height * 0.02:
        return image
    if (left, top, right, bottom) == (0, 0, width, height):
        return image
    return image.crop((left, top, right, bottom))


def trim_uniform_border(image):
    if ImageChops is None:
        return trim_near_black_border(image)
    try:
        bg = Image.new(image.mode, image.size, image.getpixel((0, 0)))
        diff = ImageChops.difference(image, bg)
        bbox = diff.getbbox()
    except Exception:
        return trim_near_black_border(image)
    if not bbox:
        return image
    left, top, right, bottom = bbox
    original_area = image.size[0] * image.size[1]
    cropped_area = max(1, right - left) * max(1, bottom - top)
    if (left, top, right, bottom) == (0, 0, image.size[0], image.size[1]):
        return trim_near_black_border(image)
    if cropped_area < original_area * 0.04:
        return trim_near_black_border(image)
    return trim_near_black_border(image.crop(bbox))


def thumbnail_content_score(src: Path) -> float:
    if Image is None or ImageOps is None:
        return 0.0
    try:
        with Image.open(src) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            gray = ImageOps.grayscale(image)
            width, height = gray.size
            pixels = gray.load()
            rows = []
            cols = []
            for y in range(height):
                values = [pixels[x, y] for x in range(width)]
                if max(values) > 44 or (sum(values) / max(1, width)) > 18:
                    rows.append(y)
            for x in range(width):
                values = [pixels[x, y] for y in range(height)]
                if max(values) > 44 or (sum(values) / max(1, height)) > 18:
                    cols.append(x)
            if not rows or not cols:
                return 0.0
            crop_width = max(cols) - min(cols) + 1
            crop_height = max(rows) - min(rows) + 1
            area_ratio = (crop_width * crop_height) / max(1, width * height)
            height_ratio = crop_height / max(1, height)
            width_ratio = crop_width / max(1, width)
            aspect_penalty = 1.0
            aspect = crop_width / max(1, crop_height)
            if aspect > 5.5 or aspect < 0.18:
                aspect_penalty = 0.18
            if height_ratio < 0.22 or width_ratio < 0.22:
                aspect_penalty *= 0.22
            center_y = (min(rows) + max(rows)) / 2
            center_penalty = 1.0 - min(0.55, abs(center_y - height / 2) / max(1, height))
            return area_ratio * height_ratio * width_ratio * aspect_penalty * center_penalty
    except Exception:
        return 0.0


def thumbnail_is_healthy(src: Path) -> bool:
    if Image is None or ImageOps is None or not src.exists():
        return False
    try:
        if src.stat().st_size < 900:
            return False
        with Image.open(src) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            width, height = image.size
            if width < 40 or height < 40:
                return False
            sample = image.resize((min(width, 96), min(height, 96)))
            pixels = list(sample.getdata())
            total = max(1, len(pixels))
            green_dominant = sum(1 for r, g, b in pixels if g > 145 and g > r * 1.45 and g > b * 1.45) / total
            magenta_dominant = sum(1 for r, g, b in pixels if r > 145 and b > 145 and g < min(r, b) * 0.65) / total
            if green_dominant > 0.54 or magenta_dominant > 0.42:
                return False
            gray = ImageOps.grayscale(sample)
            extrema = gray.getextrema()
            if extrema[1] - extrema[0] < 8:
                return False
            rows = []
            pix = gray.load()
            sw, sh = gray.size
            for y in range(sh):
                values = [pix[x, y] for x in range(sw)]
                rows.append(sum(values) / max(1, sw))
            if len(rows) > 8:
                jumps = sum(1 for a, b in zip(rows, rows[1:]) if abs(a - b) > 48)
                if jumps / max(1, len(rows) - 1) > 0.28:
                    return False
            return True
    except Exception:
        return False


def write_smart_thumbnail(src: Path, dest: Path, trim_borders: bool = False) -> bool:
    if Image is None or ImageOps is None:
        return False
    try:
        with Image.open(src) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            if trim_borders:
                image = trim_uniform_border(image)
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            image.thumbnail(THUMB_SIZE, resampling)
            dest.parent.mkdir(parents=True, exist_ok=True)
            image.save(dest, "JPEG", quality=86, optimize=True)
        return thumbnail_is_healthy(dest)
    except Exception:
        return False


def ffprobe_duration(src: Path, timeout: int = 10) -> float:
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(src),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
        return max(0.0, float(proc.stdout.strip() or "0"))
    except (ValueError, subprocess.SubprocessError, OSError):
        return 0.0


def thumbnail_seek_points(src: Path) -> list[float]:
    duration = ffprobe_duration(src)
    if duration >= 12:
        return sorted({2.0, min(duration - 1.0, duration * 0.18), min(duration - 1.0, duration * 0.38), min(duration - 1.0, duration * 0.62)})
    if duration >= 4:
        return [1.0, max(1.0, duration * 0.45), max(1.0, duration * 0.72)]
    return [0.2]


def run_ffmpeg_thumbnail(src: Path, dest: Path, width: int = 800, timeout: int = 30) -> bool:
    prefixes = []
    hw = ffmpeg_hw_prefix()
    if hw:
        prefixes.append(hw)
    prefixes.append([])
    seek_points = thumbnail_seek_points(src)
    candidates: list[tuple[float, Path]] = []
    for prefix in prefixes:
        for index, seek in enumerate(seek_points):
            tmp = dest.with_name(f".{dest.stem}.{index}.raw.jpg")
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
            cmd = [
                "ffmpeg",
                "-y",
                *prefix,
                "-ss",
                str(max(0.0, seek)),
                "-i",
                str(src),
                "-frames:v",
                "1",
                "-vf",
                f"scale='min({width},iw)':-2",
                "-q:v",
                "4",
                str(tmp),
            ]
            try:
                proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
            except (subprocess.SubprocessError, OSError):
                continue
            if proc.returncode == 0 and thumbnail_is_healthy(tmp):
                candidates.append((thumbnail_content_score(tmp), tmp))
        if candidates:
            break
    candidates.sort(key=lambda item: item[0], reverse=True)
    for _, tmp in candidates:
        if write_smart_thumbnail(tmp, dest, trim_borders=False):
            for _, cleanup in candidates:
                try:
                    cleanup.unlink()
                except OSError:
                    pass
            return True
    for _, cleanup in candidates:
        try:
            cleanup.unlink()
        except OSError:
            pass
    try:
        dest.unlink()
    except OSError:
        pass
    return False


@app.get("/api/settings")
def api_get_settings() -> dict:
    return default_settings()


@app.post("/api/settings")
def api_save_settings(req: SettingsRequest) -> dict:
    return persist_settings(req)


def monitor_target_dirs(settings: dict) -> list[Path]:
    media = Path(settings["media_root"])
    raw_dirs = settings.get("monitor_dirs") or settings.get("source_dirs") or ""
    parts = [part.strip() for part in raw_dirs.split(",") if part.strip()]
    if not parts:
        return []
    targets = []
    for part in parts:
        path = Path(part) if part.startswith("/") else media / part.strip("/")
        if path_in_allowed_roots(path):
            targets.append(path)
    return targets


def monitor_signature(settings: dict) -> str:
    import hashlib

    media_exts = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif"}
    digest = hashlib.sha256()
    count = 0
    total_size = 0
    latest_mtime = 0
    for target in monitor_target_dirs(settings):
        if not target.exists():
            continue
        for path in sorted(target.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in media_exts:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            count += 1
            total_size += stat.st_size
            latest_mtime = max(latest_mtime, int(stat.st_mtime))
            digest.update(str(path.relative_to(target)).encode("utf-8", "ignore"))
            digest.update(str(stat.st_size).encode())
            digest.update(str(int(stat.st_mtime)).encode())
    return f"{count}:{total_size}:{latest_mtime}:{digest.hexdigest()[:24]}"


def monitor_once() -> dict:
    settings = default_settings()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    if not settings.get("monitor_enabled"):
        save_settings({"monitor_last_checked_at": now})
        return {"enabled": False, "message": "disabled"}
    if not monitor_target_dirs(settings):
        save_settings({"monitor_last_checked_at": now})
        return {"enabled": True, "message": "no monitor dirs"}
    signature = monitor_signature(settings)
    previous = settings.get("monitor_last_signature", "")
    updates = {"monitor_last_checked_at": now}
    if not previous:
        updates["monitor_last_signature"] = signature
        save_settings(updates)
        return {"enabled": True, "changed": False, "message": "baseline saved", "signature": signature}
    if signature == previous:
        save_settings(updates)
        return {"enabled": True, "changed": False, "message": "no changes", "signature": signature}
    workflow = settings.get("monitor_workflow")
    if workflow not in {"workflow-new-downloads", "workflow-ingest-ai"}:
        workflow = "workflow-new-downloads"
    try:
        job_id = create_job(workflow)
    except RuntimeError as exc:
        save_settings(updates)
        return {"enabled": True, "changed": True, "queued": False, "message": str(exc), "signature": signature}
    updates["monitor_last_signature"] = signature
    updates["monitor_last_job_id"] = str(job_id)
    save_settings(updates)
    return {"enabled": True, "changed": True, "queued": True, "job_id": job_id, "signature": signature}


def monitor_loop() -> None:
    while True:
        settings = default_settings()
        interval = int(settings.get("monitor_interval_minutes") or 10)
        try:
            monitor_once()
        except Exception:
            pass
        time.sleep(max(60, interval * 60))


def start_monitor_thread() -> None:
    thread = threading.Thread(target=monitor_loop, daemon=True)
    thread.start()


@app.get("/api/monitor")
def api_monitor() -> dict:
    settings = default_settings()
    return {
        "enabled": settings.get("monitor_enabled"),
        "dirs": [str(path) for path in monitor_target_dirs(settings)],
        "interval_minutes": settings.get("monitor_interval_minutes"),
        "last_signature": settings.get("monitor_last_signature"),
        "last_job_id": settings.get("monitor_last_job_id"),
        "last_checked_at": settings.get("monitor_last_checked_at"),
    }


@app.post("/api/monitor/check")
def api_monitor_check(background_tasks: BackgroundTasks) -> dict:
    background_tasks.add_task(monitor_once)
    return {"queued": True}


@app.get("/api/directories")
def api_directories(path: str = Query("/media", max_length=500)) -> dict:
    target = Path(clean_path_value(path))
    if not path_in_allowed_roots(target):
        raise HTTPException(status_code=400, detail="Path is outside configured browse roots")
    rows = []
    if target.exists():
        for item in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if item.is_dir():
                rows.append({"name": item.name, "path": str(item), "readable": os.access(item, os.R_OK)})
    return {"path": str(target), "exists": target.exists(), "directories": rows}


@app.get("/api/search")
def api_search(
    q: str = Query("", max_length=200),
    source: str = Query("all"),
    limit: int = Query(100, ge=1, le=500),
) -> dict:
    root = output_root()
    manifests = root / "_MANIFESTS"
    query = q.strip().lower()
    files = {
        "manifest": manifests / "manifest_all.csv",
        "move_plan": manifests / "move_plan.csv",
        "applied": manifests / "applied_moves.csv",
        "filename_words": manifests / "filename_words.csv",
        "filename_analysis": manifests / "filename_analysis.csv",
        "face_groups": manifests / "face_groups.csv",
        "face_report": manifests / "face_cluster_report.csv",
        "face_merge_suggestions": manifests / "face_merge_suggestions.csv",
        "vision_labels": manifests / "vision_labels.csv",
        "vision_move_plan": manifests / "vision_move_plan.csv",
        "organized_duplicates": manifests / "organized_duplicates.csv",
    }
    selected = files if source == "all" else {source: files[source]} if source in files else {}
    if not selected:
        raise HTTPException(status_code=400, detail="Unsupported search source")
    results = []
    for name, path in selected.items():
        for row in read_csv(path):
            haystack = " ".join(str(value) for value in row.values()).lower()
            if query and query not in haystack:
                continue
            item = {"source": name, **row}
            results.append(item)
            if len(results) >= limit:
                return {"query": q, "source": source, "limit": limit, "results": results}
    return {"query": q, "source": source, "limit": limit, "results": results}


@app.get("/api/search/parse")
def api_search_parse(q: str = Query("", max_length=300)) -> dict:
    understanding = understand_search_query(q)
    return {"query": q, "parsed": understanding.get("parsed") or parse_natural_search(q), "understanding": understanding}


@app.get("/api/search/understand")
def api_search_understand(q: str = Query("", max_length=300)) -> dict:
    return understand_search_query(q)


@app.get("/api/media")
def api_media(
    q: str = Query("", max_length=200),
    media_type: str = Query("all"),
    type_filter: str = Query("", alias="type"),
    tag: str = Query("", max_length=120),
    author: str = Query("", max_length=120),
    face_group: str = Query("", max_length=120),
    favorite: str = Query("", max_length=16),
    has_subtitles: str = Query("", max_length=16),
    min_duration: str = Query("", max_length=40),
    max_duration: str = Query("", max_length=40),
    resolution: str = Query("", max_length=40),
    include_risk: bool = Query(False),
    semantic: bool = Query(False),
    randomize: bool = Query(False),
    seed: int = Query(0, ge=0),
    after_id: int = Query(0, ge=0, le=9223372036854775807),
    limit: int = Query(80, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    if media_type == "all" and type_filter in {"photo", "video"}:
        media_type = type_filter
    min_duration_value = parse_optional_float(min_duration)
    max_duration_value = parse_optional_float(max_duration)
    if semantic and q.strip() and not include_risk and not randomize:
        understanding = understand_search_query(q.strip())
        parsed = understanding.get("parsed") or parse_natural_search(q.strip())
        semantic_media_type = media_type if media_type != "all" else (parsed.get("media_type") or "all")
        semantic_tag = tag.strip()
        semantic_author = author.strip() or str(parsed.get("author") or "")
        semantic_face_group = face_group.strip() or str(parsed.get("face_group") or "")
        semantic_favorite = favorite.strip().lower() or str(parsed.get("favorite") or "")
        semantic_has_subtitles = has_subtitles.strip().lower() or str(parsed.get("has_subtitles") or "")
        semantic_min_duration = min_duration_value if min_duration_value is not None else parsed.get("min_duration")
        semantic_max_duration = max_duration_value if max_duration_value is not None else parsed.get("max_duration")
        semantic_resolution = resolution.strip() or str(parsed.get("resolution") or "")
        return semantic_media_search(
            q=str(parsed.get("semantic_query") or q.strip()),
            media_type=semantic_media_type,
            tag=semantic_tag,
            author=semantic_author,
            face_group=semantic_face_group,
            favorite=semantic_favorite,
            has_subtitles=semantic_has_subtitles,
            min_duration=semantic_min_duration,
            max_duration=semantic_max_duration,
            resolution=semantic_resolution,
            limit=limit,
            offset=offset,
            intent=(understanding.get("intent") or {}),
            fallback_q=q.strip(),
        )
    return media_query(
        q=q.strip(),
        media_type=media_type,
        tag=tag.strip(),
        author=author.strip(),
        face_group=face_group.strip(),
        favorite=favorite.strip().lower(),
        has_subtitles=has_subtitles.strip().lower(),
        min_duration=min_duration_value,
        max_duration=max_duration_value,
        resolution=resolution.strip(),
        limit=limit,
        offset=offset,
        include_risk=include_risk,
        randomize=randomize,
        random_seed=seed,
        after_id=after_id if isinstance(after_id, int) else 0,
    )


@app.get("/api/vision/calibrator/status")
def api_vision_calibrator_status() -> dict:
    return vision_calibrator_status(output_root())


@app.post("/api/vision/calibrator/train", status_code=202)
def api_train_vision_calibrator() -> dict:
    return enqueue_job("train-vision-calibrator")


@app.get("/api/risk")
def api_risk(limit: int = Query(100, ge=1, le=300)) -> dict:
    return risk_queue(limit=limit)


@app.post("/api/media/rebuild-index", status_code=202)
def api_rebuild_media_index() -> dict:
    return enqueue_job("index-metadata")


@app.post("/api/media/rebuild-similarity", status_code=202)
def api_rebuild_similarity() -> dict:
    return enqueue_job("index-similarity")


@app.get("/api/media/similarity-groups")
def api_similarity_groups(limit: int = Query(100, ge=1, le=300)) -> dict:
    return similarity_groups(limit=limit)


@app.post("/api/media/rebuild-semantic", status_code=202)
def api_rebuild_semantic() -> dict:
    return enqueue_job("index-semantic")


@app.get("/api/media/semantic-search")
def api_semantic_search(q: str = Query("", max_length=300), limit: int = Query(80, ge=1, le=200)) -> dict:
    understanding = understand_search_query(q)
    parsed = understanding.get("parsed") or {}
    return semantic_media_search(
        q=str(parsed.get("semantic_query") or q),
        media_type=str(parsed.get("media_type") or "all"),
        author=str(parsed.get("author") or ""),
        face_group=str(parsed.get("face_group") or ""),
        favorite=str(parsed.get("favorite") or ""),
        has_subtitles=str(parsed.get("has_subtitles") or ""),
        min_duration=parsed.get("min_duration"),
        max_duration=parsed.get("max_duration"),
        resolution=str(parsed.get("resolution") or ""),
        limit=limit,
        intent=understanding.get("intent") or {},
    )


@app.get("/api/media/{media_id}/similar")
def api_similar_media(media_id: int, limit: int = Query(40, ge=1, le=120)) -> dict:
    return similar_media(media_id=media_id, limit=limit)


def checked_media_detail(media_id: int) -> dict:
    detail = media_detail(media_id)
    if detail is None or detail.get("missing_since") or detail.get("risk_state") != "normal":
        raise HTTPException(status_code=404, detail="Media not found")
    path = Path(detail["path"]).resolve()
    try:
        path.relative_to(output_root().resolve())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Media path is outside library root") from exc
    if not path.exists():
        raise HTTPException(status_code=404, detail="Media file missing")
    detail["path"] = str(path)
    return detail


@app.get("/api/media/{media_id}")
def api_media_detail(media_id: int) -> dict:
    return checked_media_detail(media_id)


@app.post("/api/media/{media_id}/tag-feedback")
def api_media_tag_feedback(media_id: int, req: TagFeedbackRequest) -> dict:
    verdict = 1 if req.verdict in {"approve", "positive", "yes", "1", "true"} else -1
    try:
        return set_tag_feedback(media_id, req.tag, req.category, verdict, req.note)
    except KeyError:
        raise HTTPException(status_code=404, detail="Media not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/media/{media_id}/favorite")
def api_media_favorite(media_id: int, req: FavoriteRequest) -> dict:
    try:
        return set_media_favorite(media_id, req.favorite)
    except KeyError:
        raise HTTPException(status_code=404, detail="Media not found")


@app.post("/api/media/{media_id}/manual-tag")
def api_media_manual_tag(media_id: int, req: ManualTagRequest) -> dict:
    try:
        return add_manual_media_tag(media_id, req.tag, req.category)
    except KeyError:
        raise HTTPException(status_code=404, detail="Media not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/media/{media_id}/author")
def api_media_author(media_id: int, req: ManualAuthorRequest) -> dict:
    try:
        return set_manual_author(media_id, req.author)
    except KeyError:
        raise HTTPException(status_code=404, detail="Media not found")


@app.get("/api/media/{media_id}/file")
def api_media_file(media_id: int):
    detail = checked_media_detail(media_id)
    path = Path(detail["path"])
    return FileResponse(path, media_type=mime_for(path, detail.get("media_type", "")))


@app.get("/api/media/{media_id}/subtitles.vtt")
def api_media_subtitles(media_id: int, mode: str = Query("original", pattern="^(original|bilingual)$")):
    checked_media_detail(media_id)
    try:
        content, _ = subtitle_for_media(media_id, mode)
    except KeyError:
        raise HTTPException(status_code=404, detail="Media not found")
    if not content:
        raise HTTPException(status_code=404, detail="Subtitle not found")
    return Response(content=content, media_type="text/vtt; charset=utf-8", headers={"Cache-Control": "no-store"})


@app.get("/api/media/{media_id}/thumbnail")
def api_media_thumbnail(media_id: int):
    detail = cached_media_record(media_id)
    path = Path(detail["path"])
    root = Path(detail.get("root") or output_root()).resolve()
    thumb_dir = root / "_MANIFESTS" / MEDIA_THUMB_CACHE
    thumb = thumb_dir / f"{media_id}.jpg"
    if thumb.exists():
        try:
            source_is_newer = path.exists() and path.stat().st_mtime_ns > thumb.stat().st_mtime_ns
        except OSError:
            source_is_newer = False
        if not source_is_newer and cached_thumbnail_is_healthy(thumb):
            return FileResponse(thumb, media_type="image/jpeg", headers=THUMB_CACHE_HEADERS)
        try:
            thumb.unlink()
        except OSError:
            pass
        remove_thumbnail_health_marker(thumb)
    thumb_dir.mkdir(parents=True, exist_ok=True)
    if detail.get("media_type") == "photo" and write_smart_thumbnail(path, thumb):
        mark_thumbnail_healthy(thumb)
        return FileResponse(thumb, media_type="image/jpeg", headers=THUMB_CACHE_HEADERS)
    frame_previews, _ = frame_preview_paths(root, str(detail.get("relative_path") or ""))
    for frame in frame_previews:
        if thumbnail_is_healthy(frame):
            return FileResponse(frame, media_type="image/jpeg", headers=THUMB_CACHE_HEADERS)
    if detail.get("media_type") == "video" and run_ffmpeg_thumbnail(path, thumb, width=800, timeout=30):
        mark_thumbnail_healthy(thumb)
        return FileResponse(thumb, media_type="image/jpeg", headers=THUMB_CACHE_HEADERS)
    raise HTTPException(status_code=404, detail="Thumbnail not found")


@app.post("/api/media/{media_id}/thumbnail/rebuild")
def api_media_thumbnail_rebuild(media_id: int) -> dict:
    detail = cached_media_record(media_id)
    path = Path(detail["path"])
    root = Path(detail.get("root") or output_root()).resolve()
    thumb = root / "_MANIFESTS" / MEDIA_THUMB_CACHE / f"{media_id}.jpg"
    remove_thumbnail_health_marker(thumb)
    try:
        thumb.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not remove old thumbnail: {exc}") from exc
    thumb.parent.mkdir(parents=True, exist_ok=True)
    ok = False
    if detail.get("media_type") == "photo":
        ok = write_smart_thumbnail(path, thumb)
    elif detail.get("media_type") == "video":
        ok = run_ffmpeg_thumbnail(path, thumb, width=900, timeout=45)
    if not ok:
        raise HTTPException(status_code=500, detail="Could not rebuild a healthy thumbnail")
    mark_thumbnail_healthy(thumb)
    return {"ok": True, "id": media_id, "thumbnail": str(thumb.relative_to(root))}


@app.get("/api/media/{media_id}/contact-sheet")
def api_media_contact_sheet(media_id: int):
    detail = cached_media_record(media_id)
    root = Path(detail.get("root") or output_root()).resolve()
    _, sheet = frame_preview_paths(root, str(detail.get("relative_path") or ""))
    if sheet is None:
        raise HTTPException(status_code=404, detail="Contact sheet not found")
    return FileResponse(sheet, media_type="image/jpeg", headers=THUMB_CACHE_HEADERS)


@app.post("/api/media/{media_id}/contact-sheet/rebuild")
def api_media_contact_sheet_rebuild(media_id: int) -> dict:
    detail = cached_media_record(media_id)
    if detail.get("media_type") != "video":
        raise HTTPException(status_code=400, detail="Contact sheets are only available for videos")
    root = Path(detail.get("root") or output_root()).resolve()
    path = Path(detail["path"]).resolve()
    try:
        from backend.core.tg_media_library import Config, extract_one_media_frame_job, frame_cache_dir, media_cache_key
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Frame tools unavailable: {exc}") from exc

    import csv
    import shutil

    settings = get_settings()
    try:
        frames = int(settings.get("frames_per_video") or os.environ.get("FRAMES_PER_VIDEO", "3"))
    except (TypeError, ValueError):
        frames = 3
    frames = max(1, min(12, frames))
    config = Config(root=root, output_root=root)
    cache_dir = frame_cache_dir(config) / media_cache_key(path)
    try:
        shutil.rmtree(cache_dir)
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not clear old video overview cache: {exc}") from exc

    row = extract_one_media_frame_job(config, path, frames)
    if row.get("error") or not row.get("contact_sheet"):
        raise HTTPException(status_code=500, detail=row.get("error") or "Could not rebuild video overview")

    frame_index = root / "_MANIFESTS" / "frame_index.csv"
    frame_index.parent.mkdir(parents=True, exist_ok=True)
    rows = [item for item in read_csv(frame_index) if item.get("media_path") != row.get("media_path")]
    rows.append(row)
    import tempfile

    fieldnames = ["media_path", "cache_key", "kind", "frames", "frame_times", "contact_sheet", "error"]
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            encoding="utf-8-sig",
            dir=frame_index.parent,
            prefix=".frame_index.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, frame_index)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    with _FRAME_INDEX_LOCK:
        _FRAME_INDEX_CACHE["key"] = None
        _FRAME_INDEX_CACHE["rows"] = {}
    return {
        "ok": True,
        "id": media_id,
        "contact_sheet": row.get("contact_sheet"),
        "frames": len([item for item in (row.get("frames") or "").split("|") if item]),
    }


def record_manual_job(command: str, stdout: str, stderr: str = "", status: str = "done") -> int:
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO jobs (command, status, progress, message, started_at, finished_at, stdout, stderr)
            VALUES (?, ?, 100, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, ?, ?)
            """,
            (command, status, f"manual {command}", stdout[-20000:], stderr[-20000:]),
        )
        return int(cur.lastrowid)


@app.get("/api/authors/{actor_name}/thumbnail")
def api_author_thumbnail(actor_name: str):
    root = output_root()
    # Indexed authors include manual assignments outside the Actors directory.
    with connect() as conn:
        indexed = conn.execute("SELECT 1 FROM media_items WHERE root=? LIMIT 1", (str(root),)).fetchone()
        candidates = conn.execute(
            """SELECT id,media_type FROM media_items
               WHERE root=? AND author=? AND risk_state='normal' AND missing_since IS NULL
               ORDER BY media_type='photo' DESC, mtime DESC, id DESC LIMIT 6""",
            (str(root), actor_name),
        ).fetchall()
    if indexed:
        for mid, kind in candidates:
            try:
                return api_media_thumbnail(mid)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                if kind == "photo":
                    try:
                        return api_media_file(mid)
                    except HTTPException as missing:
                        if missing.status_code != 404:
                            raise
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    actor = safe_actor_name(actor_name)
    actor_dir = (root / "Actors" / actor).resolve()
    try:
        actor_dir.relative_to((root / "Actors").resolve())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid actor path") from exc
    photo_exts = {".jpg", ".jpeg", ".png", ".webp"}
    for base in [actor_dir / "Photos", actor_dir]:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.suffix.lower() in photo_exts:
                return FileResponse(path, media_type=mime_for(path, "photo"))

    thumb_dir = root / "_MANIFESTS" / "author_thumbs"
    thumb = thumb_dir / f"{actor}.jpg"
    if thumb.exists():
        return FileResponse(thumb, media_type="image/jpeg")
    video_exts = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
    video_dir = actor_dir / "Videos"
    if video_dir.exists():
        for video in sorted(video_dir.rglob("*")):
            if not video.is_file() or video.suffix.lower() not in video_exts:
                continue
            thumb_dir.mkdir(parents=True, exist_ok=True)
            if run_ffmpeg_thumbnail(video, thumb, width=800, timeout=30):
                return FileResponse(thumb, media_type="image/jpeg")

    aliases = {row.get("face_group", ""): row.get("actor_name", "") for row in read_csv(root / "_MANIFESTS" / "face_aliases.csv")}
    groups = read_csv(root / "_MANIFESTS" / "face_groups.csv")
    for row in groups:
        if aliases.get(row.get("face_group", "")) != actor:
            continue
        rel_frame = row.get("representative_frame") or row.get("frame_path")
        if rel_frame:
            image_path = (root / rel_frame).resolve()
            try:
                image_path.relative_to(root.resolve())
            except ValueError:
                continue
            if image_path.exists():
                return FileResponse(image_path, media_type="image/jpeg")
    raise HTTPException(status_code=404, detail="Thumbnail not found")


@app.get("/api/authors/{actor_name}/media")
def api_author_media(
    actor_name: str,
    media_type: str = Query("all"),
    limit: int = Query(80, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    return media_for_author(actor_name, media_type=media_type, limit=limit, offset=offset)


@app.post("/api/authors/rename")
def api_rename_actor(req: ActorRenameRequest) -> dict:
    old_name = safe_actor_name(req.old_name)
    new_name = safe_actor_name(req.new_name)
    proc = run_core_command(["rename-actor", old_name, new_name])
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr or proc.stdout)
    job_id = record_manual_job("rename-actor", f"{old_name} => {new_name}\n\n{proc.stdout}", proc.stderr)
    return {"ok": True, "stdout": proc.stdout, "job_id": job_id}


@app.post("/api/authors/exclude")
def api_exclude_actor(req: ActorExcludeRequest) -> dict:
    actor = safe_actor_name(req.actor_name)
    proc = run_core_command(["exclude-actor", actor])
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr or proc.stdout)
    job_id = record_manual_job("exclude-actor", f"actor_name={actor}\n\n{proc.stdout}", proc.stderr)
    return {"ok": True, "stdout": proc.stdout, "job_id": job_id}


@app.post("/api/authors/sync")
def api_sync_authors() -> dict:
    proc = run_core_command(["sync-authors"], timeout=300)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr or proc.stdout)
    job_id = record_manual_job("sync-authors", proc.stdout, proc.stderr)
    return {"ok": True, "stdout": proc.stdout, "job_id": job_id}


@app.get("/api/face-groups")
def api_face_groups() -> list[dict]:
    root = output_root()
    report = root / "_MANIFESTS" / "face_cluster_report.csv"
    groups = root / "_MANIFESTS" / "face_groups.csv"
    rows = read_csv(report) or read_csv(groups)
    aliases = {row.get("face_group", ""): row.get("actor_name", "") for row in read_csv(root / "_MANIFESTS" / "face_aliases.csv")}
    enhanced = []
    seen = set()
    for row in rows:
        group = row.get("face_group", "")
        if not group or group in seen:
            continue
        seen.add(group)
        item = {**row}
        item["actor_name"] = aliases.get(group, "")
        item["thumbnail_url"] = f"/api/face-groups/{group}/thumbnail"
        enhanced.append(item)
        if len(enhanced) >= 500:
            break
    return enhanced


@app.get("/api/face-merge-suggestions")
def api_face_merge_suggestions() -> list[dict]:
    root = output_root()
    return read_csv(root / "_MANIFESTS" / "face_merge_suggestions.csv")[:500]


@app.get("/api/face-groups/{face_group}/thumbnail")
def api_face_group_thumbnail(face_group: str):
    if not face_group.startswith("FaceGroup_"):
        raise HTTPException(status_code=400, detail="Invalid face group")
    root = output_root()
    groups = root / "_MANIFESTS" / "face_groups.csv"
    members = [row for row in read_csv(groups) if row.get("face_group") == face_group]
    if members:
        representative_frame = next(
            (row.get("representative_frame") for row in members if row.get("representative_frame")),
            "",
        )
        representative_rows = [
            row for row in members if row.get("frame_path") == representative_frame
        ]
        candidates = representative_rows or members
        row = max(candidates, key=lambda item: parse_face_area(item.get("area")))
        rel_frame = row.get("frame_path") or representative_frame
        if rel_frame:
            image_path = (root / rel_frame).resolve()
            try:
                image_path.relative_to(root.resolve())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid thumbnail path") from exc
            if image_path.exists():
                cropped = render_face_thumbnail(image_path, row.get("bbox"))
                if cropped is not None:
                    return Response(
                        content=cropped,
                        media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"},
                    )
                return FileResponse(image_path, media_type="image/jpeg")
    raise HTTPException(status_code=404, detail="Thumbnail not found")


@app.get("/api/face-groups/{face_group}/media")
def api_face_group_media(face_group: str, limit: int = Query(120, ge=1, le=300)) -> dict:
    if not face_group.startswith("FaceGroup_"):
        raise HTTPException(status_code=400, detail="Invalid face group")
    root = output_root()
    paths = []
    for row in read_csv(root / "_MANIFESTS" / "face_groups.csv"):
        if row.get("face_group") == face_group and row.get("media_path"):
            paths.append(row["media_path"])
    return media_by_relative_paths(root, sorted(set(paths)), limit=limit)


@app.post("/api/face-groups/name")
def api_name_face_group(req: FaceNameRequest) -> dict:
    if not req.face_group.startswith("FaceGroup_"):
        raise HTTPException(status_code=400, detail="Invalid face group")
    proc = run_core_command(["name-face-group", req.face_group, req.actor_name], timeout=60)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr or proc.stdout)
    job_id = record_manual_job(
        "name-face-group",
        f"face_group={req.face_group}\nactor_name={req.actor_name}\n\n{proc.stdout}",
        proc.stderr,
    )
    return {"ok": True, "stdout": proc.stdout, "job_id": job_id}


@app.post("/api/face-groups/merge")
def api_merge_face_group(req: FaceMergeRequest) -> dict:
    if not req.source_group.startswith("FaceGroup_") or not req.target_group.startswith("FaceGroup_"):
        raise HTTPException(status_code=400, detail="Invalid face group")
    if req.source_group == req.target_group:
        raise HTTPException(status_code=400, detail="Source and target are the same")
    proc = run_core_command(["merge-face-groups", req.source_group, req.target_group], timeout=60)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr or proc.stdout)
    job_id = record_manual_job(
        "merge-face-groups",
        f"source_group={req.source_group}\ntarget_group={req.target_group}\n\n{proc.stdout}",
        proc.stderr,
    )
    return {"ok": True, "stdout": proc.stdout, "job_id": job_id}


@app.post("/api/face-groups/merge-named")
def api_merge_named_face_groups(req: FaceMergeNamedRequest) -> dict:
    args = ["merge-named-face-groups"]
    if req.actor_name.strip():
        args.append(req.actor_name.strip())
    proc = run_core_command(args, timeout=60)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr or proc.stdout)
    job_id = record_manual_job(
        "merge-named-face-groups",
        f"actor_name={req.actor_name.strip() or '*'}\n\n{proc.stdout}",
        proc.stderr,
    )
    return {"ok": True, "stdout": proc.stdout, "job_id": job_id}


frontend_dir = Path(os.environ.get("FRONTEND_DIST", "/app/frontend/dist"))
if frontend_dir.exists():
    app.mount("/assets", StaticFiles(directory=frontend_dir / "assets"), name="assets")


@app.get("/{path:path}")
def frontend(path: str):
    index = frontend_dir / "index.html"
    if index.exists():
        return FileResponse(index, headers={"Cache-Control": "no-store, max-age=0"})
    return {"message": "Frontend is not built", "media_root": os.environ.get("MEDIA_ROOT", "/media")}


@app.head("/{path:path}")
def frontend_head(path: str):
    index = frontend_dir / "index.html"
    if index.exists():
        return FileResponse(index, headers={"Cache-Control": "no-store, max-age=0"})
    return {"message": "Frontend is not built"}
