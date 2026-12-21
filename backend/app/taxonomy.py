from __future__ import annotations

from pathlib import Path

DEFAULT_TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "config" / "categories.yaml"

_DEFAULT_ENTRIES: list[dict] = [
    {"name": "scene_environment", "tag": "室内居家", "keywords": ["室内", "居家", "卧室", "家中", "房间", "床上", "浴室", "客厅", "酒店", "宿舍", "教室"]},
    {"name": "scene_environment", "tag": "户外露出", "keywords": ["户外", "露出", "公园", "街拍", "室外", "楼梯", "停车场", "海边"]},
    {"name": "clothing_style", "tag": "JK学生", "keywords": ["jk", "学生", "校服", "高中", "学妹", "学姐", "学生装", "水手服"]},
    {"name": "clothing_style", "tag": "水手服制服", "keywords": ["水手服", "水手", "制服", "校服", "学院风", "百褶裙", "领结"]},
    {"name": "clothing_style", "tag": "COS角色", "keywords": ["cos", "cosplay", "角色扮演", "原神", "碧蓝", "洛丽塔", "王者荣耀", "角色", "女仆", "巫女", "汉服"]},
    {"name": "clothing_style", "tag": "黑丝白丝", "keywords": ["黑丝", "白丝", "丝袜", "长筒袜", "白袜", "网袜", "吊带袜", "裤袜"]},
    {"name": "shooting_method", "tag": "自拍露脸", "keywords": ["自拍", "露脸", "第一视角", "反差"]},
    {"name": "shooting_method", "tag": "第三视角", "keywords": ["第三视角", "摄影", "拍摄"]},
    {"name": "content_type", "tag": "足交足控", "keywords": ["足交", "足控", "脚", "美足", "足底"]},
    {"name": "content_type", "tag": "口交", "keywords": ["口交", "吹箫", "口活", "含弄", "舔棒", "深喉", "blowjob", "oral"]},
    {"name": "content_type", "tag": "手交", "keywords": ["手交", "手活", "撸动", "打手枪", "handjob"]},
    {"name": "content_type", "tag": "后入", "keywords": ["后入", "背入", "后背体位", "doggy"]},
    {"name": "content_type", "tag": "骑乘", "keywords": ["骑乘", "女上位", "坐上去", "cowgirl"]},
    {"name": "content_type", "tag": "内射中出", "keywords": ["内射", "中出", "无套内射", "体内射精"]},
    {"name": "content_type", "tag": "道具自慰", "keywords": ["自慰", "自摸", "玩具", "跳蛋", "震动棒", "假阳具", "道具"]},
    {"name": "content_type", "tag": "调教捆绑", "keywords": ["调教", "捆绑", "束缚", "绑缚", "绳缚", "sm", "狗链", "乳夹", "项圈"]},
    {"name": "clothing_style", "tag": "死库水泳装", "keywords": ["死库水", "学校泳装", "竞泳", "泳装", "泳衣", "比基尼", "school swimsuit"]},
    {"name": "quality", "tag": "4K", "keywords": ["4k", "2160p"]},
    {"name": "quality", "tag": "1080P", "keywords": ["1080p", "fhd"]},
    {"name": "quality", "tag": "720P", "keywords": ["720p", "hd"]},
]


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


def _parse_yaml_subset(text: str) -> list[dict]:
    entries: list[dict] = []
    current: dict | None = None
    in_categories = False
    in_keywords = False
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            if stripped == "categories:":
                in_categories = True
                in_keywords = False
                continue
            if stripped.startswith("version:"):
                continue
            in_categories = False
            in_keywords = False
            continue
        if not in_categories:
            continue
        if stripped.startswith("- ") and indent <= 4:
            if current and current.get("tag"):
                entries.append(current)
            current = {"name": "", "tag": "", "keywords": []}
            in_keywords = False
            rest = stripped[2:].strip()
            if ":" in rest:
                key, value = rest.split(":", 1)
                key = key.strip()
                value = value.strip()
                if key == "keywords":
                    if value.startswith("[") and value.endswith("]"):
                        current["keywords"] = _parse_inline_list(value)
                    else:
                        in_keywords = True
                else:
                    current[key] = _strip_quotes(value)
            continue
        if current is None:
            continue
        if in_keywords and stripped.startswith("- "):
            kw = _strip_quotes(stripped[2:])
            if kw:
                current["keywords"].append(kw)
            continue
        if ":" in stripped:
            in_keywords = False
            key, value = stripped.split(":", 1)
            key = key.strip()
            value = value.strip()
            if key == "keywords":
                if value.startswith("[") and value.endswith("]"):
                    current["keywords"] = _parse_inline_list(value)
                else:
                    in_keywords = True
            else:
                current[key] = _strip_quotes(value)
    if current and current.get("tag"):
        entries.append(current)
    return entries


def load_taxonomy(path: Path | None = None) -> list[dict]:
    target = path or DEFAULT_TAXONOMY_PATH
    if not target.exists():
        return [dict(item, keywords=list(item["keywords"])) for item in _DEFAULT_ENTRIES]
    try:
        parsed = _parse_yaml_subset(target.read_text(encoding="utf-8"))
        return parsed if parsed else [dict(item, keywords=list(item["keywords"])) for item in _DEFAULT_ENTRIES]
    except OSError:
        return [dict(item, keywords=list(item["keywords"])) for item in _DEFAULT_ENTRIES]


def load_tag_rules(path: Path | None = None) -> list[tuple[str, str, tuple[str, ...]]]:
    entries = load_taxonomy(path)
    return [
        (str(item.get("name") or ""), str(item.get("tag") or ""), tuple(str(k) for k in item.get("keywords") or []))
        for item in entries
        if item.get("tag")
    ]


def load_keyword_categories(path: Path | None = None) -> list[tuple[str, list[str]]]:
    entries = load_taxonomy(path)
    return [
        (str(item.get("tag") or ""), [str(k) for k in item.get("keywords") or []])
        for item in entries
        if item.get("tag") and str(item.get("name") or "") != "quality" and str(item.get("tag") or "") != "第三视角"
    ]
