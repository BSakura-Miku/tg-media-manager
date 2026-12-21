from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Callable

DEFAULT_VISION_PROMPTS_PATH = Path(__file__).resolve().parents[1] / "config" / "vision_prompts.yaml"

_MULTILINGUAL_MODEL_MARKERS = (
    "xlm-roberta",
    "xlm_roberta",
    "siglip2",
    "siglip-2",
    "mclip",
    "cn-clip",
    "cn_clip",
    "multilingual",
)
_ENTRY_EMBED_LOCK = threading.Lock()
_ENTRY_EMBED_CACHE: dict[str, list[tuple[list[float], str]]] = {}


def is_multilingual_openclip_model(model_name: str) -> bool:
    low = (model_name or "").strip().lower()
    return any(marker in low for marker in _MULTILINGUAL_MODEL_MARKERS)

_FALLBACK_ENTRIES: list[dict] = [
    {
        "dimension": "color_palette",
        "tag": "白色穿搭",
        "keywords": ["白色", "白衣", "白裙", "白色衣服", "穿着白色"],
        "prompts": ["woman wearing white clothing", "white outfit", "white dress", "white shirt"],
    },
    {
        "dimension": "color_palette",
        "tag": "黑色穿搭",
        "keywords": ["黑色", "黑衣", "黑裙", "黑色衣服", "穿着黑色"],
        "prompts": ["woman wearing black clothing", "black outfit", "black dress"],
    },
    {
        "dimension": "legwear_footwear",
        "tag": "堆堆袜",
        "keywords": ["堆堆袜", "泡泡袜", "宽松长袜", "褶皱袜"],
        "prompts": ["loose socks", "white slouch socks", "Japanese schoolgirl loose socks", "scrunched crew socks"],
    },
    {
        "dimension": "legwear_footwear",
        "tag": "白丝",
        "keywords": ["白丝", "白色丝袜", "白色连裤袜"],
        "prompts": ["white stockings", "white pantyhose", "sheer white tights"],
    },
    {
        "dimension": "legwear_footwear",
        "tag": "黑丝",
        "keywords": ["黑丝", "黑色丝袜", "黑色连裤袜"],
        "prompts": ["black stockings", "black pantyhose", "sheer black tights"],
    },
    {
        "dimension": "clothing_style",
        "tag": "JK学生",
        "keywords": ["jk", "学生", "校服", "学妹"],
        "prompts": ["Japanese school uniform", "JK style uniform", "pleated skirt student outfit"],
    },
    {
        "dimension": "scene_environment",
        "tag": "室内卧室",
        "keywords": ["卧室", "床上", "房间"],
        "prompts": ["indoor bedroom scene", "bed with pillows", "cozy room interior"],
    },
    {
        "dimension": "scene_environment",
        "tag": "户外露出",
        "keywords": ["户外", "室外", "露出", "街拍"],
        "prompts": ["outdoor street scene", "public outdoor photo"],
    },
]

