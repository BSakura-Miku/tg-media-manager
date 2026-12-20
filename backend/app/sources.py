from __future__ import annotations

import csv
import os
import re
from io import StringIO
from pathlib import Path
from typing import Callable

from .db import connect, get_settings

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif"}
SKIP_DIRS = {"_MANIFESTS", "__MACOSX", ".git", "@eaDir"}

PLATFORM_PATTERNS = [
    ("twitter", re.compile(r"(?i)(twitter|x\.com|推特)")),
    ("onlyfans", re.compile(r"(?i)(onlyfans|\bof\b)")),
    ("fc2", re.compile(r"(?i)\bfc2\b")),
    ("telegram", re.compile(r"(?i)(telegram|\btg\b|电报)")),
    ("douyin", re.compile(r"(?i)(douyin|抖音)")),
]

TAG_RULES = [
    ("scene_environment", "室内居家", ["室内", "居家", "卧室", "家中", "房间", "床上"]),
    ("scene_environment", "户外露出", ["户外", "露出", "公园", "街拍", "室外"]),
    ("clothing_style", "JK学生", ["jk", "学生", "校服", "学妹", "水手服"]),
    ("clothing_style", "水手服制服", ["水手服", "制服", "校服"]),
    ("clothing_style", "COS角色", ["cos", "cosplay", "角色扮演", "原神", "碧蓝", "洛丽塔"]),
    ("clothing_style", "黑丝白丝", ["黑丝", "白丝", "丝袜", "长筒袜", "白袜"]),
    ("shooting_method", "自拍露脸", ["自拍", "露脸", "第一视角"]),
    ("shooting_method", "第三视角", ["第三视角", "摄影", "拍摄"]),
    ("content_type", "足交足控", ["足交", "足控", "脚", "美足"]),
    ("content_type", "口交", ["口交", "吹箫", "口活", "含弄", "舔棒", "blowjob", "oral"]),
    ("content_type", "手交", ["手交", "手活", "撸动", "打手枪", "handjob"]),
    ("content_type", "后入", ["后入", "背入", "后背体位", "doggy"]),
    ("content_type", "骑乘", ["骑乘", "女上位", "坐上去", "cowgirl"]),
    ("content_type", "内射中出", ["内射", "中出", "无套内射", "体内射精"]),
    ("content_type", "道具自慰", ["自慰", "自摸", "玩具", "跳蛋", "震动棒", "假阳具", "道具"]),
    ("content_type", "调教捆绑", ["调教", "捆绑", "束缚", "绑缚", "绳缚", "sm"]),
    ("clothing_style", "死库水泳装", ["死库水", "学校泳装", "竞泳", "泳装", "泳衣"]),
    ("quality", "4K", ["4k", "2160p"]),
    ("quality", "1080P", ["1080p", "fhd"]),
    ("quality", "720P", ["720p", "hd"]),
]

RISK_TERMS = ["未成年", "未满", "初中", "小学生", "幼", "萝莉", "1[2-7]岁"]


def configured_roots(settings):
    source = Path(settings.get("media_root") or os.getenv("MEDIA_ROOT", "/media")).resolve()
    library = Path(settings.get("output_root") or os.getenv("MEDIA_OUTPUT_ROOT") or source).resolve()
    return [str(source), str(library), settings.get("source_dirs") or os.getenv("MEDIA_SOURCE_DIRS", "")]


def media_root():
    return Path(configured_roots(get_settings())[0])


def output_root():
    return Path(configured_roots(get_settings())[1])


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\x00", "")
    return list(csv.DictReader(StringIO(text)))


def media_type_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in PHOTO_EXT:
        return "photo"
    return "other"


