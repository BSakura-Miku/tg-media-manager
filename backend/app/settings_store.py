from __future__ import annotations

import os
import re
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel

from .auth import env_bool
from .db import get_settings, save_settings

ALLOWED_SENSEVOICE_BINS = {
    "llama-sensevoice",
    "llama-funasr-sensevoice",
    "/usr/local/bin/llama-sensevoice",
    "/usr/local/bin/llama-funasr-sensevoice",
}


def custom_asr_command_allowed() -> bool:
    return env_bool("APP_LOCAL_ONLY", False) or env_bool("ALLOW_CUSTOM_ASR_COMMAND", False)


def validate_sensevoice_bin(binary: str) -> str:
    candidate = (binary or "llama-sensevoice").strip()
    if custom_asr_command_allowed():
        return candidate
    if candidate in ALLOWED_SENSEVOICE_BINS:
        return candidate
    if candidate.startswith("/opt/venv/bin/") or candidate.startswith("/models/"):
        try:
            resolved = str(Path(candidate).resolve())
        except OSError:
            resolved = ""
        if resolved.startswith("/opt/venv/bin/") or resolved.startswith("/models/"):
            return candidate
    raise HTTPException(
        status_code=400,
        detail="Custom SenseVoice binary path is disabled unless APP_LOCAL_ONLY=true or ALLOW_CUSTOM_ASR_COMMAND=true",
    )


def validate_sensevoice_command(command: str) -> str:
    cleaned = (command or "").strip()
    if not cleaned:
        return ""
    if not custom_asr_command_allowed():
        raise HTTPException(
            status_code=400,
            detail="Custom sensevoice_gguf_command is disabled unless APP_LOCAL_ONLY=true or ALLOW_CUSTOM_ASR_COMMAND=true",
        )
    return cleaned


class SettingsRequest(BaseModel):
    media_root: str
    output_root: str = ""
    source_dirs: str = ""
    language: str = "zh-CN"
    compute_device: str = "auto"
    ffmpeg_hwaccel: str = "auto"
    openvino_device: str = "GPU"
    openclip_model: str = "ViT-L-16-SigLIP2-256"
    openclip_pretrained: str = "webli"
    openclip_strong_model: str = "ViT-SO400M-14-SigLIP2-378"
    openclip_strong_pretrained: str = "webli"
    openclip_strong_threshold: float = 0.62
    openclip_strong_low_conf_only: bool = True
    vision_multitag_threshold: float = 0.24
    vision_multitag_max: int = 8
    bge_subtitle_autotag: bool = True
    face_author_threshold: float = 0.68
    enable_perceptual_hash: bool = True
    similarity_visual_threshold: float = 0.96
    similarity_keep_strategy: str = "quality"
    face_providers: str = "OpenVINOExecutionProvider,CPUExecutionProvider"
    whisper_device: str = "cpu"
    whisper_model: str = "medium"
    whisper_compute_type: str = "int8"
    whisper_beam_size: int = 5
    whisper_language: str = ""
    whisper_initial_prompt: str = ""
    asr_engine: str = "auto"
    transcript_engine: str = "auto"
    subtitle_max_chars: int = 24
    subtitle_max_seconds: float = 7.0
    subtitle_min_seconds: float = 0.8
    subtitle_max_gap: float = 0.8
    audio_tag_mode: str = "sensevoice-sample"
    audio_tag_sample_seconds: int = 30
    sensevoice_gguf_bin: str = "llama-sensevoice"
    sensevoice_gguf_model: str = "/models/sensevoice/SenseVoiceSmall.gguf"
    sensevoice_gguf_command: str = ""
    frame_workers: int = 1
    frames_per_video: int = 3
    frame_checkpoint_every: int = 100
    transcribe_max_seconds: int = 0
    monitor_enabled: bool = False
    monitor_dirs: str = ""
    monitor_interval_minutes: int = 10
    monitor_workflow: str = "workflow-new-downloads"
    vlm_api_url: str = ""
    vlm_model: str = ""
    vlm_translate_queries: bool = False


