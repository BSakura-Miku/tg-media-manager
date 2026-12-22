#!/usr/bin/env python3
from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
import sys
from uuid import uuid4
from dataclasses import field
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.core import file_operations as operations
import argparse
import csv
import hashlib
import heapq
import json
import math
import os
import re
import subprocess
import time
from io import StringIO

try:
    from PIL import Image
except Exception:
    Image = None


DEFAULT_ROOT = "/media"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
ORGANIZED_TOPS = {"_MANIFESTS", "_REVIEW", "Actors", "Mixed", "_DUPLICATES"}
HASH_CHUNK = 1024 * 1024

AD_PATTERNS = [
    r"电报\s*搜",
    r"telegram",
    r"\btg\b",
    r"频道",
    r"推广",
    r"完整资源",
    r"置顶",
    r"复制口令",
    r"迷路",
    r"订阅",
    r"更多",
    r"资源",
    r"@[\w_]{3,}",
    r"www\.",
    r"https?",
]

AGE_REVIEW_PATTERNS = [
    r"未成年",
    r"未满",
    r"高中",
    r"初中",
    r"中学生",
    r"小学生",
    r"幼",
    r"萝莉",
    r"\bjk\b",
    r"jk",
    r"校服",
    r"学生",
    r"1[2-7]\s*岁",
]

GENERIC_WORDS = {
    "推特",
    "twitter",
    "x",
    "onlyfans",
    "of",
    "fc2",
    "stripchat",
    "telegram",
    "tg",
    "电报",
    "视频",
    "图片",
    "合集",
    "精选",
    "原创",
    "国产",
    "日本",
    "番号",
    "有码",
    "无码",
    "高清",
    "流出",
    "偷拍",
    "自拍",
    "露脸",
    "网红",
    "抖音",
    "b站",
    "糖心",
    "草莓视频",
    "document",
    "new",
    "processed",
    "tweeload",
    "chinese",
    "img",
    "vid",
    "video",
    "mp4",
    "mov",
    "jpg",
    "jpeg",
    "png",
    "ds",
    "agad",
    "batch",
    "date",
}

DESCRIPTOR_WORDS = {
    "颜值",
    "高颜值",
    "可爱",
    "清纯",
    "纯欲",
    "美少女",
    "少女",
    "女神",
    "御姐",
    "学妹",
    "学姐",
    "学生",
    "高中生",
    "日本jk",
    "jk",
    "萝莉",
    "福利姬",
    "反差",
    "反差婊",
    "母狗",
    "女友",
    "情侣",
    "老婆",
    "女大",
    "小女友",
    "女上",
    "女仆",
    "大学生",
    "女骑士",
    "骑乘",
    "后入",
    "口交",
    "足交",
    "自慰",
    "掰穴",
    "露出",
    "啪啪啪",
    "啪啪",
    "做爱",
    "中出",
    "内射",
    "无套",
    "调教",
    "捆绑",
    "榨精",
    "白虎",
    "极品",
    "炮机",
    "嫩穴",
    "嫩逼",
    "嫩鲍",
    "美乳",
    "美臀",
    "大奶",
    "巨乳",
    "贫乳",
    "黑丝",
    "白丝",
    "丝袜",
    "双马尾",
    "足控",
    "蜜桃臀",
    "大白奶子",
    "震动棒",
    "写真",
    "眼镜妹",
    "白袜",
    "颜射",
    "户外",
    "原神",
    "瑜伽裤",
    "意淫自己妹妹",
    "喷水",
    "美穴",
    "汉服",
    "调教女友口交",
    "泄密反差婊",
    "紧急企划",
    "小恶魔",
    "擦边",
    "cos",
    "cosplay",
    "原创",
    "定制",
    "新档",
    "寄快递",
    "逛街",
    "露出",
    "反差婊",
    "网黄",
    "蜂腰",
    "美腿",
    "妹妹",
    "兄妹",
    "乱伦",
    "飞机杯",
    "姿势",
    "肉棒",
    "小穴",
    "骚",
    "操",
    "肏",
    "射",
    "插",
    "喷",
    "口",
    "逼",
    "穴",
    "坐骑",
    "停车场",
    "楼梯间",
    "面试",
    "会员群",
    "格式原因",
    "完整版",
    "鉴赏",
    "痒",
    "不射",
    "中出",
    "口",
    "修理工",
    "强迫",
    "半个月",
    "危险",
    "可恶",
    "教学",
    "艹",
    "援交",
    "掐脖子",
    "核弹",
    "喷射",
    "白丝",
    "自拍",
    "社区",
    "学院",
    "爸爸",
    "点个赞",
}

PROMO_ACCOUNTS = {
    "rewudingzh",
    "aifcb",
    "nvyoupd",
    "tgbalin",
    "dashen1256",
    "ssck999",
    "ssck666",
    "ysjzyhj",
    "fulidashu888",
}

try:
    from backend.app.taxonomy import load_keyword_categories

    KEYWORD_CATEGORIES = load_keyword_categories()
except Exception:
    KEYWORD_CATEGORIES = [
        ("JK学生", ["jk", "学生", "校服", "高中", "学妹", "学姐", "学生装"]),
        ("水手服制服", ["水手服", "水手", "制服", "学院风", "百褶裙", "领结"]),
        ("死库水泳装", ["死库水", "泳装", "泳衣", "竞泳", "比基尼", "school swimsuit"]),
        ("COS角色", ["cos", "cosplay", "原神", "王者荣耀", "角色", "女仆", "巫女", "汉服", "洛丽塔"]),
        ("黑丝白丝", ["黑丝", "白丝", "丝袜", "网袜", "吊带袜", "裤袜"]),
        ("自拍露脸", ["自拍", "露脸", "反差"]),
        ("户外露出", ["户外", "露出", "室外", "街拍", "停车场", "公园", "海边", "楼梯"]),
        ("室内居家", ["室内", "居家", "卧室", "浴室", "客厅", "酒店", "宿舍", "教室"]),
        ("足交足控", ["足交", "足控", "美足", "足底"]),
        ("调教捆绑", ["调教", "捆绑", "狗链", "乳夹", "项圈"]),
        ("口交", ["口交", "深喉"]),
        ("内射中出", ["内射", "中出"]),
        ("道具自慰", ["道具", "自慰", "跳蛋", "震动棒", "假阳具"]),
    ]

CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class Config:
    root: Path
    output_root: Path | None = None
    source_dirs: list[str] | None = None
    fast: bool = True
    batch: str = field(default_factory=lambda: os.environ.get("TGMM_BATCH") or uuid4().hex)

    def move(self, src, dst, **kwargs):
        return operations.move(self.library_root, src, dst, batch=self.batch, **kwargs)

    @property
    def library_root(self) -> Path:
        return self.output_root or self.root

    @property
    def manifests(self) -> Path:
        return self.library_root / "_MANIFESTS"

    @property
    def review(self) -> Path:
        return self.library_root / "_REVIEW"


def media_type(ext: str) -> str:
    if ext in VIDEO_EXT:
        return "video"
    if ext in PHOTO_EXT:
        return "photo"
    return "other"


def safe_component(value: str, fallback: str = "Unknown") -> str:
    value = CONTROL_RE.sub("", value)
    value = value.replace("/", "_").replace(":", "_").replace("\\", "_")
    value = re.sub(r"\s+", " ", value).strip(" ._-")
    return (value or fallback)[:80]


def rel(root: Path, path: Path) -> str:
    return str(path.relative_to(root))