# Ordered longest-first at lookup time so specific phrases win over single characters.
_CHINESE_VISUAL_PHRASES: list[tuple[str, str]] = [
    ("穿着堆堆袜", "wearing loose socks, white slouch socks, scrunched crew socks"),
    ("堆堆袜", "loose socks, white slouch socks, scrunched crew socks"),
    ("泡泡袜", "Japanese loose socks, white slouch socks"),
    ("宽松长袜", "loose slouch socks"),
    ("穿着白色", "wearing white clothing, white outfit, white dress"),
    ("穿白色", "wearing white clothing, white outfit"),
    ("白衣服", "white shirt, white outfit"),
    ("白色衣服", "white clothing, white outfit"),
    ("白色穿搭", "white outfit, white clothing"),
    ("白色", "white"),
    ("白衣", "white clothing, white shirt"),
    ("白裙", "white dress, white skirt"),
    ("穿着黑色", "wearing black clothing, black outfit, black dress"),
    ("穿黑色", "wearing black clothing, black outfit"),
    ("黑色", "black"),
    ("黑衣", "black clothing, black outfit"),
    ("黑裙", "black dress"),
    ("穿着粉色", "wearing pink clothing, pink outfit"),
    ("粉色", "pink"),
    ("红色", "red"),
    ("蓝色", "blue"),
    ("绿色", "green"),
    ("紫色", "purple"),
    ("黄色", "yellow"),
    ("浅色", "light pastel"),
    ("深色", "dark"),
    ("女性", "woman"),
    ("女人", "woman"),
    ("女生", "woman"),
    ("女孩", "young woman"),
    ("小姐姐", "young woman"),
    ("少女", "young woman"),
    ("穿着", "wearing"),
    ("身穿", "wearing"),
    ("戴着", "wearing"),
    ("白丝", "white stockings, white pantyhose"),
    ("黑丝", "black stockings, black pantyhose"),
    ("肉丝", "nude sheer pantyhose"),
    ("灰丝", "grey stockings, grey tights"),
    ("过膝袜", "thigh high socks, over the knee socks"),
    ("长筒袜", "long thigh high socks"),
    ("短袜", "ankle socks, crew socks"),
    ("中筒袜", "crew socks, calf socks"),
    ("渔网袜", "fishnet stockings"),
    ("丝袜", "stockings, pantyhose"),
    ("裸足", "bare feet"),
    ("光脚", "bare feet"),
    ("赤脚", "bare feet"),
    ("高跟鞋", "high heels"),
    ("运动鞋", "sneakers"),
    ("帆布鞋", "canvas shoes"),
    ("小白鞋", "white sneakers"),
    ("水手服", "Japanese sailor uniform"),
    ("校服", "school uniform"),
    ("制服", "uniform"),
    ("女仆装", "maid costume"),
    ("女仆", "maid outfit"),
    ("洛丽塔", "lolita dress"),
    ("汉服", "Chinese hanfu"),
    ("旗袍", "Chinese cheongsam, qipao"),
    ("连衣裙", "dress"),
    ("百褶裙", "pleated skirt"),
    ("格子裙", "plaid skirt"),
    ("短裙", "mini skirt"),
    ("长裙", "long dress"),
    ("白衬衫", "white collared shirt"),
    ("衬衫", "button-up shirt"),
    ("毛衣", "knit sweater"),
    ("卫衣", "hoodie"),
    ("泳装", "swimsuit"),
    ("泳衣", "swimsuit"),
    ("死库水", "school swimsuit"),
    ("睡衣", "pajamas"),
    ("瑜伽服", "yoga activewear"),
    ("双马尾", "twintails hairstyle"),
    ("马尾", "ponytail"),
    ("长发", "long hair"),
    ("短发", "short hair"),
    ("眼镜", "glasses"),
    ("猫耳", "cat ears headband"),
    ("兔耳", "bunny ears headband"),
    ("项圈", "choker collar"),
    ("颈环", "choker necklace"),
    ("镜前自拍", "mirror selfie"),
    ("对镜自拍", "mirror selfie"),
    ("自拍", "selfie"),
    ("露脸", "visible face portrait"),
    ("全身", "full body shot"),
    ("半身", "half body portrait"),
    ("特写", "close up shot"),
    ("背影", "back view from behind"),
    ("卧室", "bedroom"),
    ("客厅", "living room"),
    ("沙发", "sofa"),
    ("浴室", "bathroom"),
    ("教室", "classroom"),
    ("酒店", "hotel room"),
    ("车内", "inside a car"),
    ("车里", "inside a car"),
    ("公园", "park"),
    ("海边", "beach"),
    ("泳池", "swimming pool"),
    ("街头", "street outdoor"),
    ("户外", "outdoor"),
    ("室外", "outdoor"),
    ("室内", "indoor"),
    ("夜景", "night city lights"),
    ("霓虹", "neon lights"),
    ("阳光", "sunlight"),
    ("自然光", "natural daylight"),
    ("暖光", "warm lighting"),
    ("暗光", "low light"),
    ("跳舞", "dancing"),
    ("穿搭", "outfit"),
]

_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_NOISE_WORDS_RE = re.compile(r"(?:帮我|请帮我|找一个|找一下|查找|搜索|我要找|想要|想看|一个|一位|一些|那种|这种|的视频|的图片|的照片|视频|图片|照片|素材|的)")


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def _parse_inline_list(raw: str) -> list[str]:
    inner = raw.strip()[1:-1].strip()
    if not inner:
        return []
    return [_strip_quotes(part) for part in inner.split(",") if _strip_quotes(part)]


