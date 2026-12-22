from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from .db import connect, get_settings


def model_root() -> Path:
    return Path(os.environ.get("MODEL_ROOT", "/models"))


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def max_download_bytes() -> int:
    try:
        configured = int(os.environ.get("MODEL_MAX_DOWNLOAD_BYTES", str(16 * 1024**3)))
    except ValueError:
        configured = 16 * 1024**3
    return max(1024 * 1024, configured)


def _redact_url(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return "[invalid URL]"
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    redacted_query = urllib.parse.urlencode([(key, "REDACTED") for key, _ in query])
    return urllib.parse.urlunsplit((parsed.scheme, host, parsed.path, redacted_query, ""))


def validate_download_url(url: str) -> str:
    """Reject non-public download targets before every request and redirect."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:
        raise ValueError("Invalid model URL") from exc
    allowed_schemes = {"https"}
    if _env_bool("MODEL_ALLOW_HTTP_DOWNLOADS", False):
        allowed_schemes.add("http")
    if parsed.scheme.lower() not in allowed_schemes:
        raise ValueError("Model URL must use HTTPS")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Model URL must contain a public host and no embedded credentials")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Model URL contains an invalid port") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Model URL contains an invalid port")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "metadata.google.internal"} or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Model URL host is not public")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)}
    except socket.gaierror as exc:
        raise ValueError("Model URL host could not be resolved") from exc
    if not addresses:
        raise ValueError("Model URL host could not be resolved")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError as exc:
            raise ValueError("Model URL resolved to an invalid address") from exc
        if not ip.is_global:
            raise ValueError("Model URL resolves to a private, loopback, link-local, or reserved address")
    return url


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, maximum: int = 5) -> None:
        super().__init__()
        self.maximum = maximum
        self.redirects = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.redirects += 1
        if self.redirects > self.maximum:
            raise urllib.error.HTTPError(req.full_url, code, "Too many redirects", headers, fp)
        validate_download_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _safe_urlopen(url: str, timeout: int = 30):
    validate_download_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": "tg-media-manager/1.0"})
    try:
        response = urllib.request.build_opener(_SafeRedirectHandler()).open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Model download failed with HTTP status {exc.code} from {_redact_url(url)}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RuntimeError(f"Model download request failed for {_redact_url(url)}") from None
    try:
        validate_download_url(response.geturl())
    except Exception:
        response.close()
        raise
    return response


def _copy_limited(source, target, limit: int) -> int:
    copied = 0
    while True:
        chunk = source.read(1024 * 1024)
        if not chunk:
            break
        copied += len(chunk)
        if copied > limit:
            raise RuntimeError(f"Extracted model exceeds configured limit of {limit} bytes")
        target.write(chunk)
    return copied


def _stream_download(url: str, target: Path, progress_name: str, byte_limit: int | None = None) -> int:
    limit = min(max_download_bytes(), byte_limit) if byte_limit is not None else max_download_bytes()
    with _safe_urlopen(url, timeout=30) as response, target.open("wb") as fh:
        try:
            total = int(response.headers.get("Content-Length") or 0)
        except ValueError:
            total = 0
        if total > limit:
            raise RuntimeError(f"Model download exceeds configured limit of {limit} bytes")
        done = 0
        last_emit = 0.0
        while True:
            if _cancelled():
                raise KeyboardInterrupt("cancelled")
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            done += len(chunk)
            if done > limit:
                raise RuntimeError(f"Model download exceeds configured limit of {limit} bytes")
            fh.write(chunk)
            now = time.time()
            if total and now - last_emit > 1:
                _progress("model-download", done, total, progress_name)
                last_emit = now
    return done


MODEL_REGISTRY = {
    "siglip2-vit-l-256": {
        "name": "SigLIP 2 ViT-L-16 (256)",
        "category": "vision",
        "kind": "runtime-cache",
        "description": "Default multilingual SigLIP 2 model for native Chinese/English visual tagging and retrieval.",
        "description_zh": "默认主力 SigLIP 2 视觉模型，原生 Gemma 256k 多语言分词，免翻译直接用中文搜画面。",
        "path": "torch",
        "command": "openclip",
        "model": "ViT-L-16-SigLIP2-256",
        "pretrained": "webli",
        "recommended": True,
    },
    "siglip2-so400m-378": {
        "name": "SigLIP 2 ViT-SO400M-14 (378)",
        "category": "vision",
        "kind": "runtime-cache",
        "description": "High-accuracy multilingual SigLIP 2 model for strong rescanning and fine-grained details.",
        "description_zh": "高精度 SigLIP 2 强扫模型（替代旧 ViT-H-14），378px 分辨率，细粒度服装配饰识别更强。",
        "path": "torch",
        "command": "openclip",
        "model": "ViT-SO400M-14-SigLIP2-378",
        "pretrained": "webli",
        "recommended": False,
    },
    "siglip2-vit-b-256": {
        "name": "SigLIP 2 ViT-B-16 (256)",
        "category": "vision",
        "kind": "runtime-cache",
        "description": "Fast lightweight multilingual SigLIP 2 model for lower-power NAS CPUs.",
        "description_zh": "轻量高速 SigLIP 2 模型，原生支持中文搜图，适合低功耗 NAS。",
        "path": "torch",
        "command": "openclip",
        "model": "ViT-B-16-SigLIP2-256",
        "pretrained": "webli",
        "recommended": False,
    },
    "openclip-vit-l": {
        "name": "OpenCLIP ViT-L-14",
        "category": "vision",
        "kind": "runtime-cache",
        "description": "Default local scene, clothing, style, and content tag model.",
        "description_zh": "默认本地画面标签模型，用于场景、服装风格、拍摄方式和内容类型识别。",
        "path": "torch",
        "command": "openclip",
        "model": "ViT-L-14",
        "pretrained": "laion2b_s32b_b82k",
        "recommended": False,
    },
    "openclip-vit-h": {
        "name": "OpenCLIP ViT-H-14",
        "category": "vision",
        "kind": "runtime-cache",
        "description": "Stronger low-confidence rescan model. Larger and slower.",
        "description_zh": "更强的低置信度复扫模型，体积更大、速度更慢，适合二次精修标签。",
        "path": "torch",
        "command": "openclip",
        "model": "ViT-H-14",
        "pretrained": "laion2b_s32b_b79k",
        "recommended": False,
    },
    "openclip-xlm-roberta-b32": {
        "name": "OpenCLIP XLM-RoBERTa ViT-B-32",
        "category": "vision",
        "kind": "runtime-cache",
        "description": "Multilingual OpenCLIP for native Chinese/English open-vocabulary visual search without translation.",
        "description_zh": "多语言 OpenCLIP（轻快），原生支持任意中文描述搜画面，无需词典翻译。",
        "path": "torch",
        "command": "openclip",
        "model": "xlm-roberta-base-ViT-B-32",
        "pretrained": "laion5b_s13b_b90k",
        "recommended": False,
    },
    "openclip-xlm-roberta-h14": {
        "name": "OpenCLIP XLM-RoBERTa ViT-H-14",
        "category": "vision",
        "kind": "runtime-cache",
        "description": "High-accuracy multilingual OpenCLIP for native Chinese/English open-vocabulary visual search.",
        "description_zh": "多语言 OpenCLIP（高精度），原生支持任意中文自然语言搜画面，效果最佳但体积较大。",
        "path": "torch",
        "command": "openclip",
        "model": "xlm-roberta-large-ViT-H-14",
        "pretrained": "frozen_laion5b_s13b_b90k",
        "recommended": False,
    },
    "insightface-buffalo-l": {
        "name": "InsightFace buffalo_l",
        "category": "face",
        "kind": "runtime-cache",
        "description": "Local face detection and same-face embedding model.",
        "description_zh": "本地人脸检测和同脸聚类模型，只做相似脸分组，不推断真实身份。",
        "path": "insightface/models/buffalo_l",
        "command": "insightface",
        "recommended": True,
    },
    "faster-whisper-small": {
        "name": "faster-whisper small",
        "category": "speech",
        "kind": "runtime-cache",
        "description": "Fast speech-to-text model for previews and low-power machines.",
        "description_zh": "适合预览和低功耗机器的快速语音转文字模型。",
        "path": "whisper/small",
        "command": "faster-whisper",
        "model": "small",
        "recommended": False,
    },
    "faster-whisper-medium": {
        "name": "faster-whisper medium",
        "category": "speech",
        "kind": "runtime-cache",
        "description": "Balanced multilingual model used by the stable subtitle pipeline.",
        "description_zh": "稳定字幕链路使用的多语言均衡模型，质量明显高于 base。",
        "path": "whisper/medium",
        "command": "faster-whisper",
        "model": "medium",
        "recommended": True,
    },
    "faster-whisper-large-v3-turbo": {
        "name": "faster-whisper large-v3-turbo",
        "category": "speech",
        "kind": "runtime-cache",
        "description": "Faster distilled Whisper large-v3 model for stronger multilingual/subtitle accuracy.",
        "description_zh": "蒸馏加速版 Whisper large-v3-turbo，速度显著快于 large-v3，适合升级多语言字幕质量。",
        "path": "whisper/large-v3-turbo",
        "command": "faster-whisper",
        "model": "large-v3-turbo",
        "recommended": False,
    },
    "funasr-nano-onnx": {
        "name": "Fun-ASR-Nano ONNX pack",
        "category": "speech",
        "kind": "archive",
        "description": "Optional lightweight ONNX subtitle engine for CPU-friendly batch transcription.",
        "description_zh": "可选轻量 ONNX 字幕转写模型包，适合 NAS CPU 批量转写。",
        "path": "funasr-nano/model.onnx",
        "required_files": ["model.onnx", "tokens.txt"],
        "archive_member": "",
        "official_url": "",
        "url_env": "FUNASR_NANO_ONNX_URL",
        "sha256_env": "FUNASR_NANO_ONNX_SHA256",
        "recommended": False,
    },
    "sensevoice-small-gguf": {
        "name": "SenseVoice Small GGUF",
        "category": "speech",
        "kind": "file",
        "description": "Preferred full-video speech recognition model for Mandarin/Japanese mixed media.",
        "description_zh": "推荐的完整视频语音识别模型，适合中文、日文和混合语音素材。",
        "path": "sensevoice/SenseVoiceSmall.gguf",
        "official_url": "https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF",
        "default_url": "https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF/resolve/main/sensevoice-small.gguf",
        "url_env": "SENSEVOICE_GGUF_URL",
        "sha256_env": "SENSEVOICE_GGUF_SHA256",
        "recommended": True,
    },
    "sensevoice-fsmn-vad-gguf": {
        "name": "FSMN VAD GGUF",
        "category": "speech",
        "kind": "file",
        "description": "Voice activity detection model required by the FunASR llama.cpp SenseVoice runtime.",
        "description_zh": "FunASR llama.cpp SenseVoice 运行时需要的语音活动检测模型。",
        "path": "sensevoice/fsmn-vad.gguf",
        "official_url": "https://huggingface.co/FunAudioLLM/fsmn-vad-GGUF",
        "default_url": "https://huggingface.co/FunAudioLLM/fsmn-vad-GGUF/resolve/main/fsmn-vad.gguf",
        "url_env": "SENSEVOICE_VAD_GGUF_URL",
        "sha256_env": "SENSEVOICE_VAD_GGUF_SHA256",
        "recommended": True,
    },
    "sensevoice-llamacpp-runtime": {
        "name": "FunASR llama.cpp runtime",
        "category": "speech",
        "kind": "archive",
        "description": "Linux x64 command-line runtime for SenseVoice GGUF transcription.",
        "description_zh": "SenseVoice GGUF 转写所需的 Linux x64 命令行运行时。",
        "path": "sensevoice/bin/llama-funasr-sensevoice",
        "archive_member": "llama-funasr-sensevoice",
        "official_url": "https://github.com/FunAudioLLM/SenseVoice/releases/tag/runtime-llamacpp-v0.1.2",
        "default_url": "https://github.com/FunAudioLLM/SenseVoice/releases/download/runtime-llamacpp-v0.1.2/funasr-llamacpp-linux-x64.tar.gz",
        "url_env": "SENSEVOICE_RUNTIME_URL",
        "sha256_env": "SENSEVOICE_RUNTIME_SHA256",
        "recommended": True,
    },
    "custom-detector-onnx": {
        "name": "Custom detector ONNX",
        "category": "vision",
        "kind": "file",
        "description": "Optional future clothing/scene detector exported from your own labeled data.",
        "description_zh": "可选自训练画面检测模型，可由你后续标注数据导出，用于更贴合个人素材库的分类。",
        "path": "detectors/custom.onnx",
        "official_url": "",
        "url_env": "CUSTOM_DETECTOR_ONNX_URL",
        "sha256_env": "CUSTOM_DETECTOR_ONNX_SHA256",
        "recommended": False,
    },
    "bge-small-text": {
        "name": "BGE small text embeddings",
        "category": "search",
        "kind": "runtime-cache",
        "command": "fixed-snapshot",
        "description": "Controlled BGE ONNX snapshot for transcript, tag, and natural-language search.",
        "description_zh": "受控下载的完整 BGE ONNX 模型包，用于字幕、标签和自然语言语义检索。",
        "path": "embeddings/bge-small",
        "repo_id": "onnx-community/bge-small-zh-v1.5-ONNX",
        "revision": "18e2da99700c49ed48c0a0e3683da39348fbbb36",
        "snapshot_files": [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "onnx/model_quantized.onnx",
            "onnx/model_quantized.onnx_data",
        ],
        "required_files": [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "onnx/model_quantized.onnx",
            "onnx/model_quantized.onnx_data",
        ],
        "official_url": "https://huggingface.co/onnx-community/bge-small-zh-v1.5-ONNX",
        "recommended": True,
    },
    "fastvit-t8-onnx": {
        "name": "FastViT T8 ONNX",
        "category": "vision",
        "kind": "file",
        "description": "Optional lightweight visual classifier for fast whole-library rescans.",
        "description_zh": "可选轻量画面分类模型，适合快速全库复扫。",
        "path": "vision/fastvit-t8.onnx",
        "official_url": "https://github.com/apple/ml-fastvit",
        "url_env": "FASTVIT_T8_ONNX_URL",
        "sha256_env": "FASTVIT_T8_ONNX_SHA256",
        "recommended": False,
    },
    "deeplabv3-onnx": {
        "name": "DeepLabV3 ONNX",
        "category": "vision",
        "kind": "file",
        "description": "Optional segmentation model for subject/background diagnostics.",
        "description_zh": "可选主体分割模型，用于人物主体和背景诊断。",
        "path": "vision/deeplabv3.onnx",
        "official_url": "https://pytorch.org/vision/main/models/deeplabv3.html",
        "url_env": "DEEPLABV3_ONNX_URL",
        "sha256_env": "DEEPLABV3_ONNX_SHA256",
        "recommended": False,
    },
    "vlm-lite": {
        "name": "Local VLM image understanding",
        "category": "vlm",
        "kind": "file",
        "description": "Optional vision-language model for selected/low-confidence frame understanding.",
        "description_zh": "可选本地 VLM，仅对低置信度、精选或手动触发素材做画面理解。",
        "path": "vlm/model.gguf",
        "official_url": "",
        "url_env": "VLM_MODEL_URL",
        "sha256_env": "VLM_MODEL_SHA256",
        "recommended": False,
    },
}


def _safe_path(relative: str) -> Path:
    root = model_root().resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Model path escapes MODEL_ROOT")
    return path


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            pass
    return total


def _is_present(path: Path, kind: str) -> bool:
    if kind == "file":
        return path.is_file() and path.stat().st_size > 0
    if not path.exists():
        return False
    if path.is_file():
        return path.stat().st_size > 0
    return any(path.iterdir())


def _missing_required_files(path: Path, spec: dict) -> list[str]:
    missing = []
    for relative in spec.get("required_files") or []:
        candidate = path / relative
        try:
            if not candidate.is_file() or candidate.stat().st_size <= 0:
                missing.append(str(relative))
        except OSError:
            missing.append(str(relative))
    return missing


def funasr_model_ready(directory: Path) -> bool:
    return not _missing_required_files(directory, MODEL_REGISTRY["funasr-nano-onnx"])


def _marker_path(model_id: str) -> Path:
    return _safe_path(f".tgmm-models/{model_id}.ready")


def _whisper_directory(name: str) -> Path:
    if not name or Path(name).name != name or name in {".", ".."}:
        raise ValueError("Invalid Whisper model name")
    base = Path(_env("WHISPER_MODEL_ROOT") or model_root() / "whisper")
    return base / name


def resolve_whisper_model_root(model_name: str) -> str:
    """WHISPER_MODEL_ROOT is the parent, not the cache for a specific size."""
    dedicated = _whisper_directory(model_name)
    if dedicated.is_dir() and any(dedicated.iterdir()):
        return str(dedicated)
    for parent in (dedicated.parent, model_root()):
        if (parent / f"models--Systran--faster-whisper-{model_name}").is_dir():
            return str(parent)
    return str(dedicated)


def _managed_path(path: Path) -> Path:
    root = model_root().resolve()
    try:
        relative = path.relative_to(model_root())
    except ValueError as exc:
        raise ValueError("Model directory is not managed by this application") from exc
    expected = root / relative
    if expected == root or ".." in relative.parts or expected.resolve() != expected:
        raise ValueError("Refusing indirect or shared model path")
    return expected


def _runtime_cache_size(spec: dict) -> tuple[int, str]:
    root = model_root()
    command = spec.get("command")
    if command == "openclip":
        known_dirs = {
            ("ViT-L-14", "laion2b_s32b_b82k"): "huggingface/hub/models--laion--CLIP-ViT-L-14-laion2B-s32B-b82K",
            ("ViT-H-14", "laion2b_s32b_b79k"): "huggingface/hub/models--laion--CLIP-ViT-H-14-laion2B-s32B-b79K",
        }
        known_dirs.update({
            ("ViT-B-16-SigLIP2-256", "webli"):
                "huggingface/hub/models--timm--ViT-B-16-SigLIP2-256",
            ("ViT-L-16-SigLIP2-256", "webli"):
                "huggingface/hub/models--timm--ViT-L-16-SigLIP2-256",
            ("ViT-SO400M-14-SigLIP2-378", "webli"):
                "huggingface/hub/models--timm--ViT-SO400M-14-SigLIP2-378",
            ("xlm-roberta-base-ViT-B-32", "laion5b_s13b_b90k"):
                "huggingface/hub/models--laion--CLIP-ViT-B-32-xlm-roberta-base-laion5B-s13B-b90k",
            ("xlm-roberta-large-ViT-H-14", "frozen_laion5b_s13b_b90k"):
                "huggingface/hub/models--laion--CLIP-ViT-H-14-frozen-xlm-roberta-large-laion5B-s13B-b90k",
        })
        model_name = str(spec.get("model") or "")
        cache_dir = known_dirs.get((model_name, spec.get("pretrained")))
        if cache_dir:
            size = _dir_size(root / cache_dir)
            if size or model_name.startswith("xlm-roberta") or "siglip2" in model_name.lower():
                return size, "OpenCLIP Hugging Face cache"
        paths = [
            root / "torch",
            root / "huggingface",
            root / "cache" / "open_clip",
            root / "cache" / "huggingface",
            root / "cache" / "torch",
        ]
        size = sum(_dir_size(path) for path in paths)
        return size, "shared OpenCLIP/Torch cache"
    if command == "faster-whisper":
        dedicated = _whisper_directory(spec["model"])
        dedicated_size = _dir_size(dedicated)
        if dedicated_size:
            return dedicated_size, "dedicated faster-whisper model cache"
        legacy_model = str(spec.get("model", "small"))
        legacy_paths = [
            dedicated.parent / f"models--Systran--faster-whisper-{legacy_model}",
            root / f"models--Systran--faster-whisper-{legacy_model}",
        ]
        legacy_size = sum(_dir_size(path) for path in legacy_paths)
        return legacy_size, "legacy faster-whisper cache"
    if command == "insightface":
        path = root / str(spec["path"])
        return _dir_size(path), "InsightFace model cache"
    return 0, "runtime cache"


def source_setting_key(model_id: str) -> str:
    return f"model_url_{model_id}"


def sha256_setting_key(model_id: str) -> str:
    return f"model_sha256_{model_id}"


def _configured_url(model_id: str, spec: dict, settings: dict | None = None) -> str:
    settings = settings if settings is not None else get_settings()
    return (
        settings.get(source_setting_key(model_id), "").strip()
        or _env(str(spec.get("url_env", "")))
        or str(spec.get("default_url", "")).strip()
    )


def _configured_url_source(model_id: str, spec: dict, settings: dict | None = None) -> str:
    settings = settings if settings is not None else get_settings()
    if settings.get(source_setting_key(model_id), "").strip():
        return "settings"
    if _env(str(spec.get("url_env", ""))):
        return "env"
    if str(spec.get("default_url", "")).strip():
        return "default"
    return ""


def _configured_sha256(model_id: str, spec: dict, settings: dict | None = None) -> str:
    settings = settings if settings is not None else get_settings()
    return (
        settings.get(sha256_setting_key(model_id), "").strip()
        or _env(str(spec.get("sha256_env", "")))
        or str(spec.get("sha256", "")).strip()
    )


def _package_path(path: Path, spec: dict) -> Path:
    # Multi-file archives name their entry point; fixed snapshots name a directory.
    if spec.get("kind") == "archive" and spec.get("required_files"):
        root = model_root().resolve()
        if path.parent != root and path == root / str(spec["path"]):
            return path.parent
    return path


def _model_status(model_id: str, spec: dict, settings: dict | None = None) -> dict:
    settings = settings if settings is not None else get_settings()
    path = _safe_path(str(spec["path"]))
    if spec.get("command") == "faster-whisper":
        path = _whisper_directory(spec["model"])
    downloadable = spec.get("kind") in {"file", "archive"}
    url = _configured_url(model_id, spec, settings) if downloadable else ""
    url_source = _configured_url_source(model_id, spec, settings) if downloadable else ""
    sha256 = _configured_sha256(model_id, spec, settings) if downloadable else ""
    present = _is_present(path, str(spec["kind"]))
    package = _package_path(path, spec)
    bytes_used = _dir_size(package)
    size_note = ""
    missing_files = _missing_required_files(package, spec)
    if spec.get("required_files"):
        present = not missing_files
        ready_note = "complete model archive" if spec.get("kind") == "archive" else "complete controlled snapshot"
        size_note = ready_note if present else f"missing {len(missing_files)} required files"
    if spec["kind"] == "runtime-cache" and spec.get("command") in {"openclip", "faster-whisper"}:
        bytes_used, size_note = _runtime_cache_size(spec)
        present = _marker_path(model_id).exists() and bytes_used > 0
    status = "ready" if present else ("needs_url" if downloadable and not url else "missing")
    return {
        "id": model_id,
        "name": spec["name"],
        "category": spec["category"],
        "kind": spec["kind"],
        "description": spec["description"],
        "description_zh": spec.get("description_zh", ""),
        "recommended": bool(spec.get("recommended")),
        "path": str(path),
        "status": status,
        "present": present,
        "bytes": bytes_used,
        "size_note": size_note,
        "missing_files": missing_files,
        "url_env": spec.get("url_env", ""),
        "url_configured": bool(url),
        "url_source": url_source,
        "source_url": _redact_url(url),
        "source_editable": downloadable,
        "official_url": spec.get("official_url", ""),
        "sha256_env": spec.get("sha256_env", ""),
        "sha256": sha256,
    }


def clip_label(settings, strong=False):
    prefix = "openclip_strong_" if strong else "openclip_"
    name = settings.get(prefix+"model") or _env(prefix.upper()+"MODEL", "ViT-SO400M-14-SigLIP2-378" if strong else "ViT-L-16-SigLIP2-256")
    pretrained = settings.get(prefix+"pretrained") or _env(prefix.upper()+"PRETRAINED","webli")
    return f"openclip:{name}:{pretrained}"


def clip_models():
    return {f"openclip:{spec['model']}:{spec['pretrained']}":mid for mid,spec in MODEL_REGISTRY.items()
            if spec.get("command")=="openclip"}


def known_clip_labels(settings):
    return set(clip_models()) | {clip_label(settings),clip_label(settings,True)}


def model_catalog() -> dict:
    from .sources import configured_roots
    root = model_root()
    settings = get_settings()
    active = clip_label(settings)
    registry = clip_models()
    selected = registry.get(active)
    models = [_model_status(mid,spec,settings=settings) for mid,spec in MODEL_REGISTRY.items()]
    for model in models:
        if MODEL_REGISTRY[model["id"]].get("command")=="openclip":
            model["recommended"] = model["id"]==selected
    with connect() as conn:
        counts = dict(conn.execute("""SELECT e.model,count(DISTINCT e.media_id)
            FROM media_embeddings e JOIN media_items m ON m.id=e.media_id
            WHERE e.kind='clip_image' AND m.root=? AND m.risk_state='normal'
            AND m.missing_since IS NULL GROUP BY e.model""",(configured_roots(settings)[1],)))
        total = conn.execute("""SELECT count(*) FROM media_items
            WHERE root=? AND risk_state='normal' AND missing_since IS NULL""",(configured_roots(settings)[1],)).fetchone()[0]
    return {
        "visual_model_id": selected,
        "visual_model": active,
        "visual_strong_model": clip_label(settings, True),
        "visual_encoders": registry,
        "visual_index": {"total":total,"active":counts.get(active,0),"by_model":counts},
        "root": str(root),
        "manifest_url": _redact_url(settings.get("model_manifest_url", "").strip() or _env("MODEL_MANIFEST_URL")),
        "models": models,
    }


def delete_model(model_id: str) -> dict:
    spec = MODEL_REGISTRY.get(model_id)
    if not spec:
        raise ValueError("Unknown model")
    target = model_root() / str(spec["path"])
    if spec.get("command") == "faster-whisper":
        target = _whisper_directory(spec["model"])
        if target != model_root() / spec["path"]:
            raise ValueError("Refusing to delete a custom Whisper cache")
    path = _managed_path(target)
    marker = _managed_path(model_root() / ".tgmm-models" / f"{model_id}.ready")
    if spec["kind"] == "runtime-cache" and spec.get("command") == "openclip":
        deleted = False
        if marker.exists():
            marker.unlink()
            deleted = True
        return {"ok": True, "deleted": deleted, "path": str(path), "note": "shared runtime cache kept; readiness marker removed"}
    if spec["kind"] == "runtime-cache" and spec.get("command") == "faster-whisper":
        deleted = False
        root_resolved = model_root().resolve()
        if path.exists() and path != root_resolved and path != root_resolved / "whisper":
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            deleted = True
        if marker.exists():
            marker.unlink()
            deleted = True
        return {"ok": True, "deleted": deleted, "path": str(path), "note": "dedicated faster-whisper directory removed"}
    target = _package_path(path, spec)
    if spec.get("kind") == "archive" and spec.get("required_files") and target == path:
        raise RuntimeError("Refusing to delete an indirect or shared model directory")
    if not target.exists():
        return {"ok": True, "deleted": False, "path": str(target)}
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    if marker.exists():
        marker.unlink()
    return {"ok": True, "deleted": True, "path": str(target)}


def _progress(stage: str, processed: int, total: int, current: str = "") -> None:
    pct = int(processed / total * 100) if total else 0
    print(
        "TGMM_PROGRESS "
        + json.dumps(
            {
                "stage": stage,
                "processed": processed,
                "total": total,
                "progress": max(0, min(99, pct)),
                "current": current,
                "message": f"{stage}: {processed}/{total}",
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


def _cancelled() -> bool:
    cancel = os.environ.get("TGMM_CANCEL_FILE", "")
    return bool(cancel and Path(cancel).exists())


def _verify_sha256(path: Path, expected: str) -> None:
    if not expected:
        return
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    if actual.lower() != expected.lower():
        raise RuntimeError(f"sha256 mismatch for {path.name}: expected {expected}, got {actual}")


def _download_configuration(model_id: str, spec: dict, settings: dict) -> tuple[str, str]:
    url = _configured_url(model_id, spec, settings)
    if not url:
        raise RuntimeError(f"No source URL configured for {model_id}; set it in the Web Models page, then pull again")
    sha256 = _configured_sha256(model_id, spec, settings)
    source = _configured_url_source(model_id, spec, settings)
    if source == "settings" and _env_bool("MODEL_REQUIRE_SHA256_CUSTOM", True) and not sha256:
        raise RuntimeError(f"A SHA256 checksum is required for the custom source configured for {model_id}")
    validate_download_url(url)
    return url, sha256


def _download_file(model_id: str, spec: dict) -> dict:
    settings = get_settings()
    url, sha256 = _download_configuration(model_id, spec, settings)
    path = _safe_path(str(spec["path"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    try:
        _stream_download(url, part, path.name)
        _verify_sha256(part, sha256)
        part.replace(path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    _progress("model-download", 1, 1, path.name)
    return {"ok": True, "model": model_id, "path": str(path), "bytes": path.stat().st_size}


def _download_archive(model_id: str, spec: dict) -> dict:
    settings = get_settings()
    url, sha256 = _download_configuration(model_id, spec, settings)
    path = _safe_path(str(spec["path"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    member_name = str(spec.get("archive_member") or "").strip()
    limit = max_download_bytes()
    with TemporaryDirectory(prefix="tgmm_model_") as tmpdir:
        archive = Path(tmpdir) / "model-archive.tar.gz"
        _stream_download(url, archive, archive.name)
        _verify_sha256(archive, sha256)
        with tarfile.open(archive, "r:gz") as tar:
            if member_name:
                selected = None
                for member in tar.getmembers():
                    if Path(member.name).name == member_name and member.isfile():
                        selected = member
                        break
                if selected is None:
                    raise RuntimeError(f"{member_name} not found in downloaded archive")
                extracted = tar.extractfile(selected)
                if extracted is None:
                    raise RuntimeError(f"Unable to extract {member_name}")
                part = path.with_suffix(path.suffix + ".part")
                try:
                    with part.open("wb") as fh:
                        _copy_limited(extracted, fh, limit)
                    part.chmod(0o755)
                    part.replace(path)
                except BaseException:
                    part.unlink(missing_ok=True)
                    raise
                _progress("model-download", 1, 1, path.name)
                return {"ok": True, "model": model_id, "path": str(path), "bytes": path.stat().st_size}

            target_dir = path.parent
            if target_dir == model_root().resolve() or path != model_root().resolve() / spec["path"]:
                raise RuntimeError("Refusing to replace an indirect or shared model directory")
            staging = Path(mkdtemp(prefix=f".{target_dir.name}.part-", dir=target_dir.parent))
            try:
                file_entries: list[tuple[tarfile.TarInfo, tuple[str, ...]]] = []
                for member in tar.getmembers():
                    if member.issym() or member.islnk():
                        raise RuntimeError(f"Archive contains unsupported link entry: {member.name}")
                    raw_path = Path(member.name)
                    if raw_path.is_absolute() or ".." in raw_path.parts:
                        raise RuntimeError(f"Archive contains unsafe path: {member.name}")
                    if not member.isfile():
                        continue
                    parts = tuple(part for part in raw_path.parts if part not in ("", "."))
                    if not parts:
                        continue
                    file_entries.append((member, parts))
                if not file_entries:
                    raise RuntimeError("Downloaded archive contains no regular files")
                first_parts = {parts[0] for _, parts in file_entries}
                strip_top = len(first_parts) == 1 and all(len(parts) > 1 for _, parts in file_entries)
                extracted_total = 0
                for member, parts in file_entries:
                    rel_parts = parts[1:] if strip_top else parts
                    dest = (staging / Path(*rel_parts)).resolve()
                    if not dest.is_relative_to(staging.resolve()):
                        raise RuntimeError(f"Archive entry escapes staging directory: {member.name}")
                    extracted = tar.extractfile(member)
                    if extracted is None:
                        raise RuntimeError(f"Unable to extract {member.name}")
                    remaining = limit - extracted_total
                    if remaining <= 0:
                        raise RuntimeError(f"Extracted model exceeds configured limit of {limit} bytes")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with dest.open("wb") as fh:
                        extracted_total += _copy_limited(extracted, fh, remaining)
                expected_file = staging / path.name
                if not expected_file.is_file() or expected_file.stat().st_size <= 0:
                    raise RuntimeError(f"{path.name} not found in downloaded archive")
                missing = _missing_required_files(staging, MODEL_REGISTRY.get(model_id, spec))
                if missing:
                    raise RuntimeError(f"Model archive is incomplete; missing {', '.join(missing)}")
                backup = target_dir.with_name(f".{target_dir.name}.backup")
                if backup.exists() or backup.is_symlink():
                    raise RuntimeError("Previous model backup exists; inspect before retrying")
                if target_dir.exists():
                    target_dir.replace(backup)
                try:
                    staging.replace(target_dir)
                except BaseException:
                    if backup.exists() and not target_dir.exists():
                        backup.replace(target_dir)
                    raise
                if backup.exists():
                    if backup.is_dir():
                        shutil.rmtree(backup)
                    else:
                        backup.unlink()
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise
    _progress("model-download", 1, 1, path.name)
    return {"ok": True, "model": model_id, "path": str(path), "bytes": _dir_size(target_dir)}


def _download_fixed_snapshot(model_id: str, spec: dict) -> dict:
    repo_id = str(spec.get("repo_id") or "")
    revision = str(spec.get("revision") or "main")
    if repo_id != "onnx-community/bge-small-zh-v1.5-ONNX":
        raise RuntimeError("Unsupported controlled snapshot repository")
    files = [str(item) for item in spec.get("snapshot_files") or []]
    if not files:
        raise RuntimeError("Controlled snapshot has no configured files")
    path = _safe_path(str(spec["path"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.snapshot.part")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    downloaded = 0
    try:
        for index, relative in enumerate(files, start=1):
            relative_path = Path(relative)
            if relative_path.is_absolute() or ".." in relative_path.parts:
                raise RuntimeError("Unsafe controlled snapshot path")
            target = staging / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            encoded_path = "/".join(urllib.parse.quote(part, safe="") for part in relative_path.parts)
            url = f"https://huggingface.co/{repo_id}/resolve/{urllib.parse.quote(revision, safe='')}/{encoded_path}"
            remaining = max_download_bytes() - downloaded
            if remaining <= 0:
                raise RuntimeError(f"Model snapshot exceeds configured limit of {max_download_bytes()} bytes")
            downloaded += _stream_download(url, target, relative, byte_limit=remaining)
            _progress("model-download", index, len(files), relative)
        missing = _missing_required_files(staging, spec)
        if missing:
            raise RuntimeError(f"Controlled snapshot is incomplete; missing {', '.join(missing)}")
        backup = path.with_name(f".{path.name}.snapshot.backup")
        if backup.exists():
            if backup.is_dir():
                shutil.rmtree(backup)
            else:
                backup.unlink()
        if path.exists():
            path.replace(backup)
        try:
            staging.replace(path)
        except BaseException:
            if backup.exists() and not path.exists():
                backup.replace(path)
            raise
        if backup.exists():
            if backup.is_dir():
                shutil.rmtree(backup)
            else:
                backup.unlink()
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    marker = _marker_path(model_id)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps({"model": model_id, "repo_id": repo_id, "revision": revision, "created_at": time.time()}, ensure_ascii=False),
        encoding="utf-8",
    )
    _progress("model-download", 1, 1, model_id)
    return {"ok": True, "model": model_id, "path": str(path), "bytes": _dir_size(path)}


def _run_cache_command(model_id: str, spec: dict) -> dict:
    root = model_root()
    root.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.setdefault("MODEL_ROOT", str(root))
    env.setdefault("TORCH_HOME", str(root / "torch"))
    env.setdefault("HF_HOME", str(root / "huggingface"))
    env.setdefault("XDG_CACHE_HOME", str(root / "cache"))
    env.setdefault("INSIGHTFACE_HOME", str(root / "insightface"))
    command = spec["command"]
    if command == "openclip":
        code = (
            "import open_clip\n"
            f"print('downloading {spec['model']} {spec['pretrained']}', flush=True)\n"
            f"open_clip.get_tokenizer({spec['model']!r})\n"
            f"open_clip.create_model_and_transforms({spec['model']!r}, pretrained={spec['pretrained']!r}, device='cpu')\n"
            "print('ok', flush=True)\n"
        )
    elif command == "insightface":
        code = (
            "from insightface.app import FaceAnalysis\n"
            "import os\n"
            "root=os.environ.get('INSIGHTFACE_HOME','/models/insightface')\n"
            "print('downloading insightface buffalo_l', flush=True)\n"
            "app=FaceAnalysis(name='buffalo_l', root=root, providers=['CPUExecutionProvider'])\n"
            "app.prepare(ctx_id=-1, det_size=(640,640))\n"
            "print('ok', flush=True)\n"
        )
    elif command == "faster-whisper":
        env["TGMM_WHISPER_DOWNLOAD_DIR"] = str(_managed_path(_whisper_directory(spec["model"])))
        code = (
            "from faster_whisper import WhisperModel\n"
            "import os\n"
            "root=os.environ['TGMM_WHISPER_DOWNLOAD_DIR']\n"
            "os.makedirs(root, exist_ok=True)\n"
            f"print('downloading faster-whisper {spec['model']}', flush=True)\n"
            f"WhisperModel({spec['model']!r}, device='cpu', compute_type='int8', download_root=root)\n"
            "print('ok', flush=True)\n"
        )
    else:
        raise RuntimeError(f"Unsupported model cache command: {command}")
    _progress("model-download", 0, 1, model_id)
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", code],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
    )
    stdout = ""
    stderr = ""
    while True:
        try:
            out, err = proc.communicate(timeout=0.5)
            stdout += out or ""
            stderr += err or ""
            break
        except subprocess.TimeoutExpired:
            if not _cancelled():
                continue
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                proc.terminate()
            try:
                out, err = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    proc.kill()
                out, err = proc.communicate()
            stdout += out or ""
            stderr += (err or "") + "\ncancelled"
            print(stdout, end="", flush=True)
            print(stderr, end="", flush=True)
            _progress("model-download", 0, 1, f"{model_id} cancelled")
            return {"ok": False, "cancelled": True, "model": model_id, "path": str(_safe_path(str(spec["path"]))), "stdout": stdout[-4000:], "stderr": stderr[-4000:]}
    print(stdout, end="", flush=True)
    if proc.returncode != 0:
        print(stderr, end="", flush=True)
        raise RuntimeError(f"{model_id} download failed with exit {proc.returncode}")
    marker = _marker_path(model_id)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"model": model_id, "created_at": time.time()}, ensure_ascii=False), encoding="utf-8")
    _progress("model-download", 1, 1, model_id)
    return {"ok": True, "model": model_id, "path": str(_safe_path(str(spec["path"]))), "stdout": stdout[-4000:]}


def pull_model(model_id: str) -> dict:
    spec = MODEL_REGISTRY.get(model_id)
    if not spec:
        raise ValueError("Unknown model")
    if spec["kind"] == "file":
        return _download_file(model_id, spec)
    if spec["kind"] == "archive":
        return _download_archive(model_id, spec)
    if spec.get("command") == "fixed-snapshot":
        return _download_fixed_snapshot(model_id, spec)
    return _run_cache_command(model_id, spec)