def partial_hash(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            digest.update(handle.read(HASH_CHUNK))
            if size > HASH_CHUNK * 2:
                handle.seek(max(0, size - HASH_CHUNK))
                digest.update(handle.read(HASH_CHUNK))
        digest.update(str(size).encode())
        return digest.hexdigest()
    except Exception as exc:
        return "ERR_" + type(exc).__name__


def md5_hash(path: Path) -> str:
    digest = hashlib.md5()
    try:
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(HASH_CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    except Exception as exc:
        return "ERR_" + type(exc).__name__


def ffprobe_info(path: Path, fast: bool) -> tuple[str, str, str, str, str]:
    if fast:
        return "", "", "", "", ""
    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,duration:format=duration:format_tags=creation_time",
            "-of",
            "json",
            str(path),
        ]
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12)
        if out.returncode != 0:
            return "", "", "", "", "ffprobe_error"
        data = json.loads(out.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        fmt = data.get("format") or {}
        return (
            str(stream.get("duration") or fmt.get("duration") or ""),
            str(stream.get("width") or ""),
            str(stream.get("height") or ""),
            str((fmt.get("tags") or {}).get("creation_time", "")),
            "",
        )
    except Exception as exc:
        return "", "", "", "", type(exc).__name__


def video_duration_seconds(path: Path) -> float:
    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        if out.returncode != 0:
            return 0.0
        return max(0.0, float((out.stdout or "0").strip() or 0))
    except Exception:
        return 0.0


def image_info(path: Path, fast: bool) -> tuple[str, str, str, str, str]:
    if fast:
        return "", "", "", "", ""
    if Image is None:
        return "", "", "", "", "pil_unavailable"
    try:
        with Image.open(path) as img:
            exif_date = ""
            try:
                exif = img.getexif()
                exif_date = exif.get(36867) or exif.get(306) or ""
            except Exception:
                pass
            return "", str(img.size[0]), str(img.size[1]), str(exif_date), ""
    except Exception as exc:
        return "", "", "", "", type(exc).__name__


def normalize_date(mtime: float, creation: str) -> tuple[str, str]:
    if creation:
        match = re.search(r"(20\d\d)[-:]?(\d\d)[-:]?(\d\d)[T _:]?(\d\d)?[:]?(\d\d)?[:]?(\d\d)?", creation)
        if match:
            year, month, day, hour, minute, second = match.groups()
            return f"{year}{month}{day}_{hour or '00'}{minute or '00'}{second or '00'}", "metadata"
    return time.strftime("%Y%m%d_%H%M%S", time.localtime(mtime)), "mtime"


def duration_slug(duration: str) -> str:
    try:
        seconds = int(float(duration))
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        secs = seconds % 60
        if hours:
            return f"{hours}h{minutes:02d}m{secs:02d}s"
        if minutes:
            return f"{minutes}m{secs:02d}s"
        return f"{secs}s"
    except Exception:
        return "durNA"


def resolution_slug(width: str, height: str) -> str:
    return f"{width}x{height}" if width and height else "resNA"


def compact_token(token: str) -> str:
    return re.sub(r"[\s_\-·・.。:：/\\|]+", "", token.lower())


def has_cjk_or_kana(token: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff\u3040-\u30ff]", token))


def looks_like_random_or_batch_name(token: str) -> bool:
    low = token.lower()
    compact = compact_token(token)
    if re.fullmatch(r"[0-9a-f]{8,64}", low):
        return True
    if re.search(r"\d", token) and not has_cjk_or_kana(token):
        return True
    if re.fullmatch(r"[a-z0-9]{12,64}", low) and not has_cjk_or_kana(token):
        return True
    if re.fullmatch(r"[A-Z]{2,8}\d{2,6}", token):
        return True
    if re.fullmatch(r"\d+\.mp4", low):
        return True
    if re.fullmatch(r"[A-Z]{5,16}", token):
        return True
    if re.fullmatch(r"[A-Za-z0-9]{8,64}", token) and re.search(r"[A-Z]", token) and re.search(r"[a-z]", token):
        return True
    if re.fullmatch(r"[A-Za-z]{5,16}", token) and re.search(r"[A-Z]", token) and re.search(r"[a-z]", token) and not re.fullmatch(r"[A-Z][a-z]{4,15}", token):
        return True
    if re.fullmatch(r"[A-Za-z0-9]{5,64}", token) and re.search(r"\d", token) and re.search(r"[A-Z]", token) and not has_cjk_or_kana(token):
        return True
    if re.fullmatch(r"\d+(\(\d+\))?", token):
        return True
    if re.match(r"^\d{1,2}月\d{1,2}日", token):
        return True
    if re.match(r"^\d{2,4}", token) and has_cjk_or_kana(token):
        return True
    if "(" in token or ")" in token or "（" in token or "）" in token:
        return True
    if has_cjk_or_kana(token) and len(token) > 6:
        return True
    if any(ch in token for ch in "[]【】「」"):
        return True
    if re.search(r"[，。！？、,.!?😍🤤]", token):
        return True
    if re.search(r"(原创|定制|新档|露出|妹妹|兄妹|乱伦|反差|网黄|万粉|嫩穴|激情|销魂|不射|中出|修理工|强迫|危险|教学|艹|援交|掐脖子|核弹|喷射|白丝|自拍|社区|学院|爸爸|点个赞|痒)", compact):
        return True
    return False


def is_ad_or_description(token: str) -> bool:
    low = token.lower()
    compact = compact_token(token)
    if not token or len(token) < 2 or len(token) > 32:
        return True
    if "@" in token or low.startswith("tg"):
        return True
    if low in PROMO_ACCOUNTS:
        return True
    if compact in {compact_token(x) for x in GENERIC_WORDS | DESCRIPTOR_WORDS}:
        return True
    if any(re.search(pattern, low, re.I) for pattern in AD_PATTERNS):
        return True
    if re.search(r"\b[a-z0-9-]+\.(cc|com|net|org|la|tv)\b", low):
        return True
    if re.fullmatch(r"\d+", token):
        return True
    if re.fullmatch(r"\d+月\d+日", token):
        return True
    if re.fullmatch(r"(20)?\d{2}[-_.]?\d{1,2}[-_.]?\d{1,2}", token):
        return True
    if re.fullmatch(r"agad[a-z0-9_\\-]+", low):
        return True
    if re.fullmatch(r"[a-z]{1,4}", low):
        return True
    if looks_like_random_or_batch_name(token):
        return True
    if re.search(r"(女上|女仆|啪啪啪|啪啪|颜值|日本jk|电报搜|资源|频道|合集|精选|高清|极品|炮机|大学生|嫩逼|震动棒|写真|眼镜妹|白袜|颜射|户外|原神|瑜伽裤|自己妹妹|喷水|美穴|汉服)", compact):
        return True
    return False


def clean_actor_token(token: str) -> str:
    token = token.strip().strip("#@[]()（）【】,，.。:：;；!！?？'\"“” ")
    token = re.sub(r"^(推特|twitter|x|onlyfans|of|fc2|coser|福利姬)[-_ ]*", "", token, flags=re.I)
    token = safe_component(token, "")
    if is_ad_or_description(token):
        return ""
    return token


def actor_candidates(name: str) -> list[str]:
    stem = Path(name).stem
    candidates: list[str] = []

    for match in re.finditer(r"#([^#@\s_\-，,。:：;；【】\[\]()（）]+)", stem):
        token = clean_actor_token(match.group(1))
        if token:
            candidates.append(token)

    # Prefix-based names are useful for "#actor_..." dumps, but reject Telegram media ids first.
    prefix = re.split(r"[_\- ]", stem, maxsplit=1)[0]
    if not prefix.startswith("#") and not re.fullmatch(r"AgAD[A-Za-z0-9_-]+", prefix):
        token = clean_actor_token(prefix)
        if token:
            candidates.append(token)

    # Bare @ handles are usually promo channels in this dataset, so do not use them as actor names.
    seen: list[str] = []
    for candidate in candidates:
        if candidate not in seen:
            seen.append(candidate)
    return seen[:5]


def flags_for(name: str) -> str:
    low = name.lower()
    flags = []
    if any(re.search(pattern, low, re.I) for pattern in AD_PATTERNS):
        flags.append("ad_or_promo")
    if any(re.search(pattern, low, re.I) for pattern in AGE_REVIEW_PATTERNS):
        flags.append("needs_age_review")
    if len(name) > 180:
        flags.append("very_long_name")
    return ";".join(flags)


def keyword_category(text: str) -> str:
    compact = compact_token(text)
    low = text.lower()
    for category, keywords in KEYWORD_CATEGORIES:
        for keyword in keywords:
            if keyword.lower() in low or compact_token(keyword) in compact:
                return category
    return ""


def ensure_dirs(config: Config) -> None:
    for directory in [
        config.manifests,
        config.review / "UnknownActor",
        config.review / "NeedsManualCheck",
        config.review / "Duplicates",
        config.library_root / "Actors",
        config.library_root / "Mixed",
    ]:
        directory.mkdir(parents=True, exist_ok=True)


def iter_source_files(config: Config):
    sources = [config.root / item.strip().strip("/") for item in (config.source_dirs or []) if item.strip()]
    if not sources:
        sources = [config.root]
    def fail(exc):
        raise exc
    for source in sources:
        source.resolve().relative_to(config.root.resolve())
        if not source.is_dir():
            raise OSError("Configured source unavailable")
        for dirpath, dirnames, filenames in os.walk(source, onerror=fail):
            current = Path(dirpath)
            dirnames[:] = [d for d in dirnames if not (current == config.root and d in ORGANIZED_TOPS)]
            for filename in filenames:
                path = current / filename
                if not path.is_symlink() and path.is_file():
                    yield path


def build_rows(config: Config) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    scanned = 0
    for path in iter_source_files(config):
        stat = path.stat()
        ext = path.suffix.lower() or "[none]"
        kind = media_type(ext)
        digest = partial_hash(path)
        duration = width = height = creation = media_error = ""
        if kind == "video":
            duration, width, height, creation, media_error = ffprobe_info(path, config.fast)
        elif kind == "photo":
            duration, width, height, creation, media_error = image_info(path, config.fast)
        date_key, date_source = normalize_date(stat.st_mtime, creation)
        year_month = f"{date_key[:4]}-{date_key[4:6]}" if re.match(r"20\d{6}_", date_key) else time.strftime("%Y-%m", time.localtime(stat.st_mtime))
        actors = actor_candidates(path.name)
        flags = flags_for(path.name)
        if media_error:
            flags = (flags + ";" if flags else "") + "media_probe_error"
        rows.append(
            {
                "original_path": rel(config.root, path),
                "original_name": path.name,
                "extension": ext,
                "type": kind,
                "size_bytes": str(stat.st_size),
                "mtime_ns": str(stat.st_mtime_ns),
                "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
                "hash": digest,
                "hash8": digest[:8] if not digest.startswith("ERR_") else digest,
                "duration": duration,
                "width": width,
                "height": height,
                "creation_time": creation,
                "date_key": date_key,
                "date_source": date_source,
                "year_month": year_month,
                "actor_candidates": "|".join(actors),
                "canonical_actor": actors[0] if len(actors) == 1 else "",
                "flags": flags,
                "media_error": media_error,
            }
        )
        scanned += 1
        if scanned % 1000 == 0:
            print(f"scanned {scanned} files", flush=True)
    return rows


def mark_duplicates(rows: list[dict[str, str]]) -> None:
    groups: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        groups[(row["type"], row["size_bytes"], row["hash"])].append(row)
    for key, members in groups.items():
        if len(members) > 1 and not str(key[2]).startswith("ERR_"):
            for index, row in enumerate(sorted(members, key=lambda item: item["original_path"])):
                extra = "duplicate_keep" if index == 0 else "duplicate_candidate"
                row["flags"] = (row["flags"] + ";" if row["flags"] else "") + extra


def planned_path(config: Config, row: dict[str, str], used_paths: Counter) -> str:
    ext = row["extension"] if row["extension"] != "[none]" else ""
    kind = row["type"]
    flags = set(filter(None, row["flags"].split(";")))
    if kind not in {"video", "photo"}:
        base_dir = config.review / "NeedsManualCheck"
        prefix = "FILE"
    elif "needs_age_review" in flags:
        base_dir = config.review / "NeedsManualCheck" / "AgeReview" / kind.capitalize()
        prefix = "VID" if kind == "video" else "IMG"
    elif "media_probe_error" in flags:
        base_dir = config.review / "NeedsManualCheck" / kind.capitalize()
        prefix = "VID" if kind == "video" else "IMG"
    elif "duplicate_candidate" in flags:
        base_dir = config.review / "Duplicates" / kind.capitalize()
        prefix = "VID" if kind == "video" else "IMG"
    elif not row["canonical_actor"]:
        category = keyword_category(row["original_name"])
        if category:
            media_folder = "Videos" if kind == "video" else "Photos"
            base_dir = config.review / "Keywords" / category / media_folder
        else:
            base_dir = config.review / "UnknownActor" / kind.capitalize() / row["year_month"]
        prefix = "VID" if kind == "video" else "IMG"
    else:
        media_folder = "Videos" if kind == "video" else "Photos"
        base_dir = config.library_root / "Actors" / safe_component(row["canonical_actor"]) / media_folder
        prefix = "VID" if kind == "video" else "IMG"

    if kind == "video":
        filename = f"{prefix}_{row['date_key']}_{duration_slug(row['duration'])}_{resolution_slug(row['width'], row['height'])}_{row['hash8']}{ext}"
    elif kind == "photo":
        filename = f"{prefix}_{row['date_key']}_{resolution_slug(row['width'], row['height'])}_{row['hash8']}{ext}"
    else:
        filename = f"{prefix}_{row['date_key']}_{row['hash8']}_{safe_component(row['original_name'], 'file')}"
    candidate = rel(config.library_root, base_dir / filename)
    used_paths[candidate] += 1
    if used_paths[candidate] > 1:
        p = Path(candidate)
        candidate = str(p.with_name(f"{p.stem}_{used_paths[candidate]:03d}{p.suffix}"))
    return candidate


def write_scan_outputs(config: Config, rows: list[dict[str, str]]) -> None:
    mark_duplicates(rows)
    actor_counts = Counter()
    for row in rows:
        for actor in row["actor_candidates"].split("|") if row["actor_candidates"] else []:
            actor_counts[actor] += 1

    manifest_fields = [
        "original_path",
        "original_name",
        "extension",
        "type",
        "size_bytes",
        "mtime",
        "mtime_ns",
        "hash",
        "hash8",
        "duration",
        "width",
        "height",
        "creation_time",
        "date_key",
        "date_source",
        "year_month",
        "actor_candidates",
        "canonical_actor",
        "flags",
        "media_error",
    ]
    with (config.manifests / "manifest_all.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=manifest_fields)
        writer.writeheader()
        writer.writerows(rows)

    with (config.manifests / "actor_aliases.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["canonical_name", "alias", "confidence", "count", "note"])
        writer.writeheader()
        for actor, count in actor_counts.most_common():
            if count >= 2:
                writer.writerow({"canonical_name": actor, "alias": actor, "confidence": "auto", "count": count, "note": "auto extracted from filenames"})

    used_paths: Counter = Counter()
    move_rows = []
    for row in rows:
        target = planned_path(config, row, used_paths)
        move_rows.append(
            {
                "action": "keep" if row["original_path"] == target else "move",
                "original_path": row["original_path"],
                "planned_path": target,
                "type": row["type"],
                "canonical_actor": row["canonical_actor"],
                "actor_candidates": row["actor_candidates"],
                "flags": row["flags"],
                "hash": row["hash"],
                "size_bytes": row["size_bytes"],
                "mtime_ns": row.get("mtime_ns", ""),
            }
        )

    move_fields = ["action", "original_path", "planned_path", "type", "canonical_actor", "actor_candidates", "flags", "hash", "size_bytes", "mtime_ns"]
    pending_plan = config.manifests / f".move_plan-{uuid4().hex}.tmp"
    with pending_plan.open("x", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=move_fields)
        writer.writeheader()
        writer.writerows(move_rows)
        handle.flush()
        os.fsync(handle.fileno())
    pending_plan.replace(config.manifests / "move_plan.csv")

    plan_by_original = {row["original_path"]: row["planned_path"] for row in move_rows}
    groups: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        groups[(row["type"], row["size_bytes"], row["hash"])].append(row)
    with (config.manifests / "duplicates.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        fields = ["group_key", "original_path", "planned_path", "keep_or_candidate", "hash", "size_bytes"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for key, members in groups.items():
            if len(members) > 1 and not str(key[2]).startswith("ERR_"):
                for index, row in enumerate(sorted(members, key=lambda item: item["original_path"])):
                    writer.writerow(
                        {
                            "group_key": f"{key[0]}:{key[1]}:{key[2][:16]}",
                            "original_path": row["original_path"],
                            "planned_path": plan_by_original.get(row["original_path"], ""),
                            "keep_or_candidate": "keep" if index == 0 else "candidate",
                            "hash": row["hash"],
                            "size_bytes": row["size_bytes"],
                        }
                    )

    summary = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "root": str(config.root),
        "output_root": str(config.library_root),
        "output_root": str(config.library_root),
        "files": len(rows),
        "by_type": dict(Counter(row["type"] for row in rows)),
        "move_actions": dict(Counter(row["action"] for row in move_rows)),
        "known_actor_files": sum(1 for row in rows if row["canonical_actor"]),
        "unknown_actor_files": sum(1 for row in rows if row["type"] in {"video", "photo"} and not row["canonical_actor"]),
        "needs_manual_check_files": sum(1 for row in rows if "needs_age_review" in row["flags"] or "media_probe_error" in row["flags"]),
        "duplicate_candidate_files": sum(1 for row in rows if "duplicate_candidate" in row["flags"]),
        "top_actors": actor_counts.most_common(40),
    }
    with (config.manifests / "summary.json").open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False))


def dict_rows_from_csv(path: Path):
    # Some Telegram filenames can carry embedded NULs through SMB; csv rejects them.
    text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\x00", "")
    return csv.DictReader(StringIO(text))


def scan(config: Config) -> None:
    ensure_dirs(config)
    rows = build_rows(config)
    if not rows and (config.manifests / "manifest_all.csv").exists():
        print("scan found no source download files; keeping existing manifests")
        refresh_state(config)
        return
    write_scan_outputs(config, rows)


def count_tree_files(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for _, _, filenames in os.walk(path):
        total += len(filenames)
    return total


def child_file_counts(path: Path, limit: int | None = None) -> list[dict[str, int | str]]:
    if not path.exists():
        return []
    rows = []
    for child in sorted([item for item in path.iterdir() if item.is_dir()], key=lambda item: item.name):
        rows.append({"name": child.name, "files": count_tree_files(child)})
    rows.sort(key=lambda item: (-int(item["files"]), str(item["name"])))
    return rows[:limit] if limit else rows


def refresh_state(config: Config) -> None:
    ensure_dirs(config)
    state = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "root": str(config.root),
        "top": {
            "actors": count_tree_files(config.library_root / "Actors"),
            "keywords": count_tree_files(config.review / "Keywords"),
            "unknown": count_tree_files(config.review / "UnknownActor"),
            "faces": count_tree_files(config.review / "Faces"),
            "duplicates": count_tree_files(config.review / "Duplicates"),
            "needs_manual_check": count_tree_files(config.review / "NeedsManualCheck"),
        },
        "source_leftovers": {
            name: count_tree_files(config.root / name)
            for name in (config.source_dirs or ["photos", "photos2", "videos", "videos2"])
        },
        "keywords": child_file_counts(config.review / "Keywords"),
        "actors_sample": child_file_counts(config.library_root / "Actors", 80),
    }
    path = config.manifests / "library_state.json"
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(state, ensure_ascii=False))


