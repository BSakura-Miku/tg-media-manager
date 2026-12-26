from __future__ import annotations

import math
import os
import re
import threading
from collections import defaultdict
from pathlib import Path
from typing import Callable

from .catalog import apply_media_exclusions, media_query
from .db import connect, get_settings, init_db
from .similarity import dhash
from .subtitle_index import chunk_transcript_segments as chunk_transcript_segments, replace_chunks
from .sources import category_for_tag, output_root
from .vectors import (
    batch_cosine_scores,
    cosine_similarity,
    hash_bits_vector,
    hashed_text_vector,
    pack_vector,
    semantic_tokens,
)
from .vision import import_clip_embeddings
from .vision_taxonomy import is_multilingual_openclip_model, translate_visual_query_to_english

NL_NORMALIZE_REPLACEMENTS = {
    "漏出": "露出",
    "室外": "户外",
    "外边": "户外",
    "外面": "户外",
    "屋里": "室内",
    "房里": "室内",
    "宾馆": "酒店",
    "旅馆": "酒店",
    "光脚": "裸足",
    "赤脚": "裸足",
    "美脚": "美足",
    "jk服": "JK制服",
    "jk制服": "JK制服",
    "coser": "COS",
    "角色扮演": "COS",
    "对镜": "镜前自拍",
    "自摄": "自拍",
    "自录": "自拍",
    "口述": "口播",
}


NL_TAG_ALIASES = [
    (
        "JK学生",
        (
            "jk",
            "jk服",
            "jk制服",
            "学生",
            "学妹",
            "校服",
            "校园",
            "学校",
            "教室",
            "课堂",
            "课桌",
            "黑板",
            "同学",
            "百褶裙",
            "白衬衫",
        ),
    ),
    (
        "COS角色",
        (
            "cos",
            "cosplay",
            "coser",
            "角色",
            "扮演",
            "角色扮演",
            "假发",
            "二次元",
            "洛丽塔",
            "lolita",
            "原神",
            "碧蓝",
            "明日方舟",
            "猫娘",
            "兽耳",
            "巫女",
            "女仆",
            "兔女郎",
        ),
    ),
    (
        "自拍露脸",
        (
            "自拍",
            "自摄",
            "自录",
            "露脸",
            "正脸",
            "看镜头",
            "镜前",
            "镜子",
            "对镜",
            "手机拍",
            "第一视角",
            "主观",
            "pov",
        ),
    ),
    (
        "黑丝白丝",
        (
            "黑丝",
            "白丝",
            "灰丝",
            "肉丝",
            "丝袜",
            "裤袜",
            "连裤袜",
            "长筒袜",
            "过膝袜",
            "白袜",
            "黑袜",
            "白色长袜",
            "黑色长袜",
            "白色丝袜",
            "黑色丝袜",
        ),
    ),
    (
        "室内居家",
        (
            "室内",
            "屋里",
            "房里",
            "房间",
            "卧室",
            "床上",
            "沙发",
            "家里",
            "家中",
            "居家",
            "酒店",
            "宾馆",
            "浴室",
            "洗手间",
            "厕所",
            "厨房",
            "客厅",
            "教室",
            "房内",
            "室内拍",
        ),
    ),
    (
        "户外露出",
        (
            "户外",
            "室外",
            "外面",
            "外边",
            "外拍",
            "野外",
            "公园",
            "街拍",
            "街上",
            "车里",
            "车内",
            "地铁",
            "电梯",
            "楼道",
            "楼梯间",
            "公共",
            "公共场所",
            "露出",
            "漏出",
            "野拍",
        ),
    ),
    (
        "足交足控",
        (
            "足控",
            "脚",
            "脚丫",
            "脚趾",
            "脚底",
            "脚心",
            "脚掌",
            "足交",
            "裸足",
            "赤足",
            "赤脚",
            "光脚",
            "美足",
        ),
    ),
    (
        "水手服制服",
        (
            "水手服",
            "制服",
            "校服",
            "jk服",
            "jk制服",
            "衬衫",
            "领带",
            "领结",
            "百褶裙",
            "职业装",
            "护士",
            "女仆",
            "兔女郎",
        ),
    ),
    (
        "口交",
        (
            "口交",
            "吹箫",
            "口活",
            "含弄",
            "舔棒",
            "用嘴",
            "嘴巴服务",
            "嘴上服务",
            "嘴上功夫",
            "口部服务",
            "blowjob",
            "oral",
        ),
    ),
    ("手交", ("手交", "手活", "撸动", "打手枪", "handjob")),
    ("后入", ("后入", "背入", "后背体位", "doggy")),
    ("骑乘", ("骑乘", "女上位", "坐上去", "cowgirl")),
    ("内射中出", ("内射", "中出", "无套内射", "体内射精")),
    ("道具自慰", ("自慰", "自摸", "玩具", "跳蛋", "震动棒", "假阳具", "道具")),
    ("调教捆绑", ("调教", "捆绑", "束缚", "绑缚", "绳缚", "sm")),
    ("死库水泳装", ("死库水", "学校泳装", "竞泳", "泳装", "泳衣")),
    ("有人声", ("有声", "说话", "语音", "声音", "台词", "对白", "口播", "直播")),
    ("剧情对白", ("剧情", "对话", "对白", "台词", "聊天", "老师", "同学")),
    ("自拍口播", ("口播", "直播", "自述", "自拍视频")),
    ("低语耳语", ("低语", "耳语", "小声", "轻声", "气声", "悄悄话")),
    ("甜妹音", ("甜妹", "甜声", "甜美", "可爱声", "软萌")),
    ("成熟声线", ("御姐", "成熟", "姐姐音", "低沉", "成熟声线")),
]


SEARCH_TAG_EXPANSIONS = {
    "JK学生": ("JK学生", "学生制服", "校服", "水手服", "校园", "教室", "课桌", "百褶裙"),
    "COS角色": ("COS角色", "cosplay", "角色扮演", "假发", "二次元", "女仆", "兽耳"),
    "自拍露脸": ("自拍露脸", "正脸", "看镜头", "镜前自拍", "手机拍", "第一视角"),
    "黑丝白丝": ("黑丝白丝", "丝袜", "裤袜", "白袜", "黑袜", "过膝袜"),
    "室内居家": ("室内居家", "房间", "卧室", "床上", "沙发", "酒店", "浴室", "教室"),
    "户外露出": ("户外露出", "户外", "室外", "外拍", "街拍", "公园", "公共场景", "露出"),
    "足交足控": ("足交足控", "裸足", "光脚", "美足", "脚底", "脚趾", "足部特写"),
    "水手服制服": ("水手服制服", "制服", "校服", "JK制服", "衬衫", "领带", "职业装"),
    "口交": ("口交", "吹箫", "口活", "含弄", "舔棒", "口部服务", "blowjob", "oral"),
    "手交": ("手交", "手活", "撸动", "手部刺激", "handjob"),
    "后入": ("后入", "背入", "后背体位", "doggy"),
    "骑乘": ("骑乘", "女上位", "坐姿", "cowgirl"),
    "内射中出": ("内射中出", "内射", "中出", "无套内射", "体内射精"),
    "道具自慰": ("道具自慰", "自慰", "自摸", "玩具", "跳蛋", "震动棒", "假阳具"),
    "调教捆绑": ("调教捆绑", "调教", "捆绑", "束缚", "绑缚", "绳缚"),
    "死库水泳装": ("死库水泳装", "死库水", "学校泳装", "竞泳", "泳装", "泳衣"),
    "有人声": ("有人声", "说话", "语音", "台词", "对白", "声音"),
    "剧情对白": ("剧情对白", "剧情", "对话", "台词", "对白"),
    "自拍口播": ("自拍口播", "口播", "直播", "自述", "自拍视频"),
    "低语耳语": ("低语耳语", "低语", "耳语", "小声", "轻声"),
    "甜妹音": ("甜妹音", "甜美声线", "软萌声线", "可爱声线"),
    "成熟声线": ("成熟声线", "御姐声线", "姐姐音", "低沉声线"),
    "堆堆袜": ("堆堆袜", "泡泡袜", "宽松长袜", "褶皱袜", "leg warmers", "slouch socks"),
    "白色穿搭": ("白色穿搭", "白色衣服", "白衣", "白裙", "白色", "white outfit"),
    "黑色穿搭": ("黑色穿搭", "黑色衣服", "黑衣", "黑裙", "黑色", "black outfit"),
    "粉色穿搭": ("粉色穿搭", "粉衣", "粉裙", "粉色", "pink outfit"),
    "白丝": ("白丝", "白色丝袜", "白色连裤袜", "white stockings"),
    "黑丝": ("黑丝", "黑色丝袜", "黑色连裤袜", "black stockings"),
    "过膝袜": ("过膝袜", "大腿袜", "长筒袜", "thigh high socks"),
    "双马尾": ("双马尾", "扎双马尾", "twintails"),
    "眼镜": ("眼镜", "戴眼镜", "glasses"),
    "女仆装": ("女仆装", "女仆", "maid"),
    "连衣裙": ("连衣裙", "短裙", "长裙", "dress"),
    "百褶裙": ("百褶裙", "格子裙", "pleated skirt"),
    "镜前自拍": ("镜前自拍", "对镜自拍", "镜子自拍", "mirror selfie"),
    "全身穿搭": ("全身穿搭", "全身", "全身照", "ootd", "full body"),
}