def default_settings() -> dict:
    settings = get_settings()
    media = settings.get("media_root") or os.environ.get("MEDIA_ROOT", "/media")
    output = settings.get("output_root") or os.environ.get("MEDIA_OUTPUT_ROOT") or media
    monitor_interval = settings.get("monitor_interval_minutes") or os.environ.get("MONITOR_INTERVAL_MINUTES", "10")
    try:
        monitor_interval_value = max(1, min(1440, int(monitor_interval)))
    except ValueError:
        monitor_interval_value = 10

    def setting_int(key: str, env_key: str, default: int, low: int, high: int) -> int:
        try:
            value = int(settings.get(key) or os.environ.get(env_key, str(default)))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    def setting_float(key: str, env_key: str, default: float, low: float, high: float) -> float:
        try:
            value = float(settings.get(key) or os.environ.get(env_key, str(default)))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    return {
        "media_root": media,
        "output_root": output,
        "source_dirs": settings.get("source_dirs") or os.environ.get("MEDIA_SOURCE_DIRS", ""),
        "language": settings.get("language") or os.environ.get("APP_LANGUAGE", "zh-CN"),
        "compute_device": settings.get("compute_device") or os.environ.get("COMPUTE_DEVICE", "auto"),
        "ffmpeg_hwaccel": settings.get("ffmpeg_hwaccel") or os.environ.get("FFMPEG_HWACCEL", "auto"),
        "openvino_device": settings.get("openvino_device") or os.environ.get("OPENVINO_DEVICE", "GPU"),
        "openclip_model": settings.get("openclip_model") or os.environ.get("OPENCLIP_MODEL", "ViT-L-16-SigLIP2-256"),
        "openclip_pretrained": settings.get("openclip_pretrained") or os.environ.get("OPENCLIP_PRETRAINED", "webli"),
        "openclip_strong_model": settings.get("openclip_strong_model") or os.environ.get("OPENCLIP_STRONG_MODEL", "ViT-SO400M-14-SigLIP2-378"),
        "openclip_strong_pretrained": settings.get("openclip_strong_pretrained") or os.environ.get("OPENCLIP_STRONG_PRETRAINED", "webli"),
        "openclip_strong_threshold": setting_int("openclip_strong_threshold_pct", "OPENCLIP_STRONG_THRESHOLD_PCT", 62, 1, 99) / 100,
        "openclip_strong_low_conf_only": (settings.get("openclip_strong_low_conf_only") or os.environ.get("OPENCLIP_STRONG_LOW_CONF_ONLY", "true")).lower() in {"1", "true", "yes", "on"},
        "vision_multitag_threshold": setting_float("vision_multitag_threshold", "VISION_MULTITAG_THRESHOLD", 0.24, 0.10, 0.80),
        "vision_multitag_max": setting_int("vision_multitag_max", "VISION_MULTITAG_MAX", 8, 2, 20),
        "bge_subtitle_autotag": (settings.get("bge_subtitle_autotag") or os.environ.get("BGE_SUBTITLE_AUTOTAG", "true")).lower() in {"1", "true", "yes", "on"},
        "face_author_threshold": setting_float("face_author_threshold", "FACE_AUTHOR_THRESHOLD", 0.68, 0.40, 0.95),
        "enable_perceptual_hash": (settings.get("enable_perceptual_hash") or os.environ.get("ENABLE_PERCEPTUAL_HASH", "true")).lower() in {"1", "true", "yes", "on"},
        "similarity_visual_threshold": setting_float("similarity_visual_threshold", "SIMILARITY_VISUAL_THRESHOLD", 0.96, 0.85, 0.99),
        "similarity_keep_strategy": settings.get("similarity_keep_strategy") if settings.get("similarity_keep_strategy") in {"quality", "size"} else "quality",
        "face_providers": settings.get("face_providers") or os.environ.get("FACE_PROVIDERS", "OpenVINOExecutionProvider,CPUExecutionProvider"),
        "whisper_device": settings.get("whisper_device") or os.environ.get("WHISPER_DEVICE", "cpu"),
        "whisper_model": settings.get("whisper_model") or os.environ.get("WHISPER_MODEL", "medium"),
        "whisper_compute_type": settings.get("whisper_compute_type") or os.environ.get("WHISPER_COMPUTE_TYPE", "int8"),
        "whisper_beam_size": setting_int("whisper_beam_size", "WHISPER_BEAM_SIZE", 5, 1, 10),
        "whisper_language": settings.get("whisper_language") or os.environ.get("WHISPER_LANGUAGE", ""),
        "whisper_initial_prompt": settings.get("whisper_initial_prompt") or os.environ.get("WHISPER_INITIAL_PROMPT", ""),
        "asr_engine": settings.get("asr_engine") or os.environ.get("ASR_ENGINE", "auto"),
        "transcript_engine": settings.get("transcript_engine") or os.environ.get("TRANSCRIPT_ENGINE", settings.get("asr_engine") or os.environ.get("ASR_ENGINE", "auto")),
        "subtitle_max_chars": setting_int("subtitle_max_chars", "SUBTITLE_MAX_CHARS", 24, 8, 80),
        "subtitle_max_seconds": setting_float("subtitle_max_seconds", "SUBTITLE_MAX_SECONDS", 7.0, 1.0, 20.0),
        "subtitle_min_seconds": setting_float("subtitle_min_seconds", "SUBTITLE_MIN_SECONDS", 0.8, 0.4, 4.0),
        "subtitle_max_gap": setting_float("subtitle_max_gap", "SUBTITLE_MAX_GAP", 0.8, 0.1, 5.0),
        "audio_tag_mode": settings.get("audio_tag_mode") or os.environ.get("AUDIO_TAG_MODE", "sensevoice-sample"),
        "audio_tag_sample_seconds": setting_int("audio_tag_sample_seconds", "AUDIO_TAG_SAMPLE_SECONDS", 30, 0, 3600),
        "sensevoice_gguf_bin": settings.get("sensevoice_gguf_bin") or os.environ.get("SENSEVOICE_GGUF_BIN", "llama-sensevoice"),
        "sensevoice_gguf_model": settings.get("sensevoice_gguf_model") or os.environ.get("SENSEVOICE_GGUF_MODEL", "/models/sensevoice/SenseVoiceSmall.gguf"),
        "sensevoice_gguf_command": settings.get("sensevoice_gguf_command") or os.environ.get("SENSEVOICE_GGUF_COMMAND", ""),
        "frame_workers": setting_int("frame_workers", "FRAME_WORKERS", 1, 1, 16),
        "frames_per_video": setting_int("frames_per_video", "FRAMES_PER_VIDEO", 3, 1, 12),
        "frame_checkpoint_every": setting_int("frame_checkpoint_every", "FRAME_CHECKPOINT_EVERY", 100, 10, 1000),
        "transcribe_max_seconds": setting_int("transcribe_max_seconds", "TRANSCRIBE_MAX_SECONDS", 0, 0, 86400),
        "monitor_enabled": (settings.get("monitor_enabled") or os.environ.get("MONITOR_ENABLED", "false")).lower() in {"1", "true", "yes", "on"},
        "monitor_dirs": settings.get("monitor_dirs") or os.environ.get("MONITOR_DIRS", ""),
        "monitor_interval_minutes": monitor_interval_value,
        "monitor_workflow": settings.get("monitor_workflow") if settings.get("monitor_workflow") in {"workflow-new-downloads", "workflow-ingest-ai"} else "workflow-new-downloads",
        "vlm_api_url": settings.get("vlm_api_url") or os.environ.get("VLM_API_URL", ""),
        "vlm_translate_queries": settings.get("vlm_translate_queries") == "true",
        "vlm_model": settings.get("vlm_model") or os.environ.get("VLM_MODEL", ""),
        "monitor_last_signature": settings.get("monitor_last_signature", ""),
        "monitor_last_job_id": settings.get("monitor_last_job_id", ""),
        "monitor_last_checked_at": settings.get("monitor_last_checked_at", ""),
        "browse_roots": [item for item in os.environ.get("BROWSE_ROOTS", "/media,/library,/incoming").split(",") if item],
    }