def apply_plan(config: Config, limit: int | None, include_review: bool) -> None:
    plan = config.manifests / "move_plan.csv"
    applied = config.manifests / "applied_moves.csv"
    rows = []
    for row in dict_rows_from_csv(plan):
        if row["action"] != "move":
            continue
        if "needs_age_review" in row.get("flags", "") and not row["planned_path"].startswith("_REVIEW/NeedsManualCheck/"):
            continue
        if not include_review and row["planned_path"].startswith("_REVIEW/NeedsManualCheck"):
            continue
        src = config.root / row["original_path"]
        dst = config.library_root / row["planned_path"]
        if not src.exists() or dst.exists():
            continue
        rows.append(row)
        if limit and len(rows) >= limit:
            break

    new_file = not applied.exists()
    moved = 0
    with applied.open("a", encoding="utf-8-sig", newline="") as handle:
        fields = ["applied_at", "original_path", "new_path", "type", "canonical_actor", "size_bytes", "hash_before", "hash_after", "status"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        if new_file:
            writer.writeheader()
        for row in rows:
            src = config.root / row["original_path"]
            dst = config.library_root / row["planned_path"]
            operations.checked(config.root, src)
            operations.checked(config.library_root, dst)
            before = partial_hash(src)
            stat = src.stat()
            if (before.startswith("ERR_") or before != row["hash"] or stat.st_size != int(row["size_bytes"])
                    or (row.get("mtime_ns") and stat.st_mtime_ns != int(row["mtime_ns"]))):
                raise ValueError("Source changed since scan; regenerate move plan")
            config.move(src, dst, source_root=config.root, kind="apply")
            after = partial_hash(dst)
            if before == after == row["hash"]:
                status = "moved"
            elif before == after:
                status = "moved_plan_hash_mismatch"
            else:
                status = "moved_content_hash_mismatch"
            writer.writerow(
                {
                    "applied_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "original_path": row["original_path"],
                    "new_path": row["planned_path"],
                    "type": row["type"],
                    "canonical_actor": row["canonical_actor"],
                    "size_bytes": row["size_bytes"],
                    "hash_before": before,
                    "hash_after": after,
                    "status": status,
                }
            )
            handle.flush()
            moved += 1
    print(f"moved {moved} files batch={config.batch}")
    if moved:
        refresh_state(config)


def rollback(config: Config, limit: int | None) -> None:
    applied = config.manifests / "applied_moves.csv"
    if not applied.exists():
        print("no applied_moves.csv")
        return
    rows = list(dict_rows_from_csv(applied))
    moved = 0
    for row in reversed(rows):
        if row.get("status") != "moved":
            continue
        src = config.library_root / row["new_path"]
        dst = config.root / row["original_path"]
        if not src.exists() or dst.exists():
            continue
        operations.checked(config.library_root, src)
        operations.checked(config.root, dst)
        if not row.get("hash_after") or partial_hash(src) != row["hash_after"]:
            raise ValueError("Rollback source changed")
        config.move(src, dst, destination_root=config.root, kind="legacy-rollback")
        moved += 1
        if limit and moved >= limit:
            break
    print(f"rolled back {moved} files")


def clean_empty_dirs(config: Config) -> None:
    removed = 0
    for top in [config.library_root / "Actors", config.library_root / "Mixed", config.review]:
        if not top.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(top, topdown=False):
            path = Path(dirpath)
            if path == top:
                continue
            try:
                if not any(path.iterdir()):
                    path.rmdir()
                    removed += 1
            except OSError:
                pass
    print(f"removed {removed} empty dirs")


def date_from_media_filename(path: Path) -> str:
    match = re.search(r"_(20\d{6})_", path.name)
    if match:
        value = match.group(1)
        return f"{value[:4]}-{value[4:6]}"
    try:
        return time.strftime("%Y-%m", time.localtime(path.stat().st_mtime))
    except Exception:
        return "UnknownDate"


def unique_destination(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    index = 2
    while True:
        candidate = path.with_name(f"{stem}_{index:03d}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def hash8_from_media_name(path: Path) -> str:
    match = re.search(r"_([0-9a-fA-F]{8})(?:_\d{3})?\.[^.]+$", path.name)
    return match.group(1).lower() if match else ""


def original_text_index(config: Config) -> dict[str, str]:
    index: dict[str, str] = {}
    log = config.manifests / "applied_moves.csv"
    if log.exists():
        for row in dict_rows_from_csv(log):
            original = row.get("original_path", "")
            for key in [row.get("hash_before", "")[:8], row.get("hash_after", "")[:8]]:
                if key:
                    index[key.lower()] = original
    manifest = config.manifests / "manifest_all.csv"
    if manifest.exists():
        for row in dict_rows_from_csv(manifest):
            original = row.get("original_name") or row.get("original_path", "")
            key = row.get("hash8", "")
            if key:
                index[key.lower()] = original
    return index


def classify_keywords(config: Config) -> None:
    index = original_text_index(config)
    moved = Counter()
    roots = [config.review / "UnknownActor"]
    for source_root in roots:
        if not source_root.exists():
            continue
        for file_path in sorted([p for p in source_root.rglob("*") if p.is_file()]):
            if not file_path.exists():
                continue
            key = hash8_from_media_name(file_path)
            original = index.get(key, file_path.name)
            category = keyword_category(original)
            if not category:
                continue
            kind = "Videos" if file_path.suffix.lower() in VIDEO_EXT else "Photos"
            dest = config.review / "Keywords" / category / kind / file_path.name
            dest = unique_destination(dest)
            try:
                config.move(file_path, dest)
                moved[category] += 1
            except FileNotFoundError:
                continue
    clean_empty_dirs(config)
    print("keyword_moved", dict(moved))
    if moved:
        refresh_state(config)


def analyze_filenames(config: Config, min_count: int) -> None:
    log = config.manifests / "applied_moves.csv"
    manifest = config.manifests / "manifest_all.csv"
    texts = []
    if log.exists():
        texts.extend(row.get("original_path", "") for row in dict_rows_from_csv(log))
    if manifest.exists():
        texts.extend((row.get("original_path") or row.get("original_name") or "") for row in dict_rows_from_csv(manifest))
    tag_counts = Counter()
    word_counts = Counter()
    suggestions = []
    for text in texts:
        base = Path(text).name
        for match in re.finditer(r"#([^#@\s_\-，,。:：;；【】\[\]()（）]+)", base):
            token = match.group(1).strip()
            cleaned = clean_actor_token(token)
            category = keyword_category(token)
            if cleaned:
                kind = "actor_candidate"
                value = cleaned
            elif category:
                kind = "keyword_candidate"
                value = category
            else:
                kind = "ignore_or_noise"
                value = token
            tag_counts[(token, kind, value)] += 1
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", base):
            if token.lower() in {"jpg", "jpeg", "png", "mp4", "mov", "telegram"}:
                continue
            word_counts[token] += 1

    analysis_path = config.manifests / "filename_analysis.csv"
    with analysis_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["token", "kind", "suggested_value", "count"])
        writer.writeheader()
        for (token, kind, value), count in tag_counts.most_common():
            if count >= min_count:
                writer.writerow({"token": token, "kind": kind, "suggested_value": value, "count": count})

    words_path = config.manifests / "filename_words.csv"
    with words_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["word", "count", "keyword_category", "actor_candidate"])
        writer.writeheader()
        for word, count in word_counts.most_common():
            if count < min_count:
                continue
            writer.writerow({
                "word": word,
                "count": count,
                "keyword_category": keyword_category(word),
                "actor_candidate": clean_actor_token(word),
            })
    print(f"filename_analysis {analysis_path} words {words_path}")


def all_organized_media_files(config: Config):
    roots = [
        config.library_root / "Actors",
        config.review / "Keywords",
        config.review / "UnknownActor",

        config.review / "Faces",
    ]
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() in VIDEO_EXT | PHOTO_EXT:
                yield path


def media_kind(path: Path) -> str:
    return "video" if path.suffix.lower() in VIDEO_EXT else "photo"


def media_cache_key(path: Path) -> str:
    key = hash8_from_media_name(path)
    if key:
        return key
    digest = partial_hash(path)
    return digest[:12] if not digest.startswith("ERR_") else hashlib.sha1(str(path).encode()).hexdigest()[:12]


def frame_cache_dir(config: Config) -> Path:
    return config.manifests / "vision_cache"


def cancel_requested() -> bool:
    cancel_file = os.environ.get("TGMM_CANCEL_FILE", "")
    return bool(cancel_file and Path(cancel_file).exists())


def progress_event(stage: str, processed: int, total: int, **extra) -> None:
    payload = {
        "stage": stage,
        "processed": processed,
        "total": total,
        "progress": int((processed / total) * 100) if total else 0,
        **extra,
    }
    print("TGMM_PROGRESS " + json.dumps(payload, ensure_ascii=False), flush=True)


def valid_cache_file(path: Path) -> bool:
    try:
        return path.exists() and path.stat().st_size > 1024
    except OSError:
        return False


def ffmpeg_hw_prefix() -> list[str]:
    mode = os.environ.get("FFMPEG_HWACCEL", "").strip().lower()
    if mode in {"", "none", "false", "0", "off"}:
        return []
    device = os.environ.get("FFMPEG_HW_DEVICE", "/dev/dri/renderD128")
    if mode in {"vaapi", "auto"} and Path(device).exists():
        return ["-hwaccel", "vaapi", "-hwaccel_device", device]
    if mode == "qsv":
        return ["-hwaccel", "qsv"]
    return []


def run_ffmpeg_with_fallback(base_cmd: list[str], out: Path, timeout: int) -> bool:
    prefixes = []
    hw = ffmpeg_hw_prefix()
    if hw:
        prefixes.append(hw)
    prefixes.append([])
    for prefix in prefixes:
        tmp = out.with_name(f".{out.stem}.tmp{out.suffix}")
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        cmd = ["ffmpeg", "-y", *prefix, *base_cmd[:-1], "-update", "1", str(tmp)]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
        except (subprocess.SubprocessError, OSError):
            continue
        if proc.returncode == 0 and valid_cache_file(tmp):
            tmp.replace(out)
            return True
        try:
            tmp.unlink()
        except OSError:
            pass
    return False


def dynamic_video_frame_count(duration: float, minimum: int) -> int:
    cap = max(3, int(os.environ.get("VIDEO_DYNAMIC_MAX_FRAMES", "18")))
    if duration <= 0:
        wanted = minimum
    elif duration < 45:
        wanted = 3
    elif duration < 180:
        wanted = 5
    elif duration < 600:
        wanted = 8
    elif duration < 1800:
        wanted = 12
    else:
        wanted = 16
    return max(1, min(cap, max(minimum, wanted)))


def video_sample_time(duration: float, index: int, count: int) -> str:
    if duration <= 0:
        return "0" if index == 0 else str(max(0, index * 7 + 1))
    if count <= 1:
        return str(max(0.0, min(duration - 0.5, duration * 0.45)))
    start = min(2.0, max(0.0, duration * 0.05))
    end = max(start, duration - min(2.0, max(0.0, duration * 0.05)))
    point = start + ((end - start) * index / (count - 1))
    return f"{max(0.0, min(duration - 0.25, point)):.3f}"


def make_contact_sheet(frames: list[Path], out: Path) -> Path | None:
    if not frames:
        return None
    if valid_cache_file(out) and all(frame.stat().st_mtime <= out.stat().st_mtime for frame in frames if frame.exists()):
        return out
    tile_w, tile_h = 240, 150
    columns = 3 if len(frames) <= 9 else 4
    rows = math.ceil(len(frames) / columns)
    if Image is None:
        return make_contact_sheet_ffmpeg(frames, out, columns, rows, tile_w, tile_h)
    tmp = out.with_name(f".{out.stem}.tmp{out.suffix}")
    try:
        sheet = Image.new("RGB", (columns * tile_w, rows * tile_h), (8, 12, 18))
        for idx, frame in enumerate(frames):
            with Image.open(frame) as img:
                img = img.convert("RGB")
                img.thumbnail((tile_w, tile_h))
                x = (idx % columns) * tile_w + (tile_w - img.width) // 2
                y = (idx // columns) * tile_h + (tile_h - img.height) // 2
                sheet.paste(img, (x, y))
        sheet.save(tmp, "JPEG", quality=84)
        if valid_cache_file(tmp):
            tmp.replace(out)
            return out
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
    return make_contact_sheet_ffmpeg(frames, out, columns, rows, tile_w, tile_h)


def make_contact_sheet_ffmpeg(frames: list[Path], out: Path, columns: int, rows: int, tile_w: int, tile_h: int) -> Path | None:
    tmp = out.with_name(f".{out.stem}.tmp{out.suffix}")
    pattern = str(frames[0].parent / "frame_*.jpg")
    vf = (
        f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,"
        f"pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=0x080c12,"
        f"tile={columns}x{rows}"
    )
    cmd = ["ffmpeg", "-y", "-pattern_type", "glob", "-i", pattern, "-vf", vf, "-frames:v", "1", "-q:v", "4", str(tmp)]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        if proc.returncode == 0 and valid_cache_file(tmp):
            tmp.replace(out)
            return out
    except (subprocess.SubprocessError, OSError):
        pass
    try:
        tmp.unlink()
    except OSError:
        pass
    return None


def extract_video_frames(src: Path, out_dir: Path, frames: int) -> tuple[list[Path], Path | None, list[float]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    duration = video_duration_seconds(src)
    frame_count = dynamic_video_frame_count(duration, frames)
    outputs = []
    times = []
    for i in range(frame_count):
        out = out_dir / f"frame_{i + 1:02d}.jpg"
        ss = video_sample_time(duration, i, frame_count)
        if valid_cache_file(out):
            outputs.append(out)
            times.append(float(ss))
            continue
        if out.exists():
            try:
                out.unlink()
            except OSError:
                pass
        vf = "thumbnail,scale=min(640\\,iw):-2"
        base_cmd = ["-ss", ss, "-i", str(src), "-frames:v", "1", "-vf", vf, "-q:v", "4", str(out)]
        if run_ffmpeg_with_fallback(base_cmd, out, 30):
            outputs.append(out)
            times.append(float(ss))
    if not outputs and not cancel_requested():
        from backend.core.mp4_recovery import recover_frames

        recovered = recover_frames(src, out_dir, cancel_requested)
        times = [stamp for stamp, _ in recovered]
        outputs = [frame for _, frame in recovered]
    sheet = make_contact_sheet(outputs, out_dir / "contact_sheet.jpg")
    return outputs, sheet, times


def extract_image_thumb(src: Path, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "frame_01.jpg"
    if valid_cache_file(out):
        return [out]
    if out.exists():
        try:
            out.unlink()
        except OSError:
            pass
    if Image is not None:
        tmp = out.with_name(f".{out.stem}.tmp{out.suffix}")
        try:
            with Image.open(src) as img:
                img = img.convert("RGB")
                width, height = img.size
                if width > 640:
                    height = max(1, int(height * (640 / width)))
                    width = 640
                    img = img.resize((width, height))
                img.save(tmp, "JPEG", quality=82)
            if valid_cache_file(tmp):
                tmp.replace(out)
                return [out]
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
    base_cmd = ["-i", str(src), "-frames:v", "1", "-vf", "scale=min(640\\,iw):-2", "-q:v", "4", str(out)]
    run_ffmpeg_with_fallback(base_cmd, out, 20)
    return [out] if valid_cache_file(out) else []


FRAME_COLUMNS = ["media_path", "cache_key", "kind", "frames", "frame_times", "contact_sheet", "error", "recovery"]


def write_frame_index(config: Config, rows: list[dict]) -> None:
    out = config.manifests / "frame_index.csv"
    existing_rows = dict_rows_from_csv(out) if out.exists() else []
    merged = {
        row.get("media_path", ""): row
        for row in existing_rows
        if row.get("media_path") and (config.library_root / row["media_path"]).exists()
    }
    merged.update({row.get("media_path", ""): row for row in rows if row.get("media_path")})
    tmp = out.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=FRAME_COLUMNS)
        writer.writeheader()
        writer.writerows(merged[key] for key in sorted(merged))
    tmp.replace(out)
    # Retain failures outside the current batch. Drop successful retries.
    error_out = config.manifests / "frame_errors.csv"
    error_tmp = error_out.with_suffix(".csv.tmp")
    with error_tmp.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=FRAME_COLUMNS)
        writer.writeheader()
        writer.writerows(row for row in merged.values() if row.get("error"))
    error_tmp.replace(error_out)


def extract_one_media_frame_job(config: Config, path: Path, frames: int) -> dict:
    key = media_cache_key(path)
    out_dir = frame_cache_dir(config) / key
    error = ""
    contact_sheet = None
    frame_times = []
    try:
        if media_kind(path) == "video":
            outputs, contact_sheet, frame_times = extract_video_frames(path, out_dir, frames)
        else:
            outputs = extract_image_thumb(path, out_dir)
        if not outputs:
            error = "no_frames"
    except Exception as exc:
        outputs = []
        contact_sheet = None
        frame_times = []
        error = type(exc).__name__
    return {
        "media_path": rel(config.library_root, path),
        "cache_key": key,
        "kind": media_kind(path),
        "frames": "|".join(str(p.relative_to(config.library_root)) for p in outputs),
        "frame_times": "|".join(f"{item:.3f}" for item in frame_times),
        "contact_sheet": str(contact_sheet.relative_to(config.library_root)) if contact_sheet else "",
        "error": error,
        "recovery": "mp4_avc" if outputs and outputs[0].name.startswith("recovered_") else "",
    }


def extract_frames(config: Config, limit: int | None, frames: int, workers: int, checkpoint_every: int, retry_failed: bool) -> None:
    cache = frame_cache_dir(config)
    cache.mkdir(parents=True, exist_ok=True)
    rows = []
    errors = []
    if retry_failed and (config.manifests / "frame_errors.csv").exists():
        retry_paths = []
        for row in dict_rows_from_csv(config.manifests / "frame_errors.csv"):
            media_path = row.get("media_path", "")
            if media_path:
                path = config.library_root / media_path
                if path.exists():
                    retry_paths.append(path)
        paths = retry_paths
    else:
        paths = list(all_organized_media_files(config))
    if limit:
        paths = paths[:limit]
    total = len(paths)
    workers = max(1, min(16, workers))
    checkpoint_every = max(10, checkpoint_every)
    processed = skipped = failed = 0
    progress_event("extract-frames", 0, total, workers=workers, frames_per_video=frames, message="starting")
    executor = ThreadPoolExecutor(max_workers=workers)
    fast_cancel = False
    try:
        futures = {executor.submit(extract_one_media_frame_job, config, path, frames): path for path in paths}
        for future in as_completed(futures):
            path = futures[future]
            if cancel_requested():
                progress_event("extract-frames", processed, total, message="cancel requested")
                fast_cancel = True
                executor.shutdown(wait=False, cancel_futures=True)
                write_frame_index(config, rows)
                return
            try:
                row = future.result()
            except Exception as exc:
                row = {
                    "media_path": rel(config.library_root, path),
                    "cache_key": media_cache_key(path),
                    "kind": media_kind(path),
                    "frames": "",
                    "frame_times": "",
                    "contact_sheet": "",
                    "error": type(exc).__name__,
                }
            rows.append(row)
            processed += 1
            if row.get("error"):
                failed += 1
                errors.append(row)
            else:
                frame_paths = [item for item in row.get("frames", "").split("|") if item]
                if frame_paths and all(valid_cache_file(config.library_root / item) for item in frame_paths):
                    skipped += 1
            if processed % checkpoint_every == 0 or processed == total:
                write_frame_index(config, rows)
                progress_event(
                    "extract-frames",
                    processed,
                    total,
                    failed=failed,
                    cached_or_done=skipped,
                    current=str(path.relative_to(config.library_root)) if path.is_relative_to(config.library_root) else str(path),
                )
    finally:
        if not fast_cancel:
            executor.shutdown(wait=True, cancel_futures=False)
    write_frame_index(config, rows)
    print(f"frame_index {len(rows)} rows")
    if errors:
        print(f"frame_errors {len(errors)} rows", flush=True)


def face_setup() -> None:
    print("Face backends are optional and local-only.")
    print("Docker vision image recommendation: install insightface, onnxruntime-openvino, opencv-python-headless, numpy, pillow.")
    print("OpenCLIP image classification requires torch and open-clip-torch.")
    print(f"FACE_PROVIDERS={os.environ.get('FACE_PROVIDERS', 'CPUExecutionProvider')}")
    print(f"OPENVINO_DEVICE={os.environ.get('OPENVINO_DEVICE', 'CPU')}")
    try:
        import onnxruntime as ort  # type: ignore
        print("ONNXRuntime providers: " + ", ".join(ort.get_available_providers()))
    except Exception as exc:
        print(f"ONNXRuntime unavailable: {type(exc).__name__}")
    print("No face data is uploaded by this script.")


try:
    from backend.app.vision_taxonomy import load_legacy_vision_prompts

    VISION_PROMPTS = load_legacy_vision_prompts()
except Exception:
    VISION_PROMPTS = [
        ("JK学生", ["student uniform", "Japanese school uniform", "JK style uniform"]),
        ("水手服制服", ["sailor uniform", "Japanese sailor school uniform", "pleated skirt uniform"]),
        ("死库水泳装", ["school swimsuit", "one piece swimsuit", "competition swimsuit"]),
        ("COS角色", ["cosplay costume", "anime cosplay", "game character cosplay", "maid costume"]),
        ("黑丝白丝", ["black stockings", "white stockings", "pantyhose", "thigh high socks"]),
        ("自拍露脸", ["selfie portrait", "face selfie", "mirror selfie"]),
        ("户外露出", ["outdoor scene", "street outdoor photo", "park beach outdoor scene"]),
        ("室内居家", ["indoor bedroom scene", "indoor room photo", "hotel room indoor scene"]),
        ("足交足控", ["feet close up", "bare feet close up", "stocking feet close up"]),
        ("调教捆绑", ["bondage accessories", "collar restraint", "rope restraint"]),
        ("道具自慰", ["adult toy", "vibrator", "toy in hand"]),
    ]


def load_open_clip_backend(strong: bool = False):
    try:
        import torch  # type: ignore
        import open_clip  # type: ignore
        from PIL import Image as PILImage  # type: ignore
    except Exception as exc:
        raise RuntimeError("OpenCLIP backend unavailable. Install torch, open-clip-torch, and pillow.") from exc
    model_name = os.environ.get("OPENCLIP_STRONG_MODEL" if strong else "OPENCLIP_MODEL", "ViT-SO400M-14-SigLIP2-378" if strong else "ViT-L-16-SigLIP2-256")
    pretrained = os.environ.get("OPENCLIP_STRONG_PRETRAINED" if strong else "OPENCLIP_PRETRAINED", "webli")
    model, _, preprocess = open_clip.create_model_and_transforms(model_name, pretrained=pretrained, device="cpu")
    tokenizer = open_clip.get_tokenizer(model_name)
    model.eval()
    labels = []
    prompts = []
    for category, variants in VISION_PROMPTS:
        for variant in variants:
            labels.append(category)
            prompts.append(variant)
    with torch.no_grad():
        text = tokenizer(prompts)
        text_features = model.encode_text(text)
        text_features /= text_features.norm(dim=-1, keepdim=True)
    return torch, PILImage, model, preprocess, labels, text_features, {"model": model_name, "pretrained": pretrained}


def vision_scan(config: Config, limit: int | None) -> None:
    frame_index = config.manifests / "frame_index.csv"
    if not frame_index.exists():
        raise SystemExit("frame_index.csv not found. Run extract-frames first.")
    frame_rows = list(dict_rows_from_csv(frame_index))
    total = min(limit or len(frame_rows), len(frame_rows))
    progress_event("vision-scan", 0, total, message="loading OpenCLIP model")
    strong_mode = os.environ.get("OPENCLIP_STRONG_MODE", "").lower() in {"1", "true", "yes", "on"}
    low_confidence_only = strong_mode and os.environ.get("OPENCLIP_STRONG_LOW_CONF_ONLY", "true").lower() not in {"0", "false", "no", "off"}
    try:
        low_confidence_threshold = float(os.environ.get("OPENCLIP_STRONG_THRESHOLD", "0.62"))
    except ValueError:
        low_confidence_threshold = 0.62
    existing_labels = {}
    labels_path = config.manifests / "vision_labels.csv"
    existing_rows = {
        row.get("media_path", ""): row
        for row in (dict_rows_from_csv(labels_path) if labels_path.exists() else [])
        if row.get("media_path") and (config.library_root / row["media_path"]).exists()
    }
    existing_embedding_rows = {}
    embeddings_path = config.manifests / "vision_embeddings.jsonl"
    if embeddings_path.exists():
        with embeddings_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("media_path") and (config.library_root / row["media_path"]).exists():
                    existing_embedding_rows[row["media_path"]] = row
    if low_confidence_only:
        for row in existing_rows.values():
            try:
                score = float(row.get("score") or 0)
            except ValueError:
                score = 0.0
            existing_labels[row.get("media_path", "")] = score
    try:
        torch, PILImage, model, preprocess, labels, text_features, model_info = load_open_clip_backend(strong=strong_mode)
    except RuntimeError as exc:
        raise SystemExit(str(exc))
    rows_by_path = dict(existing_rows)
    embeddings_by_path = dict(existing_embedding_rows)
    scanned = 0
    for frame_row in frame_rows:
        if cancel_requested():
            progress_event("vision-scan", scanned, total, message="cancel requested")
            break
        frame_paths = [p for p in frame_row.get("frames", "").split("|") if p]
        if low_confidence_only and existing_labels.get(frame_row.get("media_path", ""), 0.0) >= low_confidence_threshold:
            continue
        label_scores: dict[str, list[float]] = defaultdict(list)
        label_best: dict[str, tuple[float, str, list[float]]] = {}
        for frame_rel in frame_paths:
            frame_path = config.library_root / frame_rel
            if not frame_path.exists():
                continue
            try:
                image = preprocess(PILImage.open(frame_path).convert("RGB")).unsqueeze(0)
                with torch.no_grad():
                    image_features = model.encode_image(image)
                    image_features /= image_features.norm(dim=-1, keepdim=True)
                    logits = image_features @ text_features.T
                    if getattr(model, "logit_bias", None) is not None:
                        probs = torch.sigmoid(logits * model.logit_scale.exp() + model.logit_bias)[0]
                    else:
                        probs = (100.0 * logits).softmax(dim=-1)[0]
                top_k = min(4, len(labels))
                scores, indices = torch.topk(probs, k=top_k)
                vector = [round(float(x), 7) for x in image_features[0].detach().cpu().tolist()]
                for score, idx in zip(scores, indices):
                    category = labels[int(idx)]
                    value = float(score)
                    label_scores[category].append(value)
                    current = label_best.get(category)
                    if current is None or value > current[0]:
                        label_best[category] = (value, frame_rel, vector)
            except Exception:
                continue
        best = ("", 0.0, "", [])
        for category, values in label_scores.items():
            stability = min(1.0, len(values) / max(1, min(3, len(frame_paths))))
            score = (sum(values) / len(values)) * (0.75 + 0.25 * stability)
            if score > best[1] and category in label_best:
                frame_score, frame_rel, vector = label_best[category]
                best = (category, float(score), frame_rel, vector)
        rows_by_path[frame_row["media_path"]] = {
            "media_path": frame_row["media_path"],
            "category": best[0],
            "score": f"{best[1]:.6f}",
            "representative_frame": best[2],
        }
        if best[3]:
            embeddings_by_path[frame_row["media_path"]] = {
                "media_path": frame_row["media_path"],
                "representative_frame": best[2],
                "model": model_info["model"],
                "pretrained": model_info["pretrained"],
                "mode": "strong" if strong_mode else "default",
                "embedding": best[3],
            }
        scanned += 1
        if scanned % 25 == 0 or scanned == total:
            progress_event("vision-scan", scanned, total, current=frame_row.get("media_path", ""), label=best[0], score=round(best[1], 4), message=f"vision scanned {scanned}/{total}")
        if scanned % 100 == 0:
            print(f"vision scanned {scanned} media", flush=True)
        if limit and scanned >= limit:
            break
    out = config.manifests / "vision_labels.csv"
    tmp = out.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["media_path", "category", "score", "representative_frame"])
        writer.writeheader()
        writer.writerows(rows_by_path[key] for key in sorted(rows_by_path))
    tmp.replace(out)
    print(f"vision_labels {len(rows_by_path)} rows")
    embeddings_out = config.manifests / "vision_embeddings.jsonl"
    embeddings_tmp = embeddings_out.with_suffix(".jsonl.tmp")
    with embeddings_tmp.open("w", encoding="utf-8") as handle:
        for key in sorted(embeddings_by_path):
            row = embeddings_by_path[key]
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    embeddings_tmp.replace(embeddings_out)
    print(f"vision_embeddings {len(embeddings_by_path)} rows")


def load_face_backend():
    try:
        import face_recognition  # type: ignore
        return "face_recognition", face_recognition
    except Exception:
        pass
    try:
        import cv2  # type: ignore
        import onnxruntime as ort  # type: ignore
        from insightface.app import FaceAnalysis  # type: ignore
        model_root = Path(os.environ["INSIGHTFACE_HOME"]) if os.environ.get("INSIGHTFACE_HOME") else Path(os.environ.get("MODEL_ROOT", "/models")) / "insightface"
        requested = [item.strip() for item in os.environ.get("FACE_PROVIDERS", "CPUExecutionProvider").split(",") if item.strip()]
        available = set(ort.get_available_providers())
        providers = [provider for provider in requested if provider in available]
        if not providers:
            providers = ["CPUExecutionProvider"]
        provider_options = []
        for provider in providers:
            if provider == "OpenVINOExecutionProvider":
                provider_options.append({"device_type": os.environ.get("OPENVINO_DEVICE", "GPU")})
            else:
                provider_options.append({})
        app = FaceAnalysis(
            name=os.environ.get("INSIGHTFACE_MODEL", "buffalo_l"),
            root=str(model_root),
            providers=providers,
            provider_options=provider_options,
        )
        ctx_id = 0 if providers and providers[0] == "OpenVINOExecutionProvider" else -1
        try:
            app.prepare(ctx_id=ctx_id, det_size=(640, 640))
        except Exception:
            if providers == ["CPUExecutionProvider"]:
                raise
            app = FaceAnalysis(
                name=os.environ.get("INSIGHTFACE_MODEL", "buffalo_l"),
                root=str(model_root),
                providers=["CPUExecutionProvider"],
            )
            app.prepare(ctx_id=-1, det_size=(640, 640))
            providers = ["CPUExecutionProvider"]
        print(f"face backend insightface providers={','.join(providers)}", flush=True)
        return "insightface", (app, cv2)
    except Exception as exc:
        raise RuntimeError(
            "No local face backend available. Install insightface+onnxruntime+opencv-python-headless or face_recognition."
        ) from exc


def detect_faces(frame: Path, backend_name: str, backend) -> list[dict]:
    if backend_name == "face_recognition":
        image = backend.load_image_file(str(frame))
        boxes = backend.face_locations(image, model="hog")
        encodings = backend.face_encodings(image, boxes)
        faces = []
        for idx, (box, enc) in enumerate(zip(boxes, encodings)):
            top, right, bottom, left = box
            area = max(0, right - left) * max(0, bottom - top)
            faces.append({
                "face_index": idx,
                "bbox": [left, top, right, bottom],
                "area": area,
                "det_score": "",
                "embedding": [float(x) for x in enc],
            })
        return faces
    app, cv2 = backend
    img = cv2.imread(str(frame))
    if img is None:
        return []
    detections = app.get(img)
    faces = []
    for idx, face in enumerate(detections):
        x1, y1, x2, y2 = [int(v) for v in face.bbox]
        area = max(0, x2 - x1) * max(0, y2 - y1)
        faces.append({
            "face_index": idx,
            "bbox": [x1, y1, x2, y2],
            "area": area,
            "det_score": float(getattr(face, "det_score", 0.0)),
            "embedding": [float(x) for x in face.embedding],
        })
    return faces


def face_scan(config: Config, limit: int | None) -> None:
    frame_index = config.manifests / "frame_index.csv"
    if not frame_index.exists():
        raise SystemExit("frame_index.csv not found. Run extract-frames first.")
    try:
        backend_name, backend = load_face_backend()
    except RuntimeError as exc:
        raise SystemExit(str(exc))
    embedding_model = face_backend_model_name(backend_name)
    frame_rows = list(dict_rows_from_csv(frame_index))
    total_frames = sum(len([p for p in row.get("frames", "").split("|") if p]) for row in frame_rows)
    total = min(limit or total_frames, total_frames)
    progress_event("face-scan", 0, total, backend=backend_name, message="starting")
    out = config.manifests / "face_index.csv"
    rows_by_frame: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in (dict_rows_from_csv(out) if out.exists() else []):
        if row.get("media_path") and row.get("frame_path") and (config.library_root / row["media_path"]).exists():
            rows_by_frame[(row["media_path"], row["frame_path"])].append(row)
    scanned = 0
    for frame_row in frame_rows:
        frame_paths = [p for p in frame_row.get("frames", "").split("|") if p]
        for frame_rel in frame_paths:
            if cancel_requested():
                progress_event("face-scan", scanned, total, message="cancel requested")
                break
            frame_path = config.library_root / frame_rel
            if not frame_path.exists():
                continue
            frame_key = (frame_row["media_path"], frame_rel)
            rows_by_frame[frame_key] = []
            try:
                faces = detect_faces(frame_path, backend_name, backend)
            except Exception as exc:
                rows_by_frame[frame_key].append({
                    "media_path": frame_row["media_path"],
                    "frame_path": frame_rel,
                    "face_index": "",
                    "bbox": "",
                    "area": "",
                    "det_score": "",
                    "embedding": "",
                    "backend": backend_name,
                    "embedding_model": embedding_model,
                    "embedding_space": "",
                    "embedding_hash": "",
                    "error": type(exc).__name__,
                })
                continue
            for face in faces:
                embedding = normalized_face_embedding(face["embedding"])
                rows_by_frame[frame_key].append({
                    "media_path": frame_row["media_path"],
                    "frame_path": frame_rel,
                    "face_index": face["face_index"],
                    "bbox": json.dumps(face["bbox"]),
                    "area": face["area"],
                    "det_score": face["det_score"],
                    "embedding": json.dumps(face["embedding"]),
                    "backend": backend_name,
                    "embedding_model": embedding_model,
                    "embedding_space": face_embedding_space_fingerprint(
                        backend_name,
                        embedding_model,
                        len(face["embedding"]),
                    ),
                    "embedding_hash": face_embedding_hash(embedding) if embedding else "",
                    "error": "",
                })
            scanned += 1
            if scanned % 25 == 0 or scanned == total:
                progress_event("face-scan", scanned, total, current=frame_row.get("media_path", ""), faces=len(faces), message=f"face scanned {scanned}/{total}")
            if scanned % 100 == 0:
                print(f"face scanned {scanned} frames", flush=True)
            if limit and scanned >= limit:
                break
        if cancel_requested():
            break
        if limit and scanned >= limit:
            break
    tmp = out.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as handle:
        fields = [
            "media_path",
            "frame_path",
            "face_index",
            "bbox",
            "area",
            "det_score",
            "embedding",
            "backend",
            "embedding_model",
            "embedding_space",
            "embedding_hash",
            "error",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for key in sorted(rows_by_frame):
            writer.writerows(rows_by_frame[key])
    tmp.replace(out)
    row_count = sum(len(items) for items in rows_by_frame.values())
    print(f"face_index {row_count} rows")


def normalize_vector(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if not norm:
        return vec
    return [x / norm for x in vec]


def vector_distance(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return math.inf
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def normalized_face_embedding(value) -> list[float] | None:
    try:
        vec = [float(x) for x in value]
    except (TypeError, ValueError):
        return None
    if not vec or any(not math.isfinite(x) for x in vec):
        return None
    norm = math.sqrt(sum(x * x for x in vec))
    if not math.isfinite(norm) or norm <= 1e-12:
        return None
    return [x / norm for x in vec]


def face_embedding_from_row(row: dict) -> list[float] | None:
    value = row.get("embedding")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return None
    return normalized_face_embedding(value)


def face_embedding_hash(embedding: list[float] | None) -> str:
    if not embedding:
        return ""
    payload = "|".join(float(value).hex() for value in embedding)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def face_backend_model_name(backend: str) -> str:
    backend = (backend or "").strip().lower()
    if backend == "insightface":
        return os.environ.get("INSIGHTFACE_MODEL", "buffalo_l").strip() or "buffalo_l"
    if backend == "face_recognition":
        return "dlib_resnet_v1"
    return backend or "unknown"


def face_embedding_space_fingerprint(backend: str, model: str, dimension: int) -> str:
    payload = json.dumps(
        {
            "version": 1,
            "backend": (backend or "unknown").strip().lower(),
            "model": (model or "unknown").strip().lower(),
            "dimension": int(dimension),
        },
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "face-space-v1:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def face_embedding_space_key(row: dict, dimension: int) -> tuple[str, ...]:
    backend = (row.get("backend") or "unknown").strip().lower()
    fingerprint = (row.get("embedding_space") or "").strip()
    model = (row.get("embedding_model") or "").strip()
    if model:
        derived = face_embedding_space_fingerprint(backend, model, dimension)
        if fingerprint and fingerprint != derived:
            return ("fingerprint-mismatch", backend, fingerprint, derived, str(dimension))
        return (
            "fingerprinted",
            backend,
            derived,
            str(dimension),
        )
    if fingerprint:
        return ("fingerprinted", backend, fingerprint, str(dimension))
    # Old face_index.csv files did not record a model fingerprint. Keeping
    # legacy rows comparable with one another preserves report-only rebuilds,
    # while never assuming that they share a space with newly scanned rows.
    return ("legacy", backend, str(dimension))


def canonical_face_bbox(value) -> str:
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return ""
        try:
            value = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return ""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return ""
    coordinates = []
    for item in value:
        if isinstance(item, bool):
            return ""
        try:
            number = float(item)
        except (TypeError, ValueError):
            return ""
        if not math.isfinite(number):
            return ""
        coordinates.append(format(number, ".12g"))
    return ",".join(coordinates)


def face_identity_token(row: dict, embedding_hash: str) -> tuple[str, str]:
    face_index = str(row.get("face_index") or "").strip()
    if face_index:
        return ("index", face_index)
    bbox = canonical_face_bbox(row.get("bbox"))
    if bbox:
        return ("bbox", bbox)
    return ("embedding", embedding_hash)


def face_area(row: dict) -> float:
    try:
        value = float(row.get("area") or 0)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def union_face_pairs_vectorized(items: list[dict], parent: list[int], threshold: float, union) -> bool:
    try:
        import numpy as np
    except Exception:
        return False
    if not items:
        return True
    try:
        vectors = np.asarray([item["embedding_vec"] for item in items], dtype=np.float32)
    except Exception:
        return False
    if vectors.ndim != 2 or vectors.shape[0] != len(items):
        return False
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors = vectors / np.maximum(norms, 1e-12)
    min_similarity = 1.0 - (float(threshold) ** 2 / 2.0)
    block_size = max(128, int(os.environ.get("FACE_CLUSTER_BLOCK_SIZE", "1024") or 1024))
    total = len(items)
    indices = np.arange(total)
    for start in range(0, total, block_size):
        end = min(total, start + block_size)
        scores = vectors[start:end] @ vectors.T
        mask = scores >= min_similarity
        mask &= indices[None, :] > np.arange(start, end)[:, None]
        left, right = np.nonzero(mask)
        for local_i, j in zip(left.tolist(), right.tolist()):
            union(start + local_i, j)
        progress = int(end / max(1, total) * 100)
        payload = json.dumps({
            "stage": "face-cluster",
            "processed": end,
            "total": total,
            "progress": progress,
            "current": f"embedding block {start}-{end}",
            "message": f"face cluster compared {end}/{total}",
        }, ensure_ascii=False)
        print(f"TGMM_PROGRESS {payload}", flush=True)
    return True


def face_cluster(config: Config, threshold: float, preserve_names: bool = False) -> None:
    face_index = config.manifests / "face_index.csv"
    if not face_index.exists():
        raise SystemExit("face_index.csv not found. Run face-scan first.")
    items = []
    seen_faces = set()
    # An unattended scan must never recycle a manually named group ID.
    aliases = read_face_aliases(config) if preserve_names else {}
    previous = config.manifests / "face_groups.csv"
    def identity(row):
        return (row.get("media_path"), row.get("frame_path"), row.get("bbox"))
    named = {}
    retained = defaultdict(list)
    if aliases and previous.is_file():
        for old in dict_rows_from_csv(previous):
            if old.get("face_group") in aliases and old.get("bbox"):
                named[identity(old)] = old["face_group"]
    for row in dict_rows_from_csv(face_index):
        if row.get("error") or not row.get("embedding"):
            continue
        emb = face_embedding_from_row(row)
        if emb is None:
            continue
        embedding_hash = face_embedding_hash(emb)
        face_key = (
            row.get("media_path", ""),
            row.get("frame_path", ""),
            face_identity_token(row, embedding_hash),
        )
        if face_key in seen_faces:
            continue
        seen_faces.add(face_key)
        if identity(row) in named:
            retained[named[identity(row)]].append(row)
            continue
        items.append({
            **row,
            "embedding_vec": emb,
            "embedding_space_key": face_embedding_space_key(row, len(emb)),
        })
    parent = list(range(len(items)))

    def find(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    spaces: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for idx, item in enumerate(items):
        spaces[item["embedding_space_key"]].append(idx)
    for indices in spaces.values():
        subset = [items[idx] for idx in indices]
        vectorized = union_face_pairs_vectorized(
            subset,
            list(range(len(subset))),
            threshold,
            lambda a, b: union(indices[a], indices[b]),
        )
        if vectorized:
            continue
        for local_i, i in enumerate(indices):
            for j in indices[local_i + 1:]:
                if vector_distance(items[i]["embedding_vec"], items[j]["embedding_vec"]) <= threshold:
                    union(i, j)
    buckets: dict[int, list[dict]] = defaultdict(list)
    for idx, item in enumerate(items):
        buckets[find(idx)].append(item)
    groups = list(buckets.values())
    rows = []
    assigned = list(retained.items())
    idx = 1
    for group in groups:
        while f"FaceGroup_{idx:06d}" in aliases:
            idx += 1
        assigned.append((f"FaceGroup_{idx:06d}", group))
        idx += 1
    for gid, group in assigned:
        media = sorted({g["media_path"] for g in group})
        representative = max(group, key=face_area)
        for g in group:
            rows.append({
                "face_group": gid,
                "media_path": g["media_path"],
                "frame_path": g["frame_path"],
                "bbox": g["bbox"],
                "area": g["area"],
                "det_score": g["det_score"],
                "representative_frame": representative["frame_path"],
                "group_face_count": len(group),
                "group_media_count": len(media),
            })
    out = config.manifests / "face_groups.csv"
    temp = out.with_suffix(".csv." + uuid4().hex)
    with temp.open("x", newline="", encoding="utf-8-sig") as handle:
        fields = ["face_group", "media_path", "frame_path", "bbox", "area", "det_score", "representative_frame", "group_face_count", "group_media_count"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(out)
    print(f"face_groups {len(assigned)} groups {len(rows)} rows")


def refresh_face_group_metadata(rows: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        group = row.get("face_group", "")
        if group:
            groups[group].append(row)
    for group_rows in groups.values():
        representative = max(group_rows, key=face_area)
        media_count = len({row.get("media_path", "") for row in group_rows if row.get("media_path")})
        for row in group_rows:
            row["representative_frame"] = representative.get("frame_path", "")
            row["group_face_count"] = len(group_rows)
            row["group_media_count"] = media_count
    return rows


def read_face_aliases(config: Config) -> dict[str, str]:
    path = config.manifests / "face_aliases.csv"
    if not path.exists():
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=["face_group", "actor_name", "note"])
            writer.writeheader()
        return {}
    aliases = {}
    for row in dict_rows_from_csv(path):
        if row.get("face_group") and row.get("actor_name"):
            aliases[row["face_group"]] = row["actor_name"]
    return aliases


def write_face_move_plan(config: Config, apply: bool) -> None:
    groups_path = config.manifests / "face_groups.csv"
    if not groups_path.exists():
        raise SystemExit("face_groups.csv not found. Run face-cluster first.")
    aliases = read_face_aliases(config)
    seen_media = {}
    for row in dict_rows_from_csv(groups_path):
        media = row["media_path"]
        group = row["face_group"]
        size = int(row.get("group_face_count") or 0)
        if media not in seen_media or size > seen_media[media][1]:
            seen_media[media] = (group, size)
    rows = []
    moved = 0
    for media, (group, _size) in sorted(seen_media.items()):
        src = config.library_root / media
        if not src.exists() or any(part in {"Deleted", "NeedsManualCheck", "Duplicates"} for part in Path(media).parts):
            continue
        actor = aliases.get(group, "")
        kind = "Videos" if src.suffix.lower() in VIDEO_EXT else "Photos"
        if actor:
            dest = config.library_root / "Actors" / safe_component(actor) / kind / src.name
        else:
            dest = config.review / "Faces" / group / kind / src.name
        dest = unique_destination(dest)
        rows.append({"action": "move", "face_group": group, "actor_name": actor, "source": media, "destination": rel(config.library_root, dest)})
        if apply:
            config.move(src, dest)
            moved += 1
    out = config.manifests / "face_move_plan.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["action", "face_group", "actor_name", "source", "destination"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"face_move_plan {len(rows)} rows apply={apply} moved={moved}")
    if moved:
        refresh_state(config)


def name_face_group(config: Config, face_group: str, actor_name: str) -> None:
    path = config.manifests / "face_aliases.csv"
    rows = []
    found = False
    if path.exists():
        rows = list(dict_rows_from_csv(path))
    for row in rows:
        if row.get("face_group") == face_group:
            row["actor_name"] = actor_name
            found = True
    if not found:
        rows.append({"face_group": face_group, "actor_name": actor_name, "note": "manual"})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_group", "actor_name", "note"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"named {face_group} => {actor_name}")
    merge_named_face_groups(config, actor_name)


def merge_face_groups(config: Config, source_group: str, target_group: str) -> None:
    if source_group == target_group:
        raise SystemExit("source and target face groups are the same")
    groups_path = config.manifests / "face_groups.csv"
    if not groups_path.exists():
        raise SystemExit("face_groups.csv not found. Run face-cluster first.")
    rows = list(dict_rows_from_csv(groups_path))
    source_seen = any(row.get("face_group") == source_group for row in rows)
    target_seen = any(row.get("face_group") == target_group for row in rows)
    if not source_seen:
        raise SystemExit(f"{source_group} not found")
    if not target_seen:
        raise SystemExit(f"{target_group} not found")
    for row in rows:
        if row.get("face_group") == source_group:
            row["face_group"] = target_group
    rows = refresh_face_group_metadata(rows)
    with groups_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_group", "media_path", "frame_path", "bbox", "area", "det_score", "representative_frame", "group_face_count", "group_media_count"])
        writer.writeheader()
        writer.writerows(rows)

    aliases_path = config.manifests / "face_aliases.csv"
    alias_rows = list(dict_rows_from_csv(aliases_path)) if aliases_path.exists() else []
    source_actor = ""
    target_actor = ""
    kept_aliases = []
    for row in alias_rows:
        if row.get("face_group") == source_group:
            source_actor = row.get("actor_name", "")
            continue
        if row.get("face_group") == target_group:
            target_actor = row.get("actor_name", "")
        kept_aliases.append(row)
    if source_actor and not target_actor:
        kept_aliases.append({"face_group": target_group, "actor_name": source_actor, "note": f"merged from {source_group}"})
    with aliases_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_group", "actor_name", "note"])
        writer.writeheader()
        writer.writerows(kept_aliases)

    face_cluster_report(config)
    write_face_merge_suggestions(config)
    print(f"merged {source_group} => {target_group}")


def merge_named_face_groups(config: Config, actor_name: str | None = None) -> None:
    groups_path = config.manifests / "face_groups.csv"
    aliases_path = config.manifests / "face_aliases.csv"
    if not groups_path.exists():
        raise SystemExit("face_groups.csv not found. Run face-cluster first.")
    if not aliases_path.exists():
        print("face_aliases.csv not found; nothing to merge")
        return

    alias_rows = list(dict_rows_from_csv(aliases_path))
    actor_to_groups: dict[str, set[str]] = defaultdict(set)
    for row in alias_rows:
        actor = (row.get("actor_name") or "").strip()
        group = (row.get("face_group") or "").strip()
        if not actor or not group:
            continue
        if actor_name and actor != actor_name:
            continue
        actor_to_groups[actor].add(group)

    group_rows = list(dict_rows_from_csv(groups_path))
    group_counts = Counter(row.get("face_group", "") for row in group_rows)
    remap: dict[str, str] = {}
    merged_notes = []
    for actor, groups in sorted(actor_to_groups.items()):
        existing = [group for group in groups if group_counts.get(group, 0)]
        if len(existing) < 2:
            continue
        target = sorted(existing, key=lambda group: (-group_counts[group], group))[0]
        for group in existing:
            if group != target:
                remap[group] = target
        merged_notes.append(f"{actor}: {', '.join(sorted(existing))} => {target}")

    if not remap:
        print("named face groups already merged")
        return

    for row in group_rows:
        group = row.get("face_group", "")
        if group in remap:
            row["face_group"] = remap[group]
    group_rows = refresh_face_group_metadata(group_rows)
    with groups_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_group", "media_path", "frame_path", "bbox", "area", "det_score", "representative_frame", "group_face_count", "group_media_count"])
        writer.writeheader()
        writer.writerows(group_rows)

    kept_aliases = []
    seen_aliases = set()
    for row in alias_rows:
        group = row.get("face_group", "")
        actor = row.get("actor_name", "")
        target = remap.get(group, group)
        key = (target, actor)
        if key in seen_aliases:
            continue
        seen_aliases.add(key)
        kept_aliases.append({"face_group": target, "actor_name": actor, "note": row.get("note", "manual")})
    with aliases_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_group", "actor_name", "note"])
        writer.writeheader()
        writer.writerows(kept_aliases)

    face_cluster_report(config)
    write_face_merge_suggestions(config)
    print("merged named face groups")
    for note in merged_notes:
        print(note)


def update_face_alias_actor(config: Config, old_actor: str, new_actor: str | None) -> int:
    aliases_path = config.manifests / "face_aliases.csv"
    if not aliases_path.exists():
        return 0
    rows = list(dict_rows_from_csv(aliases_path))
    changed = 0
    kept = []
    for row in rows:
        if row.get("actor_name") == old_actor:
            changed += 1
            if new_actor:
                row["actor_name"] = new_actor
                row["note"] = f"renamed from {old_actor}"
                kept.append(row)
            continue
        kept.append(row)
    with aliases_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_group", "actor_name", "note"])
        writer.writeheader()
        writer.writerows(kept)
    return changed


def move_actor_media(config: Config, old_actor: str, new_actor: str | None) -> int:
    old_dir = config.library_root / "Actors" / safe_component(old_actor)
    if not old_dir.exists():
        raise SystemExit(f"actor not found: {old_actor}")
    if new_actor:
        base_dest = config.library_root / "Actors" / safe_component(new_actor)
    else:
        base_dest = config.review / "UnknownActor" / "ExcludedAuthor" / safe_component(old_actor)
    moved = 0
    for media_dir_name in ["Photos", "Videos"]:
        media_dir = old_dir / media_dir_name
        if not media_dir.exists():
            continue
        for src in sorted([path for path in media_dir.rglob("*") if path.is_file()]):
            dest = unique_destination(base_dest / media_dir_name / src.name)
            config.move(src, dest)
            moved += 1
    clean_empty_dirs(config)
    return moved


def rename_actor(config: Config, old_actor: str, new_actor: str) -> None:
    old_actor = old_actor.strip()
    new_actor = new_actor.strip()
    if not old_actor or not new_actor:
        raise SystemExit("old and new actor names are required")
    if safe_component(old_actor) == safe_component(new_actor):
        print("actor name unchanged")
        return
    moved = move_actor_media(config, old_actor, new_actor)
    aliases = update_face_alias_actor(config, old_actor, new_actor)
    refresh_state(config)
    print(f"renamed actor {old_actor} => {new_actor}")
    print(f"moved {moved} files")
    print(f"updated {aliases} face aliases")


def exclude_actor(config: Config, actor_name: str) -> None:
    actor_name = actor_name.strip()
    if not actor_name:
        raise SystemExit("actor name is required")
    moved = move_actor_media(config, actor_name, None)
    aliases = update_face_alias_actor(config, actor_name, None)
    refresh_state(config)
    print(f"excluded actor {actor_name}")
    print(f"moved {moved} files")
    print(f"removed {aliases} face aliases")


def sync_authors(config: Config) -> None:
    normalize_organized(config)
    merge_named_face_groups(config)
    write_face_move_plan(config, apply=False)
    refresh_state(config)
    print("authors synced")


def face_cluster_report(config: Config) -> None:
    path = config.manifests / "face_groups.csv"
    if not path.exists():
        raise SystemExit("face_groups.csv not found. Run face-cluster first.")
    groups = defaultdict(lambda: {"faces": 0, "media": set(), "rep": ""})
    for row in dict_rows_from_csv(path):
        g = groups[row["face_group"]]
        g["faces"] += 1
        g["media"].add(row["media_path"])
        g["rep"] = g["rep"] or row.get("representative_frame", "")
    rows = []
    for group, data in groups.items():
        rows.append({"face_group": group, "faces": data["faces"], "media": len(data["media"]), "representative_frame": data["rep"]})
    rows.sort(key=lambda r: (r["media"], r["faces"]), reverse=True)
    out = config.manifests / "face_cluster_report.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_group", "faces", "media", "representative_frame"])
        writer.writeheader()
        writer.writerows(rows)
    write_face_merge_suggestions(config)
    print(json.dumps({"groups": len(rows), "top": rows[:10]}, ensure_ascii=False))


def offer_face_merge_pair(
    heap: list[tuple],
    left_index: int,
    right_index: int,
    distance: float,
    limit: int,
) -> None:
    if limit <= 0 or not math.isfinite(distance):
        return
    item = (
        -distance,
        -left_index,
        -right_index,
        distance,
        left_index,
        right_index,
    )
    if len(heap) < limit:
        heapq.heappush(heap, item)
        return
    worst_key = (-heap[0][0], -heap[0][1], -heap[0][2])
    if (distance, left_index, right_index) < worst_key:
        heapq.heapreplace(heap, item)


def scalar_face_merge_pairs(
    records: list[dict],
    indices: list[int],
    threshold: float,
    limit: int,
    block_size: int,
    heap: list[tuple],
) -> None:
    total = len(indices)
    for start in range(0, total, block_size):
        end = min(total, start + block_size)
        for local_i in range(start, end):
            left_index = indices[local_i]
            left_vec = records[left_index]["_embedding_vec"]
            for local_j in range(local_i + 1, total):
                right_index = indices[local_j]
                distance = vector_distance(left_vec, records[right_index]["_embedding_vec"])
                if distance <= threshold + 1e-12:
                    offer_face_merge_pair(heap, left_index, right_index, distance, limit)


def stable_numpy_top_indices(distances, limit: int, np_module) -> list[int]:
    flat = distances.reshape(-1)
    finite_count = int(np_module.count_nonzero(np_module.isfinite(flat)))
    take = min(limit, finite_count)
    if take <= 0:
        return []
    if finite_count <= take:
        return np_module.flatnonzero(np_module.isfinite(flat)).tolist()
    kth_value = float(np_module.partition(flat, take - 1)[take - 1])
    selected = np_module.flatnonzero(flat < kth_value).tolist()
    remaining = take - len(selected)
    if remaining <= 0:
        return selected[:take]
    width = int(distances.shape[1])
    for row_index in range(int(distances.shape[0])):
        equal_columns = np_module.flatnonzero(distances[row_index] == kth_value)
        if not equal_columns.size:
            continue
        chosen = equal_columns[:remaining]
        selected.extend((row_index * width + int(column)) for column in chosen.tolist())
        remaining -= int(chosen.size)
        if remaining <= 0:
            break
    return selected


def numpy_face_merge_pairs(
    records: list[dict],
    indices: list[int],
    threshold: float,
    limit: int,
    block_size: int,
    heap: list[tuple],
    np_module,
) -> bool:
    if len(indices) < 2:
        return True
    try:
        vectors = np_module.asarray(
            [records[index]["_embedding_vec"] for index in indices],
            dtype=np_module.float64,
        )
    except Exception:
        return False
    if vectors.ndim != 2 or vectors.shape[0] != len(indices):
        return False
    threshold_squared = threshold * threshold
    total = len(indices)
    for start in range(0, total, block_size):
        end = min(total, start + block_size)
        right_vectors = vectors[start:]
        distances = vectors[start:end] @ right_vectors.T
        distances *= -2.0
        distances += 2.0
        np_module.maximum(distances, 0.0, out=distances)
        for local_row in range(end - start):
            distances[local_row, :local_row + 1] = np_module.inf
        distances[distances > threshold_squared + 1e-12] = np_module.inf
        selected = stable_numpy_top_indices(distances, limit, np_module)
        width = int(distances.shape[1])
        for flat_index in selected:
            local_i, local_j = divmod(int(flat_index), width)
            left_local_index = start + local_i
            right_local_index = start + local_j
            left_index = indices[left_local_index]
            right_index = indices[right_local_index]
            distance = vector_distance(
                records[left_index]["_embedding_vec"],
                records[right_index]["_embedding_vec"],
            )
            if distance <= threshold + 1e-12:
                offer_face_merge_pair(heap, left_index, right_index, distance, limit)
    return True


def top_face_merge_pairs(
    records: list[dict],
    threshold: float = 0.95,
    limit: int = 300,
    block_size: int | None = None,
) -> list[tuple[float, dict, dict]]:
    if limit <= 0 or len(records) < 2:
        return []
    if block_size is None:
        try:
            block_size = int(os.environ.get("FACE_MERGE_BLOCK_SIZE", "256") or 256)
        except ValueError:
            block_size = 256
    block_size = max(16, min(2048, int(block_size)))
    spaces: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for index, record in enumerate(records):
        spaces[record["_embedding_space_key"]].append(index)
    try:
        import numpy as np
    except Exception:
        np = None
    heap: list[tuple] = []
    for indices in spaces.values():
        if len(indices) < 2:
            continue
        used_numpy = bool(np) and numpy_face_merge_pairs(
            records,
            indices,
            threshold,
            limit,
            block_size,
            heap,
            np,
        )
        if not used_numpy:
            scalar_face_merge_pairs(records, indices, threshold, limit, block_size, heap)
    pairs = [
        (item[3], records[item[4]], records[item[5]])
        for item in heap
    ]
    pairs.sort(key=lambda item: (item[0], item[1]["_group"], item[2]["_group"]))
    return pairs


def write_face_merge_suggestions(config: Config, limit: int = 300) -> None:
    groups_path = config.manifests / "face_groups.csv"
    if not groups_path.exists():
        return
    group_members: dict[str, list[dict]] = defaultdict(list)
    for row in dict_rows_from_csv(groups_path):
        group = row.get("face_group", "")
        if group:
            group_members[group].append(row)
    representatives = {}
    for group, members in group_members.items():
        representatives[group] = max(members, key=face_area)

    face_index: dict[tuple[str, str, str], dict | None] = {}
    faces_by_media_frame: dict[tuple[str, str], dict[tuple[str, str], dict | None]] = defaultdict(dict)
    index_path = config.manifests / "face_index.csv"
    if index_path.exists():
        for row in dict_rows_from_csv(index_path):
            embedding = face_embedding_from_row(row)
            if embedding is None:
                continue
            embedding_hash = face_embedding_hash(embedding)
            record = {
                **row,
                "_embedding_vec": embedding,
                "_embedding_hash": embedding_hash,
                "_embedding_space_key": face_embedding_space_key(row, len(embedding)),
            }
            media_frame = (row.get("media_path", ""), row.get("frame_path", ""))
            bbox = canonical_face_bbox(row.get("bbox"))
            identity = face_identity_token(row, embedding_hash)
            bucket = faces_by_media_frame[media_frame]
            if identity not in bucket:
                bucket[identity] = record
            else:
                existing = bucket[identity]
                if existing and (
                    existing["_embedding_hash"] != embedding_hash
                    or existing["_embedding_space_key"] != record["_embedding_space_key"]
                ):
                    bucket[identity] = None
            if bbox:
                exact_key = (media_frame[0], media_frame[1], bbox)
                if exact_key not in face_index:
                    face_index[exact_key] = record
                else:
                    existing = face_index[exact_key]
                    if existing and (
                        existing["_embedding_hash"] != embedding_hash
                        or existing["_embedding_space_key"] != record["_embedding_space_key"]
                    ):
                        face_index[exact_key] = None

    def representative_index(row: dict) -> dict | None:
        media_frame = (row.get("media_path", ""), row.get("frame_path", ""))
        bbox = canonical_face_bbox(row.get("bbox"))
        if bbox:
            exact_key = (media_frame[0], media_frame[1], bbox)
            if exact_key in face_index:
                return face_index[exact_key]
        candidates = [
            candidate
            for candidate in faces_by_media_frame.get(media_frame, {}).values()
            if candidate is not None
        ]
        return candidates[0] if len(candidates) == 1 else None

    records = []
    keys = sorted(representatives)
    for group in keys:
        group_row = representatives[group]
        index_row = representative_index(group_row)
        if not index_row:
            continue
        records.append({
            "_group": group,
            "_group_row": group_row,
            "_embedding_vec": index_row["_embedding_vec"],
            "_embedding_space_key": index_row["_embedding_space_key"],
        })
    rows = []
    for distance, left_record, right_record in top_face_merge_pairs(records, threshold=0.95, limit=limit):
        left_row = left_record["_group_row"]
        right_row = right_record["_group_row"]
        rows.append({
            "left_group": left_record["_group"],
            "right_group": right_record["_group"],
            "distance": f"{distance:.6f}",
            "left_media": left_row.get("media_path", ""),
            "right_media": right_row.get("media_path", ""),
            "left_frame": left_row.get("frame_path", ""),
            "right_frame": right_row.get("frame_path", ""),
        })
    out = config.manifests / "face_merge_suggestions.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        fields = ["left_group", "right_group", "distance", "left_media", "right_media", "left_frame", "right_frame"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def apply_vision_labels(config: Config, min_score: float, apply: bool) -> None:
    path = config.manifests / "vision_labels.csv"
    if not path.exists():
        raise SystemExit("vision_labels.csv not found. Run vision-scan first.")
    rows = []
    moved = 0
    for row in dict_rows_from_csv(path):
        category = row.get("category", "")
        try:
            score = float(row.get("score") or 0)
        except Exception:
            score = 0.0
        if not category or score < min_score:
            continue
        src = config.library_root / row.get("media_path", "")
        if not src.exists() or (config.review / "UnknownActor") not in src.parents:
            continue
        kind = "Videos" if src.suffix.lower() in VIDEO_EXT else "Photos"
        dest = unique_destination(config.review / "Keywords" / category / kind / src.name)
        rows.append({
            "action": "move",
            "category": category,
            "score": f"{score:.6f}",
            "source": rel(config.library_root, src),
            "destination": rel(config.library_root, dest),
            "representative_frame": row.get("representative_frame", ""),
        })
        if apply:
            config.move(src, dest)
            moved += 1
    out = config.manifests / "vision_move_plan.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        fields = ["action", "category", "score", "source", "destination", "representative_frame"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"vision_move_plan {len(rows)} rows apply={apply} moved={moved}")
    if moved:
        clean_empty_dirs(config)
        refresh_state(config)


def dedupe_organized(config: Config, apply: bool) -> None:
    candidates = defaultdict(list)
    for path in all_organized_media_files(config):
        try:
            stat = path.stat()
        except Exception:
            continue
        normalized_name = re.sub(r"_[0-9a-fA-F]{8}(_\d{3})?(\.[^.]+)$", r"_HASH\2", path.name.lower())
        candidates[(normalized_name, stat.st_size)].append(path)
    rows = []
    moved = 0
    for (_name, _size), members in candidates.items():
        if len(members) < 2:
            continue
        by_md5 = defaultdict(list)
        for path in members:
            by_md5[md5_hash(path)].append(path)
        for digest, dupes in by_md5.items():
            if len(dupes) < 2 or digest.startswith("ERR_"):
                continue
            keep = sorted(dupes, key=lambda p: str(p))[0]
            for duplicate in sorted(dupes, key=lambda p: str(p))[1:]:
                kind = "Videos" if duplicate.suffix.lower() in VIDEO_EXT else "Photos"
                dest = unique_destination(config.review / "Duplicates" / "Exact" / kind / duplicate.name)
                rows.append({
                    "action": "move",
                    "keep": rel(config.library_root, keep),
                    "duplicate": rel(config.library_root, duplicate),
                    "destination": rel(config.library_root, dest),
                    "md5": digest,
                    "size_bytes": str(duplicate.stat().st_size),
                })
                if apply:
                    config.move(duplicate, dest)
                    moved += 1
    out = config.manifests / "organized_duplicates.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        fields = ["action", "keep", "duplicate", "destination", "md5", "size_bytes"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"organized_duplicates {len(rows)} rows apply={apply} moved={moved}")
    if moved:
        clean_empty_dirs(config)
        refresh_state(config)


def organize_review(config: Config) -> None:
    non_media = 0
    needs = config.review / "NeedsManualCheck"
    if needs.exists():
        for path in sorted([p for p in needs.rglob("*") if p.is_file()]):
            if path.suffix.lower() not in VIDEO_EXT | PHOTO_EXT:
                dest = unique_destination(config.review / "NonMedia" / path.name)
                config.move(path, dest)
                non_media += 1
    classify_keywords(config)
    dedupe_organized(config, apply=True)
    clean_empty_dirs(config)
    refresh_state(config)
    print(f"non_media_moved {non_media}")


def normalize_organized(config: Config) -> None:
    actors_root = config.library_root / "Actors"
    moved_to_unknown = 0
    flattened = 0
    if not actors_root.exists():
        print("Actors directory does not exist")
        return

    for actor_dir in sorted([p for p in actors_root.iterdir() if p.is_dir()]):
        actor_name = actor_dir.name
        invalid_actor = is_ad_or_description(actor_name) or looks_like_random_or_batch_name(actor_name)
        for media_dir_name, unknown_kind in [("Photos", "Photo"), ("Videos", "Video")]:
            media_dir = actor_dir / media_dir_name
            if not media_dir.exists():
                continue
            for file_path in sorted([p for p in media_dir.rglob("*") if p.is_file()]):
                if invalid_actor:
                    ym = date_from_media_filename(file_path)
                    dest = config.review / "UnknownActor" / unknown_kind / ym / file_path.name
                    dest = unique_destination(dest)
                    config.move(file_path, dest)
                    moved_to_unknown += 1
                else:
                    dest = media_dir / file_path.name
                    if file_path.parent == media_dir:
                        continue
                    dest = unique_destination(dest)
                    config.move(file_path, dest)
                    flattened += 1
    clean_empty_dirs(config)
    print(f"moved_to_unknown {moved_to_unknown}")
    print(f"flattened_actor_files {flattened}")
    if moved_to_unknown or flattened:
        refresh_state(config)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Organize Telegram-downloaded media into manifests, actor folders, review folders, and duplicate staging.")
    parser.add_argument("--root", default=os.environ.get("TG_MEDIA_ROOT", DEFAULT_ROOT))
    parser.add_argument("--output-root", default=os.environ.get("TG_MEDIA_OUTPUT_ROOT", ""))
    parser.add_argument("--source-dirs", default=os.environ.get("TG_MEDIA_SOURCE_DIRS", ""))
    sub = parser.add_subparsers(dest="command", required=True)

    scan_cmd = sub.add_parser("scan")
    scan_cmd.add_argument("--full-media-probe", action="store_true", help="Use ffprobe/PIL for duration and dimensions; slower.")

    apply_cmd = sub.add_parser("apply")
    apply_cmd.add_argument("--limit", type=int)
    apply_cmd.add_argument("--include-review", action="store_true", help="Also move NeedsManualCheck files. Defaults to false.")

    rollback_cmd = sub.add_parser("rollback")
    rollback_cmd.add_argument("--limit", type=int)
    rollback_cmd.add_argument("--batch")
    sub.add_parser("recover-moves")

    frames_cmd = sub.add_parser("extract-frames")
    frames_cmd.add_argument("--limit", type=int)
    frames_cmd.add_argument("--frames", type=int, default=3)
    frames_cmd.add_argument("--workers", type=int, default=int(os.environ.get("FRAME_WORKERS", "1")))
    frames_cmd.add_argument("--checkpoint-every", type=int, default=int(os.environ.get("FRAME_CHECKPOINT_EVERY", "100")))
    frames_cmd.add_argument("--retry-failed", action="store_true", help="Reserved for retrying rows listed in frame_errors.csv.")

    face_scan_cmd = sub.add_parser("face-scan")
    face_scan_cmd.add_argument("--limit", type=int)

    vision_scan_cmd = sub.add_parser("vision-scan")
    vision_scan_cmd.add_argument("--limit", type=int)

    face_cluster_cmd = sub.add_parser("face-cluster")
    face_cluster_cmd.add_argument("--preserve-names", action="store_true")
    face_cluster_cmd.add_argument("--threshold", type=float, default=0.80)

    face_apply_cmd = sub.add_parser("apply-face-groups")
    face_apply_cmd.add_argument("--apply", action="store_true", help="Actually move files. Defaults to dry-run face_move_plan.csv only.")

    vision_apply_cmd = sub.add_parser("apply-vision-labels")
    vision_apply_cmd.add_argument("--min-score", type=float, default=0.36)
    vision_apply_cmd.add_argument("--apply", action="store_true", help="Actually move Unknown/NeedsManualCheck files by vision label. Defaults to dry-run.")

    dedupe_cmd = sub.add_parser("dedupe-organized")
    dedupe_cmd.add_argument("--apply", action="store_true", help="Move exact duplicate organized media to _REVIEW/Duplicates/Exact.")

    name_cmd = sub.add_parser("name-face-group")
    name_cmd.add_argument("face_group")
    name_cmd.add_argument("actor_name")
    merge_cmd = sub.add_parser("merge-face-groups")
    merge_cmd.add_argument("source_group")
    merge_cmd.add_argument("target_group")
    merge_named_cmd = sub.add_parser("merge-named-face-groups")
    merge_named_cmd.add_argument("actor_name", nargs="?")
    rename_actor_cmd = sub.add_parser("rename-actor")
    rename_actor_cmd.add_argument("old_actor")
    rename_actor_cmd.add_argument("new_actor")
    exclude_actor_cmd = sub.add_parser("exclude-actor")
    exclude_actor_cmd.add_argument("actor_name")

    analyze_cmd = sub.add_parser("analyze-filenames")
    analyze_cmd.add_argument("--min-count", type=int, default=5)

    sub.add_parser("face-setup")
    sub.add_parser("face-cluster-report")
    sub.add_parser("clean-empty-dirs")
    sub.add_parser("normalize-organized")
    sub.add_parser("classify-keywords")
    sub.add_parser("organize-review")
    sub.add_parser("refresh-state")
    sub.add_parser("sync-authors")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_root = Path(args.output_root) if args.output_root else None
    source_dirs = [item.strip() for item in args.source_dirs.split(",") if item.strip()] if args.source_dirs else None
    config = Config(root=Path(args.root), output_root=output_root, source_dirs=source_dirs, fast=not getattr(args, "full_media_probe", False))
    if config.root.is_dir():
        config.root = config.root.resolve()
    if config.output_root:
        config.output_root = config.output_root.resolve()
    if not config.root.is_dir() or not config.library_root.is_dir():
        raise OSError("Source or output directory unavailable")
    if args.command in {"scan","apply", "classify-keywords", "normalize-organized", "organize-review", "rollback",
                        "rename-actor", "exclude-actor", "recover-moves"} or getattr(args, "apply", False):
        with operations.writer(config.library_root):
            print(f"batch={config.batch}", flush=True)
            dispatch(config, args)
    else:
        dispatch(config, args)


def dispatch(config, args):
    if args.command == "scan":
        scan(config)
    elif args.command == "apply":
        apply_plan(config, args.limit, args.include_review)
    elif args.command == "rollback":
        if args.batch:
            print("reversed", operations.undo(config.library_root, args.batch, source_root=config.root, limit=args.limit))
        elif args.limit and args.limit > 0:
            rollback(config, args.limit)
        else:
            raise ValueError("Specify --batch or a positive --limit")
    elif args.command == "recover-moves":
        print("reconciled", operations.reconcile(config.library_root, source_root=config.root))
    elif args.command == "clean-empty-dirs":
        clean_empty_dirs(config)
    elif args.command == "normalize-organized":
        normalize_organized(config)
    elif args.command == "classify-keywords":
        classify_keywords(config)
    elif args.command == "refresh-state":
        refresh_state(config)
    elif args.command == "extract-frames":
        extract_frames(config, args.limit, args.frames, args.workers, args.checkpoint_every, args.retry_failed)
    elif args.command == "face-setup":
        face_setup()
    elif args.command == "face-scan":
        face_scan(config, args.limit)
    elif args.command == "vision-scan":
        vision_scan(config, args.limit)
    elif args.command == "face-cluster":
        face_cluster(config, args.threshold, preserve_names=args.preserve_names)
    elif args.command == "face-cluster-report":
        face_cluster_report(config)
    elif args.command == "apply-face-groups":
        write_face_move_plan(config, args.apply)
    elif args.command == "apply-vision-labels":
        apply_vision_labels(config, args.min_score, args.apply)
    elif args.command == "dedupe-organized":
        dedupe_organized(config, args.apply)
    elif args.command == "name-face-group":
        name_face_group(config, args.face_group, args.actor_name)
    elif args.command == "merge-face-groups":
        merge_face_groups(config, args.source_group, args.target_group)
    elif args.command == "merge-named-face-groups":
        merge_named_face_groups(config, args.actor_name)
    elif args.command == "rename-actor":
        rename_actor(config, args.old_actor, args.new_actor)
    elif args.command == "exclude-actor":
        exclude_actor(config, args.actor_name)
    elif args.command == "sync-authors":
        sync_authors(config)
    elif args.command == "analyze-filenames":
        analyze_filenames(config, args.min_count)
    elif args.command == "organize-review":
        organize_review(config)


if __name__ == "__main__":
    main()