_INTENT_ONTOLOGY_LOCK = threading.Lock()
_INTENT_ONTOLOGY_VECTORS: dict[str, list[float]] = {}


NL_QUERY_EXPANSIONS = {
    "telegram": ("tg", "电报", "telegram"),
    "twitter": ("推特", "twitter", "x.com", "x平台"),
    "douyin": ("抖音", "douyin", "短视频"),
    "onlyfans": ("onlyfans", "only fans"),
    "4K": ("4k", "2160p", "超清", "高码率"),
    "1080P": ("1080p", "fhd", "高清"),
    "720P": ("720p", "hd"),
}


def normalize_nl_search_text(text: str) -> str:
    normalized = text or ""
    for source, target in NL_NORMALIZE_REPLACEMENTS.items():
        normalized = normalized.replace(source, target)
    return normalized


def _unique_ordered(items: list[str] | tuple[str, ...]) -> list[str]:
    return [item for item in dict.fromkeys(str(item).strip() for item in items if str(item).strip())]


def _alias_negative_context(haystack: str, alias: str) -> bool:
    alias_lower = alias.lower()
    start = haystack.find(alias_lower)
    while start >= 0:
        prefix = haystack[max(0, start - 3) : start]
        if re.search(r"(不要|别|排除|去掉|不想要|不包含|不要有|不要看|过滤)", prefix):
            return True
        start = haystack.find(alias_lower, start + len(alias_lower))
    return False


def _alias_negative_context_any(alias: str, *texts: str) -> bool:
    return any(_alias_negative_context(text, alias) for text in texts if text)


def intent_tag_terms(tag: str) -> list[str]:
    terms = [tag]
    terms.extend(SEARCH_TAG_EXPANSIONS.get(tag, ()))
    for canonical, aliases in NL_TAG_ALIASES:
        if canonical == tag:
            terms.extend(aliases)
            break
    return _unique_ordered(terms)


def intent_tag_matches(tag: str, data: dict) -> bool:
    haystack = " ".join(
        str(data.get(key) or "")
        for key in (
            "tags",
            "filename",
            "original_name",
            "relative_path",
            "author",
            "person",
            "scene",
            "source",
            "text",
        )
    ).lower()
    return any(term.lower() in haystack for term in intent_tag_terms(tag))


def bge_intent_matches(text: str, excluded: set[str] | None = None) -> list[tuple[str, float]]:
    """Map colloquial queries to the local tag ontology with BGE embeddings."""
    query_vector = bge_text_vector(text)
    if not query_vector:
        return []
    excluded = excluded or set()
    threshold = float(os.environ.get("INTENT_BGE_THRESHOLD", "0.72"))
    ranked: list[tuple[str, float]] = []
    for canonical, _aliases in NL_TAG_ALIASES:
        if canonical in excluded:
            continue
        with _INTENT_ONTOLOGY_LOCK:
            prototype_vector = _INTENT_ONTOLOGY_VECTORS.get(canonical)
        if prototype_vector is None:
            prototype_text = f"{canonical} {' '.join(intent_tag_terms(canonical))}"
            prototype_vector = bge_text_vector(prototype_text)
            if prototype_vector:
                with _INTENT_ONTOLOGY_LOCK:
                    _INTENT_ONTOLOGY_VECTORS[canonical] = prototype_vector
        if not prototype_vector or len(prototype_vector) != len(query_vector):
            continue
        score = cosine_similarity(query_vector, prototype_vector)
        if score >= threshold:
            ranked.append((canonical, score))
    return sorted(ranked, key=lambda item: item[1], reverse=True)[:3]