def _parse_entries_yaml(text: str) -> list[dict]:
    entries: list[dict] = []
    current: dict | None = None
    in_entries = False
    active_list_key: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            if stripped == "entries:":
                in_entries = True
                active_list_key = None
                continue
            if stripped.startswith("version:"):
                continue
            in_entries = False
            active_list_key = None
            continue
        if not in_entries:
            continue
        if stripped.startswith("- ") and indent <= 4:
            if current and current.get("tag") and current.get("prompts"):
                entries.append(current)
            current = {"dimension": "general", "tag": "", "keywords": [], "prompts": []}
            active_list_key = None
            rest = stripped[2:].strip()
            if ":" in rest:
                key, value = rest.split(":", 1)
                key, value = key.strip(), value.strip()
                if key in {"keywords", "prompts"}:
                    if value.startswith("[") and value.endswith("]"):
                        current[key] = _parse_inline_list(value)
                    else:
                        active_list_key = key
                else:
                    current[key] = _strip_quotes(value)
            continue
        if current is None:
            continue
        if active_list_key and stripped.startswith("- "):
            item = _strip_quotes(stripped[2:])
            if item:
                current[active_list_key].append(item)
            continue
        if ":" in stripped:
            active_list_key = None
            key, value = stripped.split(":", 1)
            key, value = key.strip(), value.strip()
            if key in {"keywords", "prompts"}:
                if value.startswith("[") and value.endswith("]"):
                    current[key] = _parse_inline_list(value)
                else:
                    active_list_key = key
            else:
                current[key] = _strip_quotes(value)
    if current and current.get("tag") and current.get("prompts"):
        entries.append(current)
    return entries


def load_vision_prompts(path: Path | None = None) -> list[dict]:
    target = path or DEFAULT_VISION_PROMPTS_PATH
    if not target.exists():
        return [
            {
                "dimension": item["dimension"],
                "tag": item["tag"],
                "keywords": list(item["keywords"]),
                "prompts": list(item["prompts"]),
            }
            for item in _FALLBACK_ENTRIES
        ]
    try:
        parsed = _parse_entries_yaml(target.read_text(encoding="utf-8"))
        if parsed:
            return parsed
    except OSError:
        pass
    return [
        {
            "dimension": item["dimension"],
            "tag": item["tag"],
            "keywords": list(item["keywords"]),
            "prompts": list(item["prompts"]),
        }
        for item in _FALLBACK_ENTRIES
    ]


def load_legacy_vision_prompts(path: Path | None = None) -> list[tuple[str, list[str]]]:
    return [(str(item["tag"]), list(item["prompts"])) for item in load_vision_prompts(path)]


def visual_tag_aliases(path: Path | None = None) -> list[tuple[str, tuple[str, ...]]]:
    out: list[tuple[str, tuple[str, ...]]] = []
    for item in load_vision_prompts(path):
        tag = str(item.get("tag") or "").strip()
        if not tag:
            continue
        kws = [str(k).strip() for k in (item.get("keywords") or []) if str(k).strip()]
        if tag not in kws:
            kws.insert(0, tag)
        out.append((tag, tuple(dict.fromkeys(kws))))
    return out