def clean_path_value(value: str) -> str:
    value = value.strip()
    if not value.startswith("/"):
        raise HTTPException(status_code=400, detail="Path must be an absolute container path")
    return str(Path(value))


def path_in_allowed_roots(path: Path) -> bool:
    roots = [Path(item) for item in default_settings()["browse_roots"]]
    try:
        resolved = path.resolve()
    except Exception:
        resolved = path
    for root in roots:
        try:
            root_resolved = root.resolve()
        except Exception:
            root_resolved = root
        if resolved == root_resolved or root_resolved in resolved.parents:
            return True
    return False


def persist_settings(req: SettingsRequest) -> dict:
    media = clean_path_value(req.media_root)
    output = clean_path_value(req.output_root or req.media_root)
    if not path_in_allowed_roots(Path(media)) or not path_in_allowed_roots(Path(output)):
        raise HTTPException(status_code=400, detail="Path is outside configured browse roots")
    language = req.language if req.language in {"en", "zh-CN"} else "zh-CN"
    compute_device = req.compute_device if req.compute_device in {"auto", "gpu", "cpu"} else "auto"
    ffmpeg_hwaccel = req.ffmpeg_hwaccel if req.ffmpeg_hwaccel in {"auto", "none", "vaapi", "qsv"} else "auto"
    openvino_device = req.openvino_device if req.openvino_device in {"AUTO", "GPU", "CPU"} else "GPU"
    openclip_model = (req.openclip_model or "ViT-L-16-SigLIP2-256").strip()
    openclip_pretrained = (req.openclip_pretrained or "webli").strip()
    openclip_strong_model = (req.openclip_strong_model or "ViT-SO400M-14-SigLIP2-378").strip()
    openclip_strong_pretrained = (req.openclip_strong_pretrained or "webli").strip()
    try:
        openclip_strong_threshold = max(0.01, min(0.99, float(req.openclip_strong_threshold or 0.62)))
    except (TypeError, ValueError):
        openclip_strong_threshold = 0.62
    face_providers = req.face_providers if req.face_providers in {"OpenVINOExecutionProvider,CPUExecutionProvider", "CPUExecutionProvider"} else "OpenVINOExecutionProvider,CPUExecutionProvider"
    whisper_device = req.whisper_device if req.whisper_device in {"cpu", "cuda"} else "cpu"
    whisper_model = req.whisper_model if req.whisper_model in {"tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"} else "medium"
    whisper_compute_type = req.whisper_compute_type if req.whisper_compute_type in {"int8", "int8_float16", "float16", "float32"} else "int8"
    whisper_beam_size = str(max(1, min(10, int(req.whisper_beam_size or 5))))
    whisper_language = (req.whisper_language or "").strip().lower()
    if whisper_language and not re.fullmatch(r"[a-z]{2,3}", whisper_language):
        raise HTTPException(status_code=400, detail="Whisper language must be an ISO language code or empty")
    whisper_initial_prompt = (req.whisper_initial_prompt or "").strip()[:500]
    asr_engine = req.asr_engine if req.asr_engine in {"auto", "sensevoice-gguf", "sensevoice", "faster-whisper", "whisper"} else "auto"
    if asr_engine == "sensevoice":
        asr_engine = "sensevoice-gguf"
    if asr_engine == "whisper":
        asr_engine = "faster-whisper"
    transcript_engine = req.transcript_engine if req.transcript_engine in {"auto", "funasr-nano-onnx", "funasr-nano", "sensevoice-gguf", "sensevoice", "faster-whisper", "stable-faster-whisper", "stable-whisper", "stable-ts", "whisper"} else asr_engine
    if transcript_engine == "sensevoice":
        transcript_engine = "sensevoice-gguf"
    if transcript_engine == "whisper":
        transcript_engine = "faster-whisper"
    if transcript_engine in {"stable-whisper", "stable-ts"}:
        transcript_engine = "stable-faster-whisper"
    if transcript_engine == "funasr-nano":
        transcript_engine = "funasr-nano-onnx"
    audio_tag_mode = (
        req.audio_tag_mode
        if req.audio_tag_mode in {"off", "sensevoice-sample", "sensevoice-multipoint", "sensevoice-full"}
        else "sensevoice-sample"
    )
    sensevoice_gguf_bin = validate_sensevoice_bin(req.sensevoice_gguf_bin)
    sensevoice_gguf_model = (req.sensevoice_gguf_model or "/models/sensevoice/SenseVoiceSmall.gguf").strip()
    if sensevoice_gguf_model and not sensevoice_gguf_model.startswith("/"):
        raise HTTPException(status_code=400, detail="SenseVoice model path must be an absolute container path")
    sensevoice_gguf_command = validate_sensevoice_command(req.sensevoice_gguf_command)

    def clamp_int(value, default: int, low: int, high: int) -> str:
        try:
            parsed = int(value or default)
        except (TypeError, ValueError):
            parsed = default
        return str(max(low, min(high, parsed)))

    def clamp_float(value, default: float, low: float, high: float) -> str:
        try:
            parsed = float(value if value is not None else default)
        except (TypeError, ValueError):
            parsed = default
        return f"{max(low, min(high, parsed)):.2f}"

    vision_multitag_threshold = clamp_float(req.vision_multitag_threshold, 0.24, 0.10, 0.80)
    vision_multitag_max = clamp_int(req.vision_multitag_max, 8, 2, 20)
    face_author_threshold = clamp_float(req.face_author_threshold, 0.68, 0.40, 0.95)
    similarity_visual_threshold = clamp_float(req.similarity_visual_threshold, 0.96, 0.85, 0.99)
    similarity_keep_strategy = req.similarity_keep_strategy if req.similarity_keep_strategy in {"quality", "size"} else "quality"
    monitor_workflow = req.monitor_workflow if req.monitor_workflow in {"workflow-new-downloads", "workflow-ingest-ai"} else "workflow-new-downloads"
    vlm_api_url = (req.vlm_api_url or "").strip()
    if vlm_api_url:
        from .vlm import validate_vlm_url

        try:
            vlm_api_url = validate_vlm_url(vlm_api_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    vlm_model = (req.vlm_model or "").strip()[:120]

    frame_workers = clamp_int(req.frame_workers, 1, 1, 16)
    frames_per_video = clamp_int(req.frames_per_video, 3, 1, 12)
    frame_checkpoint_every = clamp_int(req.frame_checkpoint_every, 100, 10, 1000)
    transcribe_max_seconds = clamp_int(req.transcribe_max_seconds, 0, 0, 86400)
    audio_tag_sample_seconds = clamp_int(req.audio_tag_sample_seconds, 30, 0, 3600)
    subtitle_max_chars = clamp_int(req.subtitle_max_chars, 24, 8, 80)
    subtitle_max_seconds = f"{max(1.0, min(20.0, float(req.subtitle_max_seconds or 7.0))):.2f}"
    subtitle_min_seconds = f"{max(0.4, min(4.0, float(req.subtitle_min_seconds or 0.8))):.2f}"
    subtitle_max_gap = f"{max(0.1, min(5.0, float(req.subtitle_max_gap or 0.8))):.2f}"
    source_dirs = ",".join(part.strip().strip("/") for part in req.source_dirs.split(",") if part.strip())
    monitor_dirs = ",".join(part.strip().strip("/") for part in req.monitor_dirs.split(",") if part.strip())
    try:
        interval_value = int(req.monitor_interval_minutes or 10)
    except (TypeError, ValueError):
        interval_value = 10
    interval = str(max(1, min(1440, interval_value)))
    save_settings({
        "media_root": media,
        "output_root": output,
        "source_dirs": source_dirs,
        "language": language,
        "compute_device": compute_device,
        "ffmpeg_hwaccel": ffmpeg_hwaccel,
        "openvino_device": openvino_device,
        "openclip_model": openclip_model,
        "openclip_pretrained": openclip_pretrained,
        "openclip_strong_model": openclip_strong_model,
        "openclip_strong_pretrained": openclip_strong_pretrained,
        "openclip_strong_threshold": f"{openclip_strong_threshold:.2f}",
        "openclip_strong_threshold_pct": str(int(round(openclip_strong_threshold * 100))),
        "openclip_strong_low_conf_only": "true" if req.openclip_strong_low_conf_only else "false",
        "vision_multitag_threshold": vision_multitag_threshold,
        "vision_multitag_max": vision_multitag_max,
        "bge_subtitle_autotag": "true" if req.bge_subtitle_autotag else "false",
        "face_author_threshold": face_author_threshold,
        "enable_perceptual_hash": "true" if req.enable_perceptual_hash else "false",
        "similarity_visual_threshold": similarity_visual_threshold,
        "similarity_keep_strategy": similarity_keep_strategy,
        "face_providers": face_providers,
        "whisper_device": whisper_device,
        "whisper_model": whisper_model,
        "whisper_compute_type": whisper_compute_type,
        "whisper_beam_size": whisper_beam_size,
        "whisper_language": whisper_language,
        "whisper_initial_prompt": whisper_initial_prompt,
        "asr_engine": asr_engine,
        "transcript_engine": transcript_engine,
        "subtitle_max_chars": subtitle_max_chars,
        "subtitle_max_seconds": subtitle_max_seconds,
        "subtitle_min_seconds": subtitle_min_seconds,
        "subtitle_max_gap": subtitle_max_gap,
        "audio_tag_mode": audio_tag_mode,
        "audio_tag_sample_seconds": audio_tag_sample_seconds,
        "sensevoice_gguf_bin": sensevoice_gguf_bin,
        "sensevoice_gguf_model": sensevoice_gguf_model,
        "sensevoice_gguf_command": sensevoice_gguf_command,
        "frame_workers": frame_workers,
        "frames_per_video": frames_per_video,
        "frame_checkpoint_every": frame_checkpoint_every,
        "transcribe_max_seconds": transcribe_max_seconds,
        "monitor_enabled": "true" if req.monitor_enabled else "false",
        "monitor_dirs": monitor_dirs,
        "monitor_interval_minutes": interval,
        "monitor_workflow": monitor_workflow,
        "vlm_api_url": vlm_api_url,
        "vlm_translate_queries": "true" if req.vlm_translate_queries else "false",
        "vlm_model": vlm_model,
    })
    return default_settings()