def understand_search_query(query: str) -> dict:
    text = (query or "").strip()
    normalized_text = normalize_nl_search_text(text)
    haystack = f"{text.lower()} {normalized_text.lower()}"
    parsed = parse_natural_search(text)
    must: list[str] = []
    prefer: list[str] = []
    exclude: list[str] = []
    exclude_terms: list[str] = []
    semantic_terms: list[str] = [text, normalized_text]
    matched_aliases: list[dict] = []
    explicit_tags: list[str] = []

    for canonical, aliases in NL_TAG_ALIASES:
        positive_aliases = []
        negative_aliases = []
        for alias in aliases:
            alias_lower = alias.lower()
            if alias_lower not in haystack:
                continue
            if _alias_negative_context_any(alias, text.lower(), normalized_text.lower()):
                negative_aliases.append(alias)
            else:
                positive_aliases.append(alias)
        if negative_aliases and not positive_aliases:
            exclude.append(canonical)
            matched_aliases.append(
                {"tag": canonical, "aliases": _unique_ordered(negative_aliases), "polarity": "exclude"}
            )
            continue
        if negative_aliases:
            exclude_terms.extend(negative_aliases)
        if positive_aliases:
            prefer.append(canonical)
            explicit_tags.append(canonical)
            semantic_terms.extend(positive_aliases)
            semantic_terms.extend(SEARCH_TAG_EXPANSIONS.get(canonical, ()))
            matched_aliases.append(
                {"tag": canonical, "aliases": _unique_ordered(positive_aliases), "polarity": "prefer"}
            )

    strong_patterns = {
        "scene": r"(必须|一定要|只看|就要|限定).{0,8}(室内|户外|教室|酒店|卧室|公园|街拍)",
        "clothing": r"(必须|一定要|只看|就要|限定).{0,8}(制服|校服|水手服|黑丝|白丝|丝袜|cos|jk)",
        "media": r"(只看|就要|必须).{0,8}(视频|图片|照片)",
    }
    has_alternatives = bool(re.search(r"(?:或者|或是|任意|都可以|随便|\bor\b)", haystack))
    keyword_like_query = len(text) <= 48 and not re.search(r"(?:差不多|类似|相关|可能|大概|随便|推荐)", haystack)
    if any(re.search(pattern, haystack) for pattern in strong_patterns.values()):
        must.extend(prefer)
    elif len(_unique_ordered(explicit_tags)) >= 2 and keyword_like_query and not has_alternatives:
        # A short list such as "白丝 学生 口交" is conventionally an AND query.
        must.extend(explicit_tags)

    inferred_matches = bge_intent_matches(text, excluded=set(prefer) | set(exclude)) if text else []
    for canonical, score in inferred_matches:
        prefer.append(canonical)
        semantic_terms.extend(SEARCH_TAG_EXPANSIONS.get(canonical, ()))
        matched_aliases.append({"tag": canonical, "aliases": [], "polarity": "semantic", "score": round(score, 4)})

    if parsed.get("resolution"):
        semantic_terms.append(str(parsed["resolution"]))
    if parsed.get("has_subtitles"):
        semantic_terms.extend(["字幕", "转写", "台词", "对白"])
    if parsed.get("favorite"):
        semantic_terms.append("收藏")
    for label, aliases in NL_QUERY_EXPANSIONS.items():
        if any(alias.lower() in haystack for alias in aliases):
            semantic_terms.append(label)
            semantic_terms.extend(aliases)

    prefer = _unique_ordered(prefer)
    must = _unique_ordered(must)
    exclude = _unique_ordered(exclude)
    parsed["tag"] = ",".join(prefer)
    semantic_terms.extend(prefer)
    for tag in prefer:
        semantic_terms.extend(SEARCH_TAG_EXPANSIONS.get(tag, ()))
    parsed["semantic_query"] = " ".join(_unique_ordered(semantic_terms))
    parsed["explain"] = [item for item in parsed.get("explain", []) if not str(item).startswith("标签:")]
    if prefer:
        parsed["explain"].append("偏好标签: " + ",".join(prefer))
    if must:
        parsed["explain"].append("强意图: " + ",".join(must))
    if exclude:
        parsed["explain"].append("排除: " + ",".join(exclude))
    if exclude_terms:
        parsed["explain"].append("排除词: " + ",".join(_unique_ordered(exclude_terms)))

    categories = defaultdict(list)
    for tag in prefer:
        categories[category_for_tag(tag)].append(tag)
    confidence = 0.25
    confidence += min(0.45, len(prefer) * 0.09)
    confidence += 0.12 if parsed.get("media_type") != "all" else 0
    confidence += 0.08 if parsed.get("min_duration") or parsed.get("max_duration") else 0
    confidence += 0.06 if parsed.get("resolution") else 0
    confidence = min(0.95, confidence)
    return {
        "provider": "hybrid-intent-bge-v2" if inferred_matches else "local-ontology-v2",
        "query": text,
        "normalized_query": normalized_text,
        "confidence": round(confidence, 3),
        "parsed": parsed,
        "intent": {
            "must": must,
            "prefer": prefer,
            "exclude": exclude,
            "exclude_terms": _unique_ordered(exclude_terms),
            "categories": {key: _unique_ordered(value) for key, value in categories.items()},
            "semantic_terms": _unique_ordered(semantic_terms)[:80],
            "matched_aliases": matched_aliases,
        },
        "filters": {
            "media_type": parsed.get("media_type") or "all",
            "author": parsed.get("author") or "",
            "face_group": parsed.get("face_group") or "",
            "favorite": parsed.get("favorite") or "",
            "has_subtitles": parsed.get("has_subtitles") or "",
            "min_duration": parsed.get("min_duration"),
            "max_duration": parsed.get("max_duration"),
            "resolution": parsed.get("resolution") or "",
        },
    }


def parse_natural_search(query: str) -> dict:
    text = (query or "").strip()
    normalized_text = normalize_nl_search_text(text)
    lowered = text.lower()
    normalized_lowered = normalized_text.lower()
    haystack = normalized_lowered or lowered
    parsed = {
        "q": text,
        "semantic_query": text,
        "media_type": "all",
        "tag": "",
        "author": "",
        "face_group": "",
        "favorite": "",
        "has_subtitles": "",
        "min_duration": None,
        "max_duration": None,
        "resolution": "",
        "explain": [],
    }
    if re.search(r"(视频|影片|短片|片子|video|mp4|mov|mkv|webm)", haystack):
        parsed["media_type"] = "video"
        parsed["explain"].append("媒体类型: 视频")
    elif re.search(r"(图片|照片|图像|相片|图集|photo|image|jpg|jpeg|png|webp)", haystack):
        parsed["media_type"] = "photo"
        parsed["explain"].append("媒体类型: 图片")
    if re.search(r"(不要|不看|排除|非|未|没有|没)过?(收藏|标星)|unfavorite|not\s+fav", haystack):
        parsed["favorite"] = "false"
        parsed["explain"].append("排除收藏")
    elif re.search(r"(收藏|喜欢|标星|favorite|fav)", haystack):
        parsed["favorite"] = "true"
        parsed["explain"].append("只看收藏")
    if re.search(r"(不要|不看|排除|无|没有|没)(字幕|转写|台词|对白|语音|声音)|无声|静音", haystack):
        parsed["has_subtitles"] = "false"
        parsed["explain"].append("排除字幕/转写")
    elif re.search(r"(有字幕|有转写|字幕|台词|语音|对白|说话|有声)", haystack):
        parsed["has_subtitles"] = "true"
        parsed["explain"].append("需要字幕/转写")
    duration_min = re.search(
        r"(?:至少|不少于|大于|超过)?\s*(\d+(?:\.\d+)?)\s*(?:分钟|min|minutes?)(?:以上|起|\+)?", haystack
    )
    duration_max = re.search(
        r"(?:不超过|至多|小于)?\s*(\d+(?:\.\d+)?)\s*(?:分钟|min|minutes?)(?:以下|以内)?", haystack
    )
    min_signal = re.search(r"(?:至少|不少于|大于|超过)|(?:以上|起|\+)\b", haystack)
    max_signal = re.search(r"(?:不超过|至多|小于)|(?:以下|以内)", haystack)
    if duration_min and min_signal and not max_signal:
        parsed["min_duration"] = float(duration_min.group(1)) * 60
        parsed["explain"].append(f"时长 >= {duration_min.group(1)} 分钟")
    elif (
        min_signal
        and not max_signal
        and (value := re.search(r"(\d+(?:\.\d+)?)\s*(?:秒|secs?|seconds?)", haystack))
    ):
        parsed["min_duration"] = float(value.group(1))
        parsed["explain"].append(f"时长 >= {value.group(1)} 秒")
    if duration_max and max_signal:
        parsed["max_duration"] = float(duration_max.group(1)) * 60
        parsed["explain"].append(f"时长 <= {duration_max.group(1)} 分钟")
    elif max_signal and (value := re.search(r"(\d+(?:\.\d+)?)\s*(?:秒|secs?|seconds?)", haystack)):
        parsed["max_duration"] = float(value.group(1))
        parsed["explain"].append(f"时长 <= {value.group(1)} 秒")
    if re.search(r"4k|2160|超清", haystack):
        parsed["resolution"] = "4K"
        parsed["explain"].append("分辨率: 4K")
    elif re.search(r"1080|fhd|高清", haystack):
        parsed["resolution"] = "1080"
        parsed["explain"].append("分辨率: 1080")
    elif re.search(r"720|hd", haystack):
        parsed["resolution"] = "720"
        parsed["explain"].append("分辨率: 720")
    tags = []
    for canonical, aliases in NL_TAG_ALIASES:
        if any(alias.lower() in haystack for alias in aliases):
            tags.append(canonical)
    expansion_terms = []
    if tags:
        parsed["tag"] = ",".join(dict.fromkeys(tags))
        parsed["explain"].append("标签: " + parsed["tag"])
        for tag in dict.fromkeys(tags):
            expansion_terms.extend(SEARCH_TAG_EXPANSIONS.get(tag, ()))
    for label, aliases in NL_QUERY_EXPANSIONS.items():
        if any(alias.lower() in haystack for alias in aliases):
            expansion_terms.append(label)
            expansion_terms.extend(aliases)
    semantic_parts = [text, normalized_text, parsed["tag"], *tags, *expansion_terms]
    parsed["semantic_query"] = " ".join(part for part in dict.fromkeys(semantic_parts) if part).strip()
    author_match = re.search(
        r"(?:作者|人物|演员|creator|author)[:： ]+([\w\u3040-\u30ff\u3400-\u9fff.-]{2,40})", text, re.I
    )
    if author_match:
        parsed["author"] = author_match.group(1)
        parsed["explain"].append("作者/人物: " + parsed["author"])
    return parsed