def _semantic_match_unseen_cjk(
    remaining_text: str,
    semantic_fallback: Callable[[str], list[float]] | None = None,
    threshold: float = 0.62,
    top_k: int = 2,
) -> list[str]:
    text = (remaining_text or "").strip()
    if not text or not _CJK_RE.search(text):
        return []
    embed_fn = semantic_fallback
    if embed_fn is None:
        try:
            from .search import bge_text_vector

            embed_fn = bge_text_vector
        except Exception:
            return []
    try:
        query_vec = embed_fn(text)
    except Exception:
        return []
    if not query_vec:
        return []

    cache_key = "custom" if semantic_fallback is not None else "bge"
    cached_entries: list[tuple[list[float], str]] | None = None
    if cache_key == "bge":
        with _ENTRY_EMBED_LOCK:
            cached_entries = _ENTRY_EMBED_CACHE.get(cache_key)
    if not cached_entries:
        built: list[tuple[list[float], str]] = []
        for entry in load_vision_prompts():
            prompts = [str(p).strip() for p in entry.get("prompts") or [] if str(p).strip()]
            if not prompts:
                continue
            label_text = " ".join([str(entry.get("tag") or "").strip(), *(str(k).strip() for k in entry.get("keywords") or [])]).strip()
            if not label_text:
                continue
            try:
                vec = embed_fn(label_text)
            except Exception:
                continue
            if vec:
                built.append((vec, ", ".join(prompts[:2])))
        if not built:
            if cache_key == "bge":
                with _ENTRY_EMBED_LOCK:
                    _ENTRY_EMBED_CACHE.pop(cache_key, None)
            return []
        cached_entries = built
        if cache_key == "bge":
            with _ENTRY_EMBED_LOCK:
                _ENTRY_EMBED_CACHE[cache_key] = cached_entries

    from .vectors import cosine_similarity

    scored: list[tuple[float, str]] = []
    for vec, en_desc in cached_entries:
        if len(vec) != len(query_vec):
            continue
        score = cosine_similarity(query_vec, vec)
        if score >= threshold:
            scored.append((score, en_desc))
    scored.sort(key=lambda item: -item[0])
    return [en_desc for _, en_desc in scored[:top_k]]


def translate_visual_query_to_english(
    query: str,
    *,
    semantic_fallback: Callable[[str], list[float]] | None = None,
) -> str:
    """Translate Chinese visual descriptions into rich English OpenCLIP prompts."""
    text = (query or "").strip()
    if not text:
        return ""
    if not _CJK_RE.search(text):
        return text

    cleaned = _NOISE_WORDS_RE.sub(" ", text)
    matched_parts: list[str] = []
    remaining = cleaned.lower()

    # Build combined phrase table: YAML entries + curated phrase map, longest first.
    phrase_map: dict[str, str] = {}
    for entry in load_vision_prompts():
        prompts = [str(p).strip() for p in entry.get("prompts") or [] if str(p).strip()]
        if not prompts:
            continue
        joined = ", ".join(prompts[:3])
        tag = str(entry.get("tag") or "").strip().lower()
        if tag and tag not in phrase_map:
            phrase_map[tag] = joined
        for kw in entry.get("keywords") or []:
            key = str(kw).strip().lower()
            if key and key not in phrase_map:
                phrase_map[key] = joined
    for zh, en in _CHINESE_VISUAL_PHRASES:
        phrase_map[zh.lower()] = en

    for zh_phrase in sorted(phrase_map, key=len, reverse=True):
        if zh_phrase and zh_phrase in remaining:
            en_part = phrase_map[zh_phrase]
            if en_part not in matched_parts:
                matched_parts.append(en_part)
            remaining = remaining.replace(zh_phrase, " ")

    # Offline semantic fallback for arbitrary unseen Chinese terms via BGE vector similarity.
    leftover_cjk = " ".join(re.findall(r"[\u3040-\u30ff\u3400-\u9fff]+", remaining))
    if leftover_cjk:
        for fallback_en in _semantic_match_unseen_cjk(leftover_cjk, semantic_fallback=semantic_fallback):
            if fallback_en not in matched_parts:
                matched_parts.append(fallback_en)

    # Keep any ASCII tokens (e.g. "JK", "COS", "4K", "POV", "white")
    ascii_tokens = re.findall(r"[a-zA-Z0-9]+", remaining)
    for tok in ascii_tokens:
        if len(tok) >= 2 and tok not in {"4k", "1080", "1080p", "720", "720p"}:
            matched_parts.append(tok)

    if not matched_parts:
        return text

    deduped_clauses: list[str] = []
    seen: set[str] = set()
    for part in matched_parts:
        for clause in (p.strip() for p in part.split(",") if p.strip()):
            low = clause.lower()
            if low not in seen:
                seen.add(low)
                deduped_clauses.append(clause)
    return "a photo of " + ", ".join(deduped_clauses[:12])