def safe_relative(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def hash8_from_name(value: str) -> str:
    match = re.search(r"(?i)([0-9a-f]{8})(?=\.[^.]+$|$)", Path(value or "").name)
    return match.group(1).lower() if match else ""


def normalized_text(value: str) -> str:
    return re.sub(r"[_\-.()[\]{}【】]+", " ", value).strip()


def first_match(pattern: str, text: str) -> str:
    match = re.search(pattern, text, flags=re.I)
    return match.group(0) if match else ""


def split_tokens(stem: str) -> list[str]:
    text = normalized_text(stem)
    tokens = [part.strip() for part in re.split(r"\s+|,|，|、|\|", text) if part.strip()]
    return [token for token in tokens if len(token) <= 40]


def parse_filename(filename: str, path: Path) -> dict:
    stem = Path(filename).stem
    text = normalized_text(stem)
    lower = text.lower()
    tokens = split_tokens(stem)
    platform = ""
    for name, pattern in PLATFORM_PATTERNS:
        if pattern.search(text):
            platform = name
            break
    date = first_match(r"20\d{2}[-_年.]?\d{1,2}[-_月.]?\d{1,2}", text)
    resolution = first_match(r"(?:[1-9]\d{2,4})[xX×](?:[1-9]\d{2,4})|(?:2160|1440|1080|720)[pP]|4[kK]", text)
    code = first_match(r"\b[A-Z]{2,6}[-_ ]?\d{2,6}\b", text)
    quality = (
        "4K"
        if re.search(r"(?i)(4k|2160p)", text)
        else "1080P"
        if re.search(r"(?i)1080p", text)
        else "720P"
        if re.search(r"(?i)720p", text)
        else ""
    )
    author = ""
    person = ""
    series = ""
    scene = ""
    if len(tokens) >= 2:
        author = (
            tokens[0] if not re.search(r"(?i)^(vid|img|video|photo|telegram|twitter|x|tg)$", tokens[0]) else ""
        )
        person = tokens[1] if author else tokens[0]
    elif tokens:
        person = tokens[0]
    for category, tag, words in TAG_RULES:
        if any(word.lower() in lower for word in words):
            if category == "scene_environment" and not scene:
                scene = tag
            break
    if len(tokens) >= 3:
        series = tokens[2]
    risk_state = "review" if any(re.search(term, text, flags=re.I) for term in RISK_TERMS) else "normal"
    return {
        "author": author[:80],
        "person": person[:80],
        "platform": platform,
        "series": series[:80],
        "code": code,
        "scene": scene,
        "quality": quality or resolution,
        "resolution": resolution,
        "date_text": date,
        "risk_state": risk_state,
    }


def tags_for(filename: str, rel_path: str, parsed: dict) -> list[dict]:
    text = f"{filename} {rel_path}".lower()
    tags: list[dict] = []
    for category, tag, words in TAG_RULES:
        if any(word.lower() in text for word in words):
            confidence = 0.92 if any(word.lower() in Path(filename).stem.lower() for word in words) else 0.78
            state = "confirmed" if confidence >= 0.85 else "pending"
            tags.append(
                {"tag": tag, "category": category, "confidence": confidence, "source": "filename", "state": state}
            )
    if parsed.get("platform"):
        tags.append(
            {
                "tag": parsed["platform"],
                "category": "source_platform",
                "confidence": 0.95,
                "source": "filename",
                "state": "confirmed",
            }
        )
    if parsed.get("quality"):
        tags.append(
            {
                "tag": parsed["quality"],
                "category": "quality",
                "confidence": 0.9,
                "source": "filename",
                "state": "confirmed",
            }
        )
    if parsed.get("risk_state") != "normal":
        tags.append(
            {"tag": "风险待确认", "category": "risk", "confidence": 0.8, "source": "filename", "state": "pending"}
        )
    unique = {}
    for item in tags:
        unique[(item["tag"], item["source"])] = item
    return list(unique.values())


def category_for_tag(tag: str) -> str:
    for category, known_tag, _words in TAG_RULES:
        if known_tag == tag:
            return category
    return "vision"


class SourceIndex:
    """One immutable lookup set per scan. Do not guess when short hashes collide."""

    def __init__(self, root):
        manifests = root / "_MANIFESTS"
        self.originals, self.moves, self.by_hash, self.moves_by_hash = {}, {}, {}, {}
        for row in read_csv(manifests / "manifest_all.csv"):
            if row.get("original_path"):
                self.originals[row["original_path"]] = row
            value = row.get("hash") or ""
            for key in (value, value[:8], row.get("hash8")):
                self.add_unique(self.by_hash, key, row)
        for row in movement_rows(manifests):
            self.moves.setdefault(row["new_path"], row)
            for key in (
                (row.get("hash_before") or row.get("hash") or "")[:8],
                hash8_from_name(row["original_path"]),
                hash8_from_name(row["new_path"]),
            ):
                self.add_unique(self.moves_by_hash, key, row)

    @staticmethod
    def add_unique(index, key, row):
        if key:
            key = key.lower()
            if index.setdefault(key, row) != row:
                index[key] = None


def movement_rows(manifests: Path) -> list[dict]:
    rows: list[dict] = []
    for row in read_csv(manifests / "applied_moves.csv"):
        if row.get("original_path") and row.get("new_path"):
            rows.append(
                {
                    **row,
                    "source_file": "applied_moves",
                    "original_path": row["original_path"],
                    "new_path": row["new_path"],
                }
            )
    for filename in (
        "vision_move_plan.csv",
        "face_move_plan.csv",
        "dedupe_move_plan.csv",
        "organized_duplicates.csv",
    ):
        for row in read_csv(manifests / filename):
            src = row.get("source") or row.get("original_path") or row.get("path") or row.get("media_path")
            dst = row.get("destination") or row.get("new_path") or row.get("duplicate_path")
            if src and dst:
                rows.append({**row, "source_file": filename, "original_path": src, "new_path": dst})
    for row in read_csv(manifests / "move_plan.csv"):
        src = row.get("original_path")
        dst = row.get("planned_path")
        if src and dst:
            rows.append({**row, "source_file": "move_plan", "original_path": src, "new_path": dst})
    return rows


def trace_original_source(
    root: Path, rel_path: str, hash_value: str = "", hash8: str = "", fallback_name: str = "", index=None
) -> dict:
    index = index or SourceIndex(root)
    short = (hash8 or hash8_from_name(rel_path) or hash8_from_name(fallback_name)).lower()
    path = rel_path
    source = ""
    kind = "index"
    visited = set()
    for _ in range(16):
        row = index.moves.get(path) or (index.moves_by_hash.get(short) if not visited else None)
        if not row or path in visited:
            break
        visited.add(path)
        source = path = row["original_path"]
        kind = row.get("source_file", "move_chain")
    manifest = index.originals.get(path) or index.by_hash.get(hash_value) or index.by_hash.get(short)
    if manifest:
        kind = "manifest_all"
        source = manifest.get("original_path") or source
    return {
        "display_original_name": (manifest or {}).get("original_name")
        or Path(source).name
        or fallback_name
        or Path(rel_path).name,
        "source_original_path": source,
        "original_name_source": kind,
    }


def iter_media_files(root: Path):
    def fail(exc):
        raise exc

    for base, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
        for name in files:
            path = Path(base) / name
            kind = media_type_for(path)
            if kind != "other" and not path.is_symlink() and path.is_file():
                yield path, kind


def check_library(root: Path, existing_count: int) -> tuple[int, int]:
    from uuid import uuid4

    if not root.is_dir():
        raise OSError("Media directory unavailable")
    marker = root / "_MANIFESTS" / ".tgmm-library"
    key = f"library_id:{root}"
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row:
            if marker.read_text().strip() != row[0]:
                raise OSError("Media library identity mismatch")
        else:
            if existing_count and not marker.exists():
                # Legacy libraries must have surviving paths before first enrollment.
                paths = conn.execute("SELECT path FROM media_items WHERE root=?", (str(root),))
                if not any(Path(item[0]).is_file() for item in paths):
                    raise OSError("Cannot identify legacy media library")
            marker.parent.mkdir(exist_ok=True)
            if not marker.exists():
                with marker.open("x") as handle:
                    handle.write(uuid4().hex)
            value = marker.read_text().strip()
            if not re.fullmatch("[0-9a-f]{32}", value):
                raise OSError("Invalid media library marker")
            conn.execute("INSERT INTO settings(key,value) VALUES (?,?)", (key, value))
    stat = root.stat()
    return stat.st_dev, stat.st_ino


def infer_author_from_path(root: Path, path: Path) -> str:
    rel = Path(safe_relative(root, path))
    parts = rel.parts
    if len(parts) >= 3 and parts[0] == "Actors":
        return parts[1]
    return ""


def infer_source_from_path(root: Path, path: Path) -> str:
    rel = Path(safe_relative(root, path))
    if not rel.parts:
        return ""
    if rel.parts[0] == "_REVIEW" and len(rel.parts) > 1:
        return "/".join(rel.parts[:3])
    return rel.parts[0]


NORMALIZED_MEDIA_NAME_RE = re.compile(r"(?i)^(?:VID|IMG)_\d{8}(?:_\d{6})?(?:_[^.]*)?_[0-9a-f]{8}\.[a-z0-9]+$")


def looks_like_normalized_media_name(value: str) -> bool:
    return bool(NORMALIZED_MEDIA_NAME_RE.match(Path(value or "").name))


ProgressCallback = Callable[[str, int, int, str], None]

CancelCheck = Callable[[], bool]