def semantic_match_reasons(data: dict, query: str, score: float, kind: str) -> list[str]:
    reasons = []
    if kind == "clip_image":
        reasons.append(f"画面语义 {score:.2f}")
    elif score:
        reasons.append(f"{kind} {score:.2f}")
    tags = str(data.get("tags") or "")
    for token in semantic_tokens(query)[:8]:
        if token and token in tags.lower():
            reasons.append(f"标签命中: {token}")
            break
    filename = str(data.get("filename") or data.get("original_name") or "").lower()
    for token in semantic_tokens(query)[:8]:
        if token and token in filename:
            reasons.append(f"文件名命中: {token}")
            break
    if kind in {"subtitle", "bge_text", "text"} and data.get("kind") == "subtitle":
        reasons.append("字幕/转写相似")
    return reasons[:4]


def media_semantic_text(row: dict, tags: list[str], transcript: str = "", caption: str = "") -> str:
    parts = [
        row.get("filename") or "",
        row.get("original_name") or "",
        row.get("author") or "",
        row.get("person") or "",
        row.get("platform") or "",
        row.get("series") or "",
        row.get("scene") or "",
        row.get("quality") or "",
        row.get("resolution") or "",
        " ".join(tags),
        caption or "",
        transcript or "",
    ]
    return " ".join(part for part in parts if part)


def model_file_exists(model_id: str) -> bool:
    try:
        from .model_manager import MODEL_REGISTRY

        item = MODEL_REGISTRY.get(model_id) or {}
        relative = item.get("path")
        if not relative:
            return False
        return (Path(os.environ.get("MODEL_ROOT", "/models")) / str(relative)).exists()
    except Exception:
        return False


_SEMANTIC_BACKEND_LOCK = threading.Lock()
_BGE_BACKEND: dict | None = None
_BGE_BACKEND_KEY: tuple[str, str] | None = None
_OPENCLIP_TEXT_BACKEND: dict | None = None
_OPENCLIP_TEXT_BACKEND_KEY: tuple[str, str, str] | None = None


def _registry_model_path(model_id: str) -> Path | None:
    try:
        from .model_manager import MODEL_REGISTRY

        relative = (MODEL_REGISTRY.get(model_id) or {}).get("path")
        return Path(os.environ.get("MODEL_ROOT", "/models")) / str(relative) if relative else None
    except Exception:
        return None


def bge_asset_paths() -> tuple[Path | None, Path | None]:
    explicit_model = os.environ.get("BGE_MODEL_PATH", "").strip()
    registered = Path(explicit_model) if explicit_model else _registry_model_path("bge-small-text")
    if registered is None:
        return None, None
    model_path = registered
    asset_root = registered.parent
    if registered.suffix.lower() != ".onnx":
        asset_root = registered
        model_path = registered / "onnx" / "model_quantized.onnx"
        if not model_path.exists():
            model_path = registered / "model.onnx"
    explicit_tokenizer = os.environ.get("BGE_TOKENIZER_PATH", "").strip()
    tokenizer_path = Path(explicit_tokenizer) if explicit_tokenizer else asset_root / "tokenizer.json"
    if not tokenizer_path.exists() and model_path.parent.parent != model_path.parent:
        parent_candidate = model_path.parent.parent / "tokenizer.json"
        if parent_candidate.exists():
            tokenizer_path = parent_candidate
    return model_path, tokenizer_path


def _load_bge_backend() -> dict | None:
    global _BGE_BACKEND, _BGE_BACKEND_KEY
    model_path, tokenizer_path = bge_asset_paths()
    if model_path is None or tokenizer_path is None:
        return None
    key = (str(model_path), str(tokenizer_path))
    if _BGE_BACKEND is not None and _BGE_BACKEND_KEY == key:
        return _BGE_BACKEND
    if not model_path.is_file() or not tokenizer_path.is_file():
        return None
    with _SEMANTIC_BACKEND_LOCK:
        if _BGE_BACKEND is not None and _BGE_BACKEND_KEY == key:
            return _BGE_BACKEND
        try:
            import numpy as np  # type: ignore
            import onnxruntime as ort  # type: ignore
            from tokenizers import Tokenizer  # type: ignore

            available = ort.get_available_providers()
            providers = [
                name for name in ("OpenVINOExecutionProvider", "CPUExecutionProvider") if name in available
            ]
            session = ort.InferenceSession(str(model_path), providers=providers or available)
            tokenizer = Tokenizer.from_file(str(tokenizer_path))
            backend = {
                "session": session,
                "tokenizer": tokenizer,
                "numpy": np,
                "model": "bge-small-zh-v1.5-onnx",
                "max_length": max(8, int(os.environ.get("BGE_MAX_LENGTH", "512"))),
            }
            _BGE_BACKEND = backend
            _BGE_BACKEND_KEY = key
            return backend
        except Exception:
            return None


def bge_text_vector(text: str) -> list[float]:
    backend = _load_bge_backend()
    if backend is None or not text.strip():
        return []
    try:
        np = backend["numpy"]
        encoding = backend["tokenizer"].encode(text[:12000])
        max_length = int(backend["max_length"])
        ids = list(encoding.ids[:max_length])
        attention = list(encoding.attention_mask[:max_length])
        type_ids = list(encoding.type_ids[:max_length])
        if not ids:
            return []
        input_names = {item.name for item in backend["session"].get_inputs()}
        feed = {}
        if "input_ids" in input_names:
            feed["input_ids"] = np.asarray([ids], dtype=np.int64)
        if "attention_mask" in input_names:
            feed["attention_mask"] = np.asarray([attention], dtype=np.int64)
        if "token_type_ids" in input_names:
            feed["token_type_ids"] = np.asarray([type_ids], dtype=np.int64)
        outputs = backend["session"].run(None, feed)
        values = np.asarray(outputs[0], dtype=np.float32)
        if values.ndim == 3:
            # BGE v1.5 is trained and published with CLS pooling.
            values = values[:, 0, :]
        if values.ndim == 2:
            values = values[0]
        values = values.reshape(-1)
        norm = float(np.linalg.norm(values)) or 1.0
        return [float(value) for value in values / norm]
    except Exception:
        return []


def _parse_openclip_model_spec(expected_model: str) -> tuple[str, str]:
    raw = (expected_model or "").strip()
    if raw.startswith("openclip:"):
        parts = raw.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            return parts[1], parts[2]
    return "", ""


def _load_openclip_text_backend(model_override: str = "", pretrained_override: str = "") -> dict | None:
    global _OPENCLIP_TEXT_BACKEND, _OPENCLIP_TEXT_BACKEND_KEY
    settings = get_settings()
    model_name = model_override or settings.get("openclip_model") or os.environ.get("OPENCLIP_MODEL", "ViT-L-16-SigLIP2-256")
    pretrained = pretrained_override or settings.get("openclip_pretrained") or os.environ.get("OPENCLIP_PRETRAINED", "webli")
    device = os.environ.get("OPENCLIP_TEXT_DEVICE", "cpu")
    key = (model_name, pretrained, device)
    if _OPENCLIP_TEXT_BACKEND is not None and _OPENCLIP_TEXT_BACKEND_KEY == key:
        return _OPENCLIP_TEXT_BACKEND
    with _SEMANTIC_BACKEND_LOCK:
        if _OPENCLIP_TEXT_BACKEND is not None and _OPENCLIP_TEXT_BACKEND_KEY == key:
            return _OPENCLIP_TEXT_BACKEND
        try:
            import open_clip  # type: ignore
            import torch  # type: ignore

            model, _, _ = open_clip.create_model_and_transforms(model_name, pretrained=pretrained, device=device)
            model.eval()
            raw_scale = getattr(model, "logit_scale", None)
            raw_bias = getattr(model, "logit_bias", None)
            logit_scale: float | None = None
            logit_bias: float | None = None
            if raw_scale is not None:
                try:
                    logit_scale = float(math.exp(float(raw_scale.item())))
                except Exception:
                    logit_scale = None
            if raw_bias is not None:
                try:
                    logit_bias = float(raw_bias.item())
                except Exception:
                    logit_bias = None
            backend = {
                "torch": torch,
                "model_instance": model,
                "tokenizer": open_clip.get_tokenizer(model_name),
                "device": device,
                "model": f"openclip:{model_name}:{pretrained}",
                "logit_scale": logit_scale,
                "logit_bias": logit_bias,
            }
            _OPENCLIP_TEXT_BACKEND = backend
            _OPENCLIP_TEXT_BACKEND_KEY = key
            return backend
        except Exception:
            return None


def openclip_logit_params(expected_model: str = "") -> tuple[float | None, float | None]:
    model_override, pretrained_override = _parse_openclip_model_spec(expected_model)
    backend = _load_openclip_text_backend(model_override, pretrained_override) if model_override else _load_openclip_text_backend()
    if backend is None:
        return None, None
    if expected_model and backend.get("model") != expected_model:
        return None, None
    return backend.get("logit_scale"), backend.get("logit_bias")


def openclip_text_vectors_batch(texts: list[str], expected_model: str = "") -> list[list[float]]:
    model_override, pretrained_override = _parse_openclip_model_spec(expected_model)
    backend = _load_openclip_text_backend(model_override, pretrained_override) if model_override else _load_openclip_text_backend()
    if backend is None or not texts or (expected_model and expected_model != backend["model"]):
        return []
    try:
        torch = backend["torch"]
        tokens = backend["tokenizer"](texts).to(backend["device"])
        with torch.no_grad():
            features = backend["model_instance"].encode_text(tokens)
            features /= features.norm(dim=-1, keepdim=True)
        return [[float(v) for v in row] for row in features.detach().cpu().tolist()]
    except Exception:
        return []


def openclip_text_vector(text: str, expected_model: str = "", *, allow_external_translation: bool = True) -> tuple[list[float], str]:
    model, pretrained = _parse_openclip_model_spec(expected_model)
    backend = _load_openclip_text_backend(model, pretrained) if model else _load_openclip_text_backend()
    if backend is None or not text.strip():
        return [], ""
    try:
        model_label = str(backend["model"])
        if is_multilingual_openclip_model(model_label):
            prompt_text = text.strip()
        else:
            llm_prompt = ""
            if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text):
                from .vlm import translate_visual_query_with_llm

                if allow_external_translation and get_settings().get("vlm_translate_queries") == "true":
                    llm_prompt = translate_visual_query_with_llm(text)
            prompt_text = llm_prompt or translate_visual_query_to_english(text) or text
        torch = backend["torch"]
        tokens = backend["tokenizer"]([prompt_text]).to(backend["device"])
        with torch.no_grad():
            features = backend["model_instance"].encode_text(tokens)
            features /= features.norm(dim=-1, keepdim=True)
        return [float(value) for value in features[0].detach().cpu().tolist()], model_label
    except Exception:
        return [], ""


def text_embedding(text: str) -> tuple[list[float], str, str]:
    vector = bge_text_vector(text)
    if vector:
        backend = _load_bge_backend() or {}
        return vector, "bge_text", str(backend.get("model") or "bge-small-zh-v1.5-onnx")
    return hashed_text_vector(text), "text", "local-hash-128"


def embedding_kind_for_text() -> tuple[str, str]:
    backend = _load_bge_backend()
    if backend is not None:
        return "bge_text", str(backend.get("model") or "bge-small-zh-v1.5-onnx")
    return "text", "local-hash-128"


def semantic_query_vector(query: str, preferred_kind: str = "") -> tuple[list[float], str]:
    if preferred_kind in {"text", "subtitle", "tag"}:
        return hashed_text_vector(query), "local-hash-128"
    vector, _kind, model = text_embedding(query)
    return vector, model


def visual_signature_for_media(root: Path, row: dict, conn) -> str:
    path = Path(row.get("path") or "")
    if row.get("media_type") == "photo" and path.exists():
        return dhash(path)
    if row.get("media_type") == "video":
        frames = conn.execute(
            """
            SELECT representative_frame
            FROM media_timeline_segments
            WHERE media_id=? AND representative_frame != ''
            ORDER BY start_seconds
            LIMIT 3
            """,
            (row["id"],),
        ).fetchall()
        signatures = []
        for frame in frames:
            sig = dhash(root / frame["representative_frame"])
            if sig:
                signatures.append(sig)
        if signatures:
            return "".join(signatures)
    return ""


def clip_embedding_record_for_media(
    root: Path, row: dict, vision_embeddings: dict[str, dict]
) -> tuple[list[float], str]:
    candidates = [
        str(row.get("relative_path") or ""),
        str(row.get("path") or ""),
        str(Path(row.get("path") or "").relative_to(root))
        if str(row.get("path") or "").startswith(str(root))
        else "",
    ]
    for key in candidates:
        if not key:
            continue
        item = vision_embeddings.get(key) or vision_embeddings.get(key.replace("\\", "/"))
        if not item:
            continue
        vector = item.get("embedding")
        if isinstance(vector, list) and vector:
            try:
                values = [float(value) for value in vector]
            except (TypeError, ValueError):
                return [], ""
            norm = math.sqrt(sum(value * value for value in values)) or 1.0
            model_name = str(item.get("model") or os.environ.get("OPENCLIP_MODEL", "ViT-L-14"))
            pretrained = str(item.get("pretrained") or os.environ.get("OPENCLIP_PRETRAINED", "laion2b_s32b_b82k"))
            return [value / norm for value in values], f"openclip:{model_name}:{pretrained}"
    return [], ""


def clip_embedding_for_media(root: Path, row: dict, vision_embeddings: dict[str, dict]) -> list[float]:
    return clip_embedding_record_for_media(root, row, vision_embeddings)[0]


def _format_cue_mmss(seconds: float) -> str:
    total = max(0, int(round(float(seconds or 0))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def rebuild_semantic_index(
    root: Path | None = None,
    progress: Callable[[str, int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    limit: int | None = None,
    mode: str = "all",
) -> dict:
    init_db()
    root = root or output_root()
    processed = 0
    text_count = 0
    visual_count = 0
    clip_count = 0
    cancelled = False
    mode = mode if mode in {"all", "text", "vision"} else "all"
    text_kind, text_model = embedding_kind_for_text()
    clip_import = {"imported": 0, "skipped": 0}
    if mode in {"all", "vision"}:
        clip_import = import_clip_embeddings(
            root, progress=progress, cancel_check=cancel_check, limit=limit, only_missing=mode != "vision"
        )
        if clip_import.get("cancelled"):
            return {
                "ok": False,
                "cancelled": True,
                "processed": 0,
                "text": 0,
                "visual": 0,
                "clip": int(clip_import.get("imported") or 0),
                "mode": mode,
                "root": str(root),
            }
        clip_count = int(clip_import.get("imported") or 0)
    with connect() as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM media_items WHERE root=? AND missing_since IS NULL AND risk_state='normal' ORDER BY id",
                (str(root),),
            ).fetchall()
        ]
        vlm_captions: dict[int, str] = {}
        for cap_row in conn.execute(
            "SELECT media_id, detail FROM media_operations WHERE operation='vlm_caption' AND media_id IS NOT NULL ORDER BY id ASC"
        ).fetchall():
            detail = str(cap_row["detail"] or "").strip()
            if detail:
                vlm_captions[int(cap_row["media_id"])] = detail
        if limit:
            rows = rows[:limit]
        total = len(rows)
        if progress:
            progress(f"index-semantic-{mode}", 0, total, "semantic index")
        for row in rows:
            if cancel_check and cancel_check():
                cancelled = True
                break
            tags = [
                str(item["tag"])
                for item in conn.execute(
                    "SELECT tag FROM media_tags WHERE media_id=? AND state != 'rejected'", (row["id"],)
                ).fetchall()
            ]
            if mode in {"all", "text"}:
                transcript_row = conn.execute(
                    "SELECT text, segments_json FROM media_transcripts WHERE media_id=?", (row["id"],)
                ).fetchone()
                transcript = str(transcript_row["text"] or "") if transcript_row else ""
                segments_json = str(transcript_row["segments_json"] or "[]") if transcript_row else "[]"
                text = media_semantic_text(row, tags, transcript, caption=vlm_captions.get(int(row["id"]), ""))
                if text.strip():
                    stored_text = text[:4000]
                    existing = conn.execute(
                        "SELECT kind, model, text FROM media_embeddings WHERE media_id=? AND kind IN ('text','bge_text') ORDER BY kind='bge_text' DESC LIMIT 1",
                        (row["id"],),
                    ).fetchone()
                    if (
                        not existing
                        or str(existing["text"] or "") != stored_text
                        or str(existing["kind"] or "") != text_kind
                        or str(existing["model"] or "") != text_model
                    ):
                        vector, row_text_kind, row_text_model = text_embedding(text)
                        conn.execute(
                            "DELETE FROM media_embeddings WHERE media_id=? AND kind IN ('text', 'bge_text')",
                            (row["id"],),
                        )
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO media_embeddings (media_id, kind, model, dim, vector, text, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                            """,
                            (
                                row["id"],
                                row_text_kind,
                                row_text_model,
                                len(vector),
                                pack_vector(vector),
                                stored_text,
                            ),
                        )
                        text_kind, text_model = row_text_kind, row_text_model
                    else:
                        conn.execute(
                            """
                            DELETE FROM media_embeddings
                            WHERE media_id=?
                              AND kind IN ('text', 'bge_text')
                              AND NOT (kind=? AND model=?)
                            """,
                            (row["id"], text_kind, text_model),
                        )
                    text_count += 1
                else:
                    conn.execute(
                        "DELETE FROM media_embeddings WHERE media_id=? AND kind IN ('text', 'bge_text')",
                        (row["id"],),
                    )
                if tags:
                    tag_text = " ".join(tags)
                    vector = hashed_text_vector(tag_text)
                    conn.execute(
                        "DELETE FROM media_embeddings WHERE media_id=? AND kind='tag'",
                        (row["id"],),
                    )
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO media_embeddings (media_id, kind, model, dim, vector, text, updated_at)
                        VALUES (?, 'tag', 'local-hash-128', ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (row["id"], len(vector), pack_vector(vector), tag_text[:4000]),
                    )
                else:
                    conn.execute(
                        "DELETE FROM media_embeddings WHERE media_id=? AND kind='tag'",
                        (row["id"],),
                    )
                if transcript.strip():
                    vector = hashed_text_vector(transcript)
                    conn.execute(
                        "DELETE FROM media_embeddings WHERE media_id=? AND kind='subtitle'",
                        (row["id"],),
                    )
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO media_embeddings (media_id, kind, model, dim, vector, text, updated_at)
                        VALUES (?, 'subtitle', 'local-hash-128', ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (row["id"], len(vector), pack_vector(vector), transcript[:4000]),
                    )
                else:
                    conn.execute(
                        "DELETE FROM media_embeddings WHERE media_id=? AND kind='subtitle'",
                        (row["id"],),
                    )
                replace_chunks(conn, row["id"], segments_json)
            if mode in {"all", "vision"}:
                visual_sig = visual_signature_for_media(root, row, conn)
                visual_vector = hash_bits_vector(visual_sig)
                if visual_vector:
                    conn.execute(
                        "DELETE FROM media_embeddings WHERE media_id=? AND kind='image'",
                        (row["id"],),
                    )
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO media_embeddings (media_id, kind, model, dim, vector, text, updated_at)
                        VALUES (?, 'image', 'dhash-64', ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (row["id"], len(visual_vector), pack_vector(visual_vector), visual_sig[:256]),
                    )
                    visual_count += 1
                else:
                    conn.execute(
                        "DELETE FROM media_embeddings WHERE media_id=? AND kind='image'",
                        (row["id"],),
                    )
            processed += 1
            if processed % 100 == 0:
                conn.commit()
                if progress:
                    progress(
                        f"index-semantic-{mode}",
                        processed,
                        total,
                        row.get("relative_path") or row.get("filename") or "",
                    )
        conn.commit()
        try:
            conn.execute(
                "INSERT INTO media_operations (operation, detail) VALUES (?, ?)",
                (
                    "rebuild_semantic_index",
                    f"mode={mode} text={text_count} visual={visual_count} clip={clip_count} processed={processed} root={root}",
                ),
            )
        except Exception:
            # The index is already committed; an audit-log lock should not turn a
            # completed semantic index into a failed job.
            pass
    if progress:
        progress(
            f"index-semantic-{mode}",
            processed,
            total if not cancelled else max(total, processed),
            "semantic index cancelled" if cancelled else "semantic index complete",
        )
    return {
        "ok": not cancelled,
        "cancelled": cancelled,
        "processed": processed,
        "text": text_count,
        "visual": visual_count,
        "clip": clip_count,
        "clip_import": clip_import,
        "mode": mode,
        "text_model": text_model,
        "root": str(root),
    }


def semantic_media_search(
    q: str,
    media_type: str = "all",
    tag: str = "",
    author: str = "",
    face_group: str = "",
    favorite: str = "",
    has_subtitles: str = "",
    min_duration: float | None = None,
    max_duration: float | None = None,
    resolution: str = "",
    limit: int = 80,
    offset: int = 0,
    intent: dict | None = None,
    fallback_q: str | None = None,
    _relax_must_on_empty: bool = False,
    allow_external_translation: bool = True,
) -> dict:
    query = q.strip()
    safe_offset = max(0, int(offset or 0))
    excluded = [str(term).strip() for term in (intent or {}).get("exclude_terms") or []]
    for tag_name in (intent or {}).get("exclude") or []:
        if str(tag_name).strip():
            excluded.extend(intent_tag_terms(str(tag_name).strip()))
    exclude_terms = tuple(excluded)
    if not query:
        return media_query(limit=limit, offset=safe_offset, exclude_terms=exclude_terms)
    hash_query_vector = hashed_text_vector(query)
    bge_query_vector = bge_text_vector(query)
    clip_queries = {}
    unavailable = []
    rows_out = []
    clauses = ["m.missing_since IS NULL", "m.risk_state='normal'", "m.root=?"]
    params: list[object] = [str(output_root())]
    if media_type in {"photo", "video"}:
        clauses.append("m.media_type=?")
        params.append(media_type)
    if author:
        clauses.append("m.author LIKE ?")
        params.append(f"%{author}%")
    if tag:
        for tag_term in [item.strip() for item in tag.replace("，", ",").split(",") if item.strip()][:6]:
            clauses.append(
                "EXISTS (SELECT 1 FROM media_tags tf WHERE tf.media_id=m.id AND tf.state != 'rejected' AND tf.tag LIKE ?)"
            )
            params.append(f"%{tag_term}%")
    if face_group:
        clauses.append(
            "EXISTS (SELECT 1 FROM media_tags fg WHERE fg.media_id=m.id AND fg.state != 'rejected' AND (fg.tag=? OR fg.tag LIKE ? OR fg.category='face_group' AND fg.tag LIKE ?))"
        )
        params.extend([face_group, f"%{face_group}%", f"%{face_group}%"])
    if favorite in {"1", "true", "yes", "only"}:
        clauses.append(
            "EXISTS (SELECT 1 FROM media_tags fav WHERE fav.media_id=m.id AND fav.tag='Favorite' AND fav.state != 'rejected')"
        )
    elif favorite in {"0", "false", "no", "exclude"}:
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM media_tags fav WHERE fav.media_id=m.id AND fav.tag='Favorite' AND fav.state != 'rejected')"
        )
    if has_subtitles in {"1", "true", "yes", "only"}:
        clauses.append("EXISTS (SELECT 1 FROM media_transcripts tr WHERE tr.media_id=m.id AND tr.text != '')")
    elif has_subtitles in {"0", "false", "no", "missing"}:
        clauses.append("NOT EXISTS (SELECT 1 FROM media_transcripts tr WHERE tr.media_id=m.id AND tr.text != '')")
    if min_duration is not None:
        clauses.append("COALESCE(m.duration, 0) >= ?")
        params.append(float(min_duration))
    if max_duration is not None:
        clauses.append("COALESCE(m.duration, 0) <= ?")
        params.append(float(max_duration))
    if resolution:
        clauses.append("(m.resolution LIKE ? OR m.quality LIKE ?)")
        params.extend([f"%{resolution}%", f"%{resolution}%"])
    with connect() as conn:
        apply_media_exclusions(conn, clauses, exclude_terms)
        where = f"WHERE {' AND '.join(clauses)}"
        # Encode in each indexed space once. Never compare vectors by dimension alone.
        labels = [r[0] for r in conn.execute(
            f"""SELECT DISTINCT e.model FROM media_items m JOIN media_embeddings e ON e.media_id=m.id
                {where} AND e.kind='clip_image' ORDER BY e.model""", params)]
        from .model_manager import known_clip_labels
        allowed = known_clip_labels(get_settings())
        for label in labels:
            kwargs = {} if allow_external_translation else {"allow_external_translation":False}
            if label in allowed:
                vec, actual = openclip_text_vector(query, expected_model=label, **kwargs)
            elif label.startswith("openclip:"):
                unavailable.append(label)
                continue
            else:
                vec, actual = openclip_text_vector(query, **kwargs)
            if vec and (actual == label or (label=="openclip-local" and actual=="openclip:ViT-L-14:laion2b_s32b_b82k")):
                clip_queries[label] = vec
            else:
                unavailable.append(label)
        minimum_score = float(os.environ.get("SEMANTIC_SEARCH_MIN_SCORE", "0.16"))
        weights = {"bge_text": 1.15, "text": 1.0, "subtitle": 0.9, "tag": 1.05, "clip_image": 1.25}
        preferred_tags = [str(item).strip() for item in ((intent or {}).get("prefer") or []) if str(item).strip()]
        must_tags = [str(item).strip() for item in ((intent or {}).get("must") or []) if str(item).strip()]
        base_bonus = (0.08 if tag else 0.0) + (0.05 if author else 0.0)
        max_intent_bonus = (0.28 if preferred_tags else 0.0) + (0.36 if must_tags else 0.0)

        # Pass 1: lightweight vector scan (no m.*, no e.text, no correlated GROUP_CONCAT, no ORDER BY).
        cursor = conn.execute(
            f"""
            SELECT e.media_id, e.kind, e.model, e.dim, e.vector
            FROM media_items m
            JOIN media_embeddings e ON e.media_id=m.id
            {where} AND e.kind IN ('text', 'subtitle', 'tag', 'bge_text', 'clip_image')
            """,
            params,
        )
        best_vec: dict[int, tuple[float, str, str, int]] = {}
        while True:
            batch = cursor.fetchmany(2000)
            if not batch:
                break
            grouped: dict[tuple[str, int, str], tuple[list[int], list[object]]] = defaultdict(lambda: ([], []))
            for row in batch:
                mid = int(row[0])
                kind = str(row[1] or "")
                model_name = str(row[2] or "")
                dim = int(row[3] or 0)
                vec_blob = row[4]
                space = model_name if kind == "clip_image" else ""
                mids, blobs = grouped[(kind, dim, space)]
                mids.append(mid)
                blobs.append(vec_blob)
            for (kind, dim, space), (mids, blobs) in grouped.items():
                if kind == "bge_text":
                    query_vector = bge_query_vector
                elif kind == "clip_image":
                    query_vector = clip_queries.get(space)
                else:
                    query_vector = hash_query_vector
                if not query_vector or len(query_vector) != dim:
                    continue
                raw_scores = batch_cosine_scores(query_vector, blobs, dim)  # type: ignore[arg-type]
                weight = weights.get(kind, 1.0)
                for mid, raw_score in zip(mids, raw_scores):
                    if not math.isfinite(raw_score):
                        continue
                    base_score = raw_score * weight + base_bonus
                    if base_score + max_intent_bonus < minimum_score:
                        continue
                    prev = best_vec.get(mid)
                    if prev is None or base_score > prev[0]:
                        best_vec[mid] = (base_score, kind, space, dim)

        chunk_matches: dict[int, tuple[float, dict]] = {}
        try:
            chunk_cursor = conn.execute(
                f"""
                SELECT c.media_id, c.start_seconds, c.end_seconds, c.text, c.dim, c.vector
                FROM media_subtitle_chunks c
                JOIN media_items m ON m.id=c.media_id
                {where}
                """,
                params,
            )
            while True:
                cbatch = chunk_cursor.fetchmany(500)
                if not cbatch:
                    break
                cgrouped: dict[int, list[dict]] = defaultdict(list)
                for crow in cbatch:
                    cdata = dict(crow)
                    cgrouped[int(cdata.get("dim") or 0)].append(cdata)
                for cdim, citems in cgrouped.items():
                    if not hash_query_vector or len(hash_query_vector) != cdim:
                        continue
                    cblobs = [item.pop("vector", None) for item in citems]
                    cscores = batch_cosine_scores(hash_query_vector, cblobs, cdim)
                    for cdata, cscore in zip(citems, cscores):
                        weighted = cscore * 0.95
                        if weighted <= 0.15:
                            continue
                        mid = int(cdata["media_id"])
                        if weighted > chunk_matches.get(mid, (-1.0, {}))[0]:
                            chunk_matches[mid] = (
                                weighted,
                                {
                                    "start_seconds": float(cdata.get("start_seconds") or 0.0),
                                    "end_seconds": float(cdata.get("end_seconds") or 0.0),
                                    "snippet": str(cdata.get("text") or "")[:120],
                                },
                            )
        except Exception:
            chunk_matches = {}

        def _hydrate_media(
            ids: list[int],
        ) -> tuple[dict[int, dict], dict[int, str], dict[int, dict[str, str]]]:
            media_map: dict[int, dict] = {}
            tags_map: dict[int, str] = {}
            texts_map: dict[int, dict[str, str]] = defaultdict(dict)
            for start_idx in range(0, len(ids), 400):
                id_slice = ids[start_idx : start_idx + 400]
                placeholders = ",".join("?" for _ in id_slice)
                for mrow in conn.execute(
                    f"SELECT * FROM media_items WHERE id IN ({placeholders})",
                    id_slice,
                ).fetchall():
                    mdata = dict(mrow)
                    media_map[int(mdata["id"])] = mdata
                for trow in conn.execute(
                    f"""
                    SELECT media_id, GROUP_CONCAT(tag, ',') AS tags
                    FROM media_tags
                    WHERE media_id IN ({placeholders}) AND state != 'rejected'
                    GROUP BY media_id
                    """,
                    id_slice,
                ).fetchall():
                    tags_map[int(trow["media_id"])] = str(trow["tags"] or "")
                for erow in conn.execute(
                    f"""
                    SELECT media_id, kind, text
                    FROM media_embeddings
                    WHERE media_id IN ({placeholders}) AND text != ''
                    """,
                    id_slice,
                ).fetchall():
                    emid = int(erow["media_id"])
                    ekind = str(erow["kind"] or "")
                    etext = str(erow["text"] or "")
                    if etext and ekind not in texts_map[emid]:
                        texts_map[emid][ekind] = etext
            return media_map, tags_map, texts_map

        # Pass 2: selective hydration.
        all_matches: list[dict] = []
        if not must_tags and not preferred_tags:
            # Fast path: rank purely by vector/chunk score and hydrate ONLY the requested page slice.
            ranked: list[tuple[float, int, str, str, int, dict | None]] = []
            for mid in set(best_vec) | set(chunk_matches):
                vec_info = best_vec.get(mid)
                chunk_info = chunk_matches.get(mid)
                vec_score = vec_info[0] if vec_info else -2.0
                chunk_score = (chunk_info[0] + base_bonus) if chunk_info else -2.0
                final_score = max(vec_score, chunk_score)
                if final_score < minimum_score:
                    continue
                kind = vec_info[1] if vec_info else ""
                space = vec_info[2] if vec_info else ""
                dim = vec_info[3] if vec_info else 0
                cmeta = chunk_info[1] if chunk_info else None
                ranked.append((final_score, mid, kind, space, dim, cmeta))
            ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
            total = len(ranked)
            page = ranked[safe_offset : safe_offset + limit]
            page_ids = [item[1] for item in page]
            media_map, tags_map, texts_map = _hydrate_media(page_ids) if page_ids else ({}, {}, {})
            rows_out = []
            for final_score, mid, kind, space, dim, cmeta in page:
                mdata = media_map.get(mid)
                if mdata is None:
                    continue
                mdata["media_id"] = mid
                mdata["kind"] = kind
                mdata["model"] = space
                mdata["dim"] = dim
                mdata["tags"] = tags_map.get(mid)
                em_texts = texts_map.get(mid) or {}
                mdata["text"] = (
                    em_texts.get(kind)
                    or em_texts.get("bge_text")
                    or em_texts.get("text")
                    or ""
                )
                if kind:
                    reasons = semantic_match_reasons(mdata, query, final_score, kind)
                else:
                    reasons = []
                if cmeta is not None:
                    mdata["matched_timestamp"] = cmeta
                    cue_reason = f"字幕命中 {_format_cue_mmss(cmeta['start_seconds'])}"
                    if cue_reason not in reasons:
                        reasons = [*reasons[:4], cue_reason]
                mdata["semantic_score"] = round(final_score, 6)
                mdata["match_reasons"] = reasons[:5]
                rows_out.append(mdata)
            if total > 0:
                all_matches = rows_out
        else:
            candidate_ids = sorted(set(best_vec) | set(chunk_matches))
            media_map, tags_map, texts_map = _hydrate_media(candidate_ids) if candidate_ids else ({}, {}, {})
            scored_items: list[tuple[float, int, dict, list[str]]] = []
            for mid in candidate_ids:
                mdata = media_map.get(mid)
                if mdata is None:
                    continue
                vec_info = best_vec.get(mid)
                chunk_info = chunk_matches.get(mid)
                kind = vec_info[1] if vec_info else ""
                space = vec_info[2] if vec_info else ""
                dim = vec_info[3] if vec_info else 0
                mdata["media_id"] = mid
                mdata["kind"] = kind
                mdata["model"] = space
                mdata["dim"] = dim
                mdata["tags"] = tags_map.get(mid)
                em_texts = texts_map.get(mid) or {}
                win_text = em_texts.get(kind) or ""
                fallback_text = em_texts.get("bge_text") or em_texts.get("text") or ""
                mdata["text"] = " ".join(part for part in (win_text, fallback_text if fallback_text != win_text else "") if part)

                preferred_hits = [tag_name for tag_name in preferred_tags if intent_tag_matches(tag_name, mdata)]
                must_hits = [tag_name for tag_name in must_tags if intent_tag_matches(tag_name, mdata)]
                if must_tags and len(must_hits) != len(must_tags):
                    continue
                intent_bonus = (min(0.28, 0.07 * len(preferred_hits)) if preferred_hits else 0.0) + (
                    min(0.36, 0.12 * len(must_hits)) if must_hits else 0.0
                )
                vec_score = (vec_info[0] + intent_bonus) if vec_info else -2.0
                chunk_score = (chunk_info[0] + base_bonus + intent_bonus) if chunk_info else -2.0
                final_score = max(vec_score, chunk_score)
                if final_score < minimum_score:
                    continue
                if kind:
                    reasons = semantic_match_reasons(mdata, query, final_score, kind)
                else:
                    reasons = []
                if preferred_hits:
                    reasons.append("AI意图命中: " + ",".join(preferred_hits[:3]))
                if must_hits:
                    reasons.append("强意图命中: " + ",".join(must_hits[:3]))
                if chunk_info is not None:
                    mdata["matched_timestamp"] = chunk_info[1]
                    cue_reason = f"字幕命中 {_format_cue_mmss(chunk_info[1]['start_seconds'])}"
                    if cue_reason not in reasons:
                        reasons = [*reasons[:4], cue_reason]
                scored_items.append((final_score, mid, mdata, reasons[:5]))
            scored_items.sort(key=lambda item: (item[0], item[1]), reverse=True)
            total = len(scored_items)
            all_matches = []
            for score, _mid, data, reasons in scored_items:
                data["semantic_score"] = round(score, 6)
                data["match_reasons"] = reasons
                all_matches.append(data)
            rows_out = all_matches[safe_offset : safe_offset + limit]
    if total == 0 and must_tags and _relax_must_on_empty:
        relaxed_intent = dict(intent or {})
        relaxed_intent["must"] = []
        relaxed = semantic_media_search(
            q=query,
            media_type=media_type,
            tag=tag,
            author=author,
            face_group=face_group,
            favorite=favorite,
            has_subtitles=has_subtitles,
            min_duration=min_duration,
            max_duration=max_duration,
            resolution=resolution,
            limit=limit,
            offset=safe_offset,
            intent=relaxed_intent,
            fallback_q=fallback_q,
            _relax_must_on_empty=False,
            allow_external_translation=allow_external_translation,
        )
        relaxed["relaxed_must"] = must_tags
        return relaxed
    if total == 0:
        raw_fallback = (fallback_q if fallback_q is not None else query).strip()
        fallback = media_query(
            q=raw_fallback,
            exclude_terms=exclude_terms,
            media_type=media_type,
            tag=tag,
            author=author,
            face_group=face_group,
            favorite=favorite,
            has_subtitles=has_subtitles,
            min_duration=min_duration,
            max_duration=max_duration,
            resolution=resolution,
            limit=limit,
            offset=safe_offset,
        )
        if unavailable:
            fallback["unavailable_visual_models"] = unavailable
        return fallback
    return {
        "total": total,
        "limit": limit,
        "offset": safe_offset,
        "unavailable_visual_models": unavailable,
        "semantic": True,
        "query": query,
        "understanding": intent or {},
        "items": rows_out,
    }
