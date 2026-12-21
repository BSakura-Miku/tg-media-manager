from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .db import connect
from .model_manager import funasr_model_ready, model_root, resolve_whisper_model_root
from .sources import output_root
from .subtitle_index import replace_chunks, timed_transcript_segments
from .subtitles import (
    contains_translation,
    normalize_language_code,
    regroup_word_segments,
    subtitle_quality_report,
)

SENSEVOICE_TOKEN_TAGS = {
    "HAPPY": ("voice_mood", "笑声愉悦", 0.76),
    "SAD": ("voice_mood", "哭腔低落", 0.72),
    "ANGRY": ("voice_mood", "强势命令", 0.70),
    "NEUTRAL": ("voice_mood", "普通对白", 0.60),
    "BGM": ("audio_event", "背景音乐", 0.82),
    "MUSIC": ("audio_event", "背景音乐", 0.82),
    "LAUGHTER": ("audio_event", "笑声", 0.86),
    "LAUGH": ("audio_event", "笑声", 0.86),
    "CRYING": ("audio_event", "哭声", 0.80),
    "COUGH": ("audio_event", "咳嗽", 0.76),
    "APPLAUSE": ("audio_event", "掌声", 0.72),
    "SNEEZE": ("audio_event", "喷嚏", 0.72),
}

LANGUAGE_TAGS = {
    "zh": "中文",
    "yue": "粤语",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
}

AUDIO_TEXT_RULES = [
    ("voice_mood", "撒娇", 0.72, ["哥哥", "不要嘛", "好不好嘛", "人家", "讨厌啦"]),
    ("voice_mood", "害羞", 0.68, ["害羞", "不好意思", "别看", "不要看"]),
    ("voice_mood", "挑逗", 0.72, ["想不想", "喜欢吗", "舒服吗", "乖", "听话"]),
    ("voice_mood", "低语耳语", 0.68, ["小声", "悄悄", "耳边"]),
    ("voice_style", "甜妹音", 0.62, ["哥哥", "呀", "嘛", "啦"]),
    ("voice_style", "成熟声线", 0.58, ["姐姐", "听话", "乖一点"]),
    ("voice_style", "软萌声线", 0.58, ["人家", "不要嘛", "好嘛"]),
    ("shooting_method", "自拍口播", 0.70, ["大家好", "今天", "视频", "直播"]),
    ("content_type", "剧情对白", 0.65, ["老师", "同学", "主人", "哥哥", "姐姐"]),
]


def clean_sensevoice_text(text: str) -> tuple[str, list[str]]:
    tokens = re.findall(r"<\|([^|<>]+)\|>", text)
    cleaned = re.sub(r"<\|[^|<>]+\|>", "", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, tokens


def audio_tags_for_transcript(text: str, language: str, source: str) -> list[dict]:
    cleaned, tokens = clean_sensevoice_text(text)
    lowered = cleaned.lower()
    tags: dict[tuple[str, str], dict] = {}
    if language:
        label = LANGUAGE_TAGS.get(language.lower(), language)
        tags[("voice_language", label)] = {
            "tag": label,
            "category": "voice_language",
            "confidence": 0.95,
            "source": source,
            "state": "confirmed",
        }
    for token in tokens:
        key = token.upper()
        language_key = token.lower()
        if language_key in LANGUAGE_TAGS:
            label = LANGUAGE_TAGS[language_key]
            tags[("voice_language", label)] = {
                "tag": label,
                "category": "voice_language",
                "confidence": 0.95,
                "source": source,
                "state": "confirmed",
            }
        if key in SENSEVOICE_TOKEN_TAGS:
            category, label, confidence = SENSEVOICE_TOKEN_TAGS[key]
            tags[(category, label)] = {
                "tag": label,
                "category": category,
                "confidence": confidence,
                "source": source,
                "state": "confirmed" if confidence >= 0.7 else "pending",
            }
    for category, label, confidence, words in AUDIO_TEXT_RULES:
        if any(word.lower() in lowered for word in words):
            tags[(category, label)] = {
                "tag": label,
                "category": category,
                "confidence": confidence,
                "source": source,
                "state": "confirmed" if confidence >= 0.7 else "pending",
            }
    if cleaned:
        tags[("audio_event", "有人声")] = {
            "tag": "有人声",
            "category": "audio_event",
            "confidence": 0.9,
            "source": source,
            "state": "confirmed",
        }
    else:
        has_bgm = any(tok.upper() in {"BGM", "MUSIC"} for tok in tokens)
        label = "纯背景音乐" if has_bgm else "无对白"
        tags[("audio_event", label)] = {
            "tag": label,
            "category": "audio_event",
            "confidence": 0.8,
            "source": source,
            "state": "confirmed",
        }
    return list(tags.values())


SUBTITLE_THEME_PROTOTYPES: list[tuple[str, str, str]] = [
    ("content_type", "剧情对白", "角色扮演 对白 台词 剧情 互动 对话"),
    ("shooting_method", "自拍口播", "大家好 今天 分享 视频 直播 欢迎 介绍"),
    ("voice_mood", "日常聊天", "聊天 说话 闲聊 生活 日常 开心 分享"),
    ("voice_mood", "撒娇互动", "撒娇 害羞 喜欢 乖 听话 亲密"),
    ("voice_mood", "低语耳语", "小声 悄悄 耳边 轻声 低语 安静"),
    ("scene_environment", "户外出行", "户外 外出 街上 公园 散步 旅行 车里"),
]


def subtitle_semantic_tags(text: str, source: str = "subtitle-semantic", threshold: float = 0.68) -> list[dict]:
    cleaned = (text or "").strip()
    if not cleaned or not configured_bool("BGE_SUBTITLE_AUTOTAG", True):
        return []
    try:
        from .search import bge_text_vector
        from .vectors import cosine_similarity

        text_vec = bge_text_vector(cleaned[:1500])
        if not text_vec:
            return []
        hits: list[dict] = []
        for category, label, proto_text in SUBTITLE_THEME_PROTOTYPES:
            pvec = bge_text_vector(proto_text)
            if not pvec or len(pvec) != len(text_vec):
                continue
            score = cosine_similarity(text_vec, pvec)
            if score >= threshold:
                hits.append({
                    "tag": label,
                    "category": category,
                    "confidence": round(min(0.95, score), 4),
                    "source": source,
                    "state": "confirmed" if score >= threshold + 0.08 else "pending",
                })
        return hits[:4]
    except Exception:
        return []


def configured_seconds(env_name: str, default: int = 0) -> int:
    value = (os.environ.get(env_name, str(default)) or str(default)).strip()
    try:
        return max(0, int(value))
    except ValueError:
        return default


def configured_int(env_name: str, default: int, low: int, high: int) -> int:
    value = (os.environ.get(env_name, str(default)) or str(default)).strip()
    try:
        return max(low, min(high, int(value)))
    except ValueError:
        return default


def configured_float(env_name: str, default: float, low: float, high: float) -> float:
    value = (os.environ.get(env_name, str(default)) or str(default)).strip()
    try:
        return max(low, min(high, float(value)))
    except ValueError:
        return default


def configured_bool(env_name: str, default: bool = False) -> bool:
    fallback = "true" if default else "false"
    return (os.environ.get(env_name, fallback) or fallback).strip().lower() in {"1", "true", "yes", "on"}


def cancel_requested() -> bool:
    cancel_file = os.environ.get("TGMM_CANCEL_FILE", "")
    return bool(cancel_file and Path(cancel_file).exists())


def run_cancelable_command(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.Popen(
        cmd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    while True:
        try:
            stdout, stderr = proc.communicate(timeout=0.5)
            return proc.returncode or 0, stdout or "", stderr or ""
        except subprocess.TimeoutExpired:
            if not cancel_requested():
                continue
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                proc.terminate()
            try:
                stdout, stderr = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    proc.kill()
                stdout, stderr = proc.communicate()
            return 130, stdout or "", (stderr or "") + "\ncancelled"


def extract_audio_wav(video: Path, wav: Path, max_seconds: int | None = None) -> tuple[bool, str]:
    cmd = ["ffmpeg", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000"]
    seconds = configured_seconds("TRANSCRIBE_MAX_SECONDS", 0) if max_seconds is None else max(0, int(max_seconds))
    if seconds > 0:
        cmd.extend(["-t", str(seconds)])
    cmd.append(str(wav))
    returncode, _stdout, stderr = run_cancelable_command(cmd)
    return returncode == 0 and wav.exists() and wav.stat().st_size > 0, stderr[-1000:]


def probe_media_duration(video: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(video),
    ]
    try:
        res = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        return max(0.0, float((res.stdout or "0").strip() or "0"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def build_multipoint_ffmpeg_command(
    video: Path,
    wav: Path,
    duration: float,
    sample_seconds: int = 15,
    points: int = 3,
) -> list[str]:
    safe_sample = max(5, int(sample_seconds))
    safe_points = max(1, min(5, int(points)))
    if duration <= safe_sample * safe_points + 15:
        return [
            "ffmpeg",
            "-y",
            "-i",
            str(video),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-t",
            str(safe_sample * safe_points),
            str(wav),
        ]
    offsets = [round((duration - safe_sample) * idx / max(1, safe_points - 1), 2) for idx in range(safe_points)]
    filter_parts = [
        f"[0:a]atrim=start={offset}:duration={safe_sample},asetpts=PTS-STARTPTS[a{idx}]"
        for idx, offset in enumerate(offsets)
    ]
    inputs = "".join(f"[a{idx}]" for idx in range(safe_points))
    filter_complex = ";".join(filter_parts) + f";{inputs}concat=n={safe_points}:v=0:a=1[outa]"
    return [
        "ffmpeg",
        "-y",
        "-i",
        str(video),
        "-filter_complex",
        filter_complex,
        "-map",
        "[outa]",
        "-ac",
        "1",
        "-ar",
        "16000",
        str(wav),
    ]


def extract_multipoint_audio_wav(
    video: Path,
    wav: Path,
    sample_seconds: int = 15,
    points: int = 3,
) -> tuple[bool, str]:
    duration = probe_media_duration(video)
    cmd = build_multipoint_ffmpeg_command(video, wav, duration, sample_seconds=sample_seconds, points=points)
    returncode, _stdout, stderr = run_cancelable_command(cmd)
    if returncode == 0 and wav.exists() and wav.stat().st_size > 0:
        return True, ""
    return extract_audio_wav(video, wav, max_seconds=max(10, int(sample_seconds)))


def audio_stream_start_offset(video: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=start_time",
        "-of",
        "json",
        str(video),
    ]
    try:
        result = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12)
        if result.returncode != 0:
            return 0.0
        streams = json.loads(result.stdout or "{}").get("streams") or []
        return float(streams[0].get("start_time") or 0) if streams else 0.0
    except (OSError, ValueError, TypeError, json.JSONDecodeError, subprocess.TimeoutExpired):
        return 0.0


def sensevoice_command(wav: Path) -> list[str] | None:
    model = os.environ.get("SENSEVOICE_GGUF_MODEL", "/models/sensevoice/SenseVoiceSmall.gguf")
    binary = os.environ.get("SENSEVOICE_GGUF_BIN", "llama-sensevoice")
    template = os.environ.get("SENSEVOICE_GGUF_COMMAND", "")
    if template:
        from .settings_store import custom_asr_command_allowed

        if custom_asr_command_allowed():
            return [part.format(audio=str(wav), model=model, bin=binary) for part in shlex.split(template)]
    model_root = Path(os.environ.get("MODEL_ROOT", "/models"))
    runtime = model_root / "sensevoice" / "bin" / "llama-funasr-sensevoice"
    vad = model_root / "sensevoice" / "fsmn-vad.gguf"
    bundled_runtime = Path("/usr/local/bin/llama-funasr-sensevoice")
    if bundled_runtime.exists() and Path(model).exists() and vad.exists():
        return [str(bundled_runtime), "-m", model, "--vad", str(vad), "-a", str(wav)]
    if runtime.exists() and Path(model).exists() and vad.exists():
        return [str(runtime), "-m", model, "--vad", str(vad), "-a", str(wav)]
    found = (
        shutil.which(binary)
        or shutil.which("sensevoice-cli")
        or shutil.which("llama-sensevoice")
        or shutil.which("llama-funasr-sensevoice")
    )
    if not found or not Path(model).exists():
        return None
    if Path(found).name == "llama-funasr-sensevoice" and vad.exists():
        return [found, "-m", model, "--vad", str(vad), "-a", str(wav)]
    return [found, "-m", model, "-f", str(wav), "--language", "auto"]


def parse_sensevoice_output(stdout: str) -> tuple[str, str, list[dict]]:
    text = stdout.strip()
    language = ""
    segments: list[dict] = []
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            language = str(data.get("language") or data.get("lang") or "")
            raw_text = str(data.get("text") or data.get("result") or "")
            raw_segments = data.get("segments") or data.get("sentence_info") or []
            if isinstance(raw_segments, list):
                for item in raw_segments:
                    if not isinstance(item, dict):
                        continue
                    start = float(item.get("start", item.get("start_ms", 0)) or 0)
                    end = float(item.get("end", item.get("end_ms", 0)) or 0)
                    if start > 1000 or end > 1000:
                        start /= 1000
                        end /= 1000
                    segment_text = str(item.get("text") or "")
                    segments.append(
                        {
                            "start": round(start, 2),
                            "end": round(end, 2),
                            "text": clean_sensevoice_text(segment_text)[0],
                        }
                    )
            text = raw_text or "\n".join(item["text"] for item in segments)
        elif isinstance(data, list):
            parts = []
            for item in data:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or ""))
            text = "\n".join(parts).strip()
    except Exception:
        pass
    cleaned, tokens = clean_sensevoice_text(text)
    for token in tokens:
        if token.lower() in LANGUAGE_TAGS:
            language = token.lower()
    if not segments and cleaned:
        segments = [{"start": 0, "end": 0, "text": cleaned}]
    return cleaned, language, segments


def transcribe_with_sensevoice_gguf(wav: Path) -> dict | None:
    cmd = sensevoice_command(wav)
    if not cmd:
        return None
    returncode, stdout, stderr = run_cancelable_command(cmd)
    if returncode != 0:
        return {
            "ok": False,
            "cancelled": returncode == 130,
            "error": stderr[-1000:] or f"exit {returncode}",
            "engine": "sensevoice-gguf",
        }
    text, language, segments = parse_sensevoice_output(stdout)
    return {
        "ok": True,
        "text": text,
        "tag_text": stdout,
        "language": language,
        "segments": segments,
        "engine": "sensevoice-gguf",
        "raw": stdout[-2000:],
    }


def funasr_model_dir() -> Path:
    return Path(os.environ.get("FUNASR_NANO_MODEL_DIR") or model_root() / "funasr-nano")


def funasr_nano_command(wav: Path) -> list[str] | None:
    model_dir = funasr_model_dir()
    template = os.environ.get("FUNASR_NANO_COMMAND", "").strip()
    if template:
        return [
            part.format(
                audio=str(wav),
                model=os.environ.get("FUNASR_NANO_MODEL", ""),
                model_dir=str(model_dir),
            )
            for part in shlex.split(template)
        ]
    found = shutil.which("sherpa-onnx-offline") or shutil.which("funasr-nano") or shutil.which("funasr-onnx")
    if found and funasr_model_ready(model_dir):
        return [found, "--model-dir", str(model_dir), "--tokens", str(model_dir / "tokens.txt"), str(wav)]
    return None


def parse_generic_asr_output(stdout: str) -> tuple[str, str, list[dict]]:
    text = stdout.strip()
    language = ""
    segments: list[dict] = []
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            language = str(data.get("language") or data.get("lang") or "")
            raw_segments = data.get("segments") or data.get("sentence_info") or data.get("timestamps") or []
            if isinstance(raw_segments, list):
                for item in raw_segments:
                    if not isinstance(item, dict):
                        continue
                    segment_text = str(item.get("text") or item.get("sentence") or "").strip()
                    if not segment_text:
                        continue
                    start = float(item.get("start", item.get("start_ms", 0)) or 0)
                    end = float(item.get("end", item.get("end_ms", 0)) or 0)
                    if start > 1000 or end > 1000:
                        start /= 1000
                        end /= 1000
                    segments.append({"start": round(start, 2), "end": round(end, 2), "text": segment_text})
            text = str(
                data.get("text")
                or data.get("result")
                or data.get("transcript")
                or "\n".join(item["text"] for item in segments)
            ).strip()
        elif isinstance(data, list):
            parts = []
            for item in data:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or item.get("sentence") or ""))
            text = "\n".join(part for part in parts if part).strip()
    except Exception:
        pass
    text = re.sub(r"\s+", " ", text).strip()
    if not segments and text:
        segments = [{"start": 0, "end": 0, "text": text}]
    return text, language, segments


def transcribe_with_funasr_nano_onnx(wav: Path) -> dict | None:
    cmd = funasr_nano_command(wav)
    if not cmd:
        return None
    returncode, stdout, stderr = run_cancelable_command(cmd)
    if returncode != 0:
        return {
            "ok": False,
            "cancelled": returncode == 130,
            "error": stderr[-1000:] or f"exit {returncode}",
            "engine": "funasr-nano-onnx",
        }
    text, language, segments = parse_generic_asr_output(stdout)
    return {
        "ok": True,
        "text": text,
        "tag_text": text,
        "language": language,
        "segments": segments,
        "engine": "funasr-nano-onnx",
        "model": str(funasr_model_dir()),
        "raw": stdout[-2000:],
    }


def load_faster_whisper_model(model_name: str, stable_timestamps: bool = False):
    device = os.environ.get("WHISPER_DEVICE", "cpu")
    compute_type = os.environ.get("WHISPER_COMPUTE_TYPE", "int8")
    model_root = resolve_whisper_model_root(model_name)
    options = {
        "device": device,
        "compute_type": compute_type,
        "download_root": model_root,
    }
    if stable_timestamps:
        import stable_whisper  # type: ignore

        return stable_whisper.load_faster_whisper(model_name, **options)
    from faster_whisper import WhisperModel  # type: ignore

    return WhisperModel(model_name, **options)


def transcribe_with_faster_whisper(
    wav: Path,
    model,
    model_name: str,
    *,
    stable_timestamps: bool = False,
    offset_seconds: float = 0.0,
) -> dict:
    beam_size = configured_int("WHISPER_BEAM_SIZE", 5, 1, 10)
    vad_threshold = configured_float("WHISPER_VAD_THRESHOLD", 0.5, 0.1, 0.95)
    min_silence_ms = configured_int("WHISPER_MIN_SILENCE_MS", 500, 100, 5000)
    no_speech_threshold = configured_float("WHISPER_NO_SPEECH_THRESHOLD", 0.6, 0.1, 0.95)
    log_prob_threshold = configured_float("WHISPER_LOG_PROB_THRESHOLD", -1.0, -5.0, 0.0)
    compression_ratio_threshold = configured_float(
        "WHISPER_COMPRESSION_RATIO_THRESHOLD",
        2.4,
        1.0,
        10.0,
    )
    language = (os.environ.get("WHISPER_LANGUAGE", "") or "").strip() or None
    initial_prompt = (os.environ.get("WHISPER_INITIAL_PROMPT", "") or "").strip()
    options: dict = {
        "beam_size": beam_size,
        "word_timestamps": True,
        "vad_filter": True,
        "condition_on_previous_text": configured_bool("WHISPER_CONDITION_ON_PREVIOUS_TEXT", True),
        "vad_parameters": {
            "threshold": vad_threshold,
            "min_silence_duration_ms": min_silence_ms,
        },
        "no_speech_threshold": no_speech_threshold,
        "log_prob_threshold": log_prob_threshold,
        "compression_ratio_threshold": compression_ratio_threshold,
    }
    if language:
        options["language"] = language
    if initial_prompt:
        options["initial_prompt"] = initial_prompt

    if stable_timestamps:
        stable_result = model.transcribe(
            str(wav),
            verbose=None,
            regroup=False,
            suppress_silence=True,
            **options,
        )
        data = stable_result.to_dict() if hasattr(stable_result, "to_dict") else {}
        raw_segments = data.get("segments") or getattr(stable_result, "segments", []) or []
        detected_language = normalize_language_code(
            data.get("language") or getattr(stable_result, "language", "") or language
        )
        engine = "stable-faster-whisper"
    else:
        segments_iter, info = model.transcribe(str(wav), **options)
        raw_segments = list(segments_iter)
        detected_language = normalize_language_code(getattr(info, "language", "") or language)
        engine = "faster-whisper"

    segments = regroup_word_segments(
        raw_segments,
        detected_language,
        max_chars=configured_int("SUBTITLE_MAX_CHARS", 24, 8, 80),
        max_seconds=configured_float("SUBTITLE_MAX_SECONDS", 7.0, 1.0, 20.0),
        max_gap=configured_float("SUBTITLE_MAX_GAP", 0.8, 0.1, 5.0),
        min_seconds=configured_float("SUBTITLE_MIN_SECONDS", 0.8, 0.4, 4.0),
        offset_seconds=offset_seconds,
    )
    text = "\n".join(item["text"] for item in segments)
    quality = subtitle_quality_report(segments, detected_language)
    return {
        "ok": True,
        "text": text,
        "tag_text": text,
        "language": detected_language,
        "segments": segments,
        "engine": engine,
        "model": model_name,
        "quality": quality,
        "parameters": {
            "beam_size": beam_size,
            "word_timestamps": True,
            "stable_timestamps": stable_timestamps,
            "offset_seconds": round(offset_seconds, 3),
            "vad_threshold": vad_threshold,
            "min_silence_ms": min_silence_ms,
            "no_speech_threshold": no_speech_threshold,
            "log_prob_threshold": log_prob_threshold,
            "compression_ratio_threshold": compression_ratio_threshold,
            "quality": quality,
        },
    }


def subtitle_dir(root: Path | None = None) -> Path:
    base = root or output_root()
    return base / "_MANIFESTS" / "subtitles"


def vtt_timestamp(value: object) -> str:
    total_ms = max(0, int(round(float(value or 0) * 1000)))
    hours, rem = divmod(total_ms, 3600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def vtt_escape(text: object) -> str:
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").strip()


def transcript_to_vtt(segments: list[dict], text: str = "", mode: str = "original") -> str:
    rows = ["WEBVTT", ""]
    clean_segments = [item for item in segments if isinstance(item, dict) and str(item.get("text") or "").strip()]
    if not clean_segments and text.strip():
        clean_segments = [{"start": 0, "end": 5, "text": text.strip()}]
    for index, item in enumerate(clean_segments, start=1):
        start = float(item.get("start", item.get("start_seconds", 0)) or 0)
        end = float(item.get("end", item.get("end_seconds", 0)) or 0)
        if end <= start:
            end = start + 4
        original = vtt_escape(item.get("text", ""))
        translated = vtt_escape(item.get("translation_zh") or item.get("zh") or item.get("translated_text") or "")
        cue_text = original
        if mode == "bilingual" and translated and translated != original:
            cue_text = f"{original}\n{translated}"
        rows.extend([str(index), f"{vtt_timestamp(start)} --> {vtt_timestamp(end)}", cue_text, ""])
    return "\n".join(rows)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_subtitle_files(conn, media_id: int, segments: list[dict], text: str) -> bool:
    timed = timed_transcript_segments(segments)
    if not timed:
        return False
    row = conn.execute("SELECT root FROM media_items WHERE id=?", (media_id,)).fetchone()
    root = Path(row["root"]) if row and row["root"] else output_root()
    out_dir = subtitle_dir(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    original_path = out_dir / f"{media_id}.vtt"
    bilingual_path = out_dir / f"{media_id}.bilingual.vtt"
    if contains_translation(timed):
        atomic_write_text(bilingual_path, transcript_to_vtt(timed, text, "bilingual"))
    else:
        bilingual_path.unlink(missing_ok=True)
    atomic_write_text(original_path, transcript_to_vtt(timed, text, "original"))
    return True


def remove_subtitle_files(conn, media_id: int) -> None:
    row = conn.execute("SELECT root FROM media_items WHERE id=?", (media_id,)).fetchone()
    root = Path(row["root"]) if row and row["root"] else output_root()
    for suffix in (".vtt", ".bilingual.vtt"):
        (subtitle_dir(root) / f"{media_id}{suffix}").unlink(missing_ok=True)


def subtitle_for_media(media_id: int, mode: str = "original") -> tuple[str, Path | None]:
    suffix = ".bilingual.vtt" if mode == "bilingual" else ".vtt"
    with connect() as conn:
        media = conn.execute("SELECT root FROM media_items WHERE id=?", (media_id,)).fetchone()
        transcript = conn.execute(
            "SELECT text, segments_json FROM media_transcripts WHERE media_id=?", (media_id,)
        ).fetchone()
    if media is None:
        raise KeyError("Media not found")
    root = Path(media["root"]) if media["root"] else output_root()
    if transcript is None:
        return "", None
    try:
        segments = json.loads(transcript["segments_json"] or "[]")
    except Exception:
        segments = []
    timed = timed_transcript_segments(segments)
    if not timed:
        return "", None
    path = subtitle_dir(root) / f"{media_id}{suffix}"
    if path.exists():
        return path.read_text(encoding="utf-8", errors="replace"), path
    return transcript_to_vtt(timed, str(transcript["text"] or ""), mode), None


def save_audio_tags(conn, media_id: int, tag_text: str, language: str, source: str, replace: bool = True) -> int:
    if replace:
        conn.execute("DELETE FROM media_tags WHERE media_id=? AND source=? AND state!='rejected'", (media_id, source))
    inserted = 0
    for tag in audio_tags_for_transcript(tag_text, language, source):
        inserted += conn.execute(
            """
            INSERT OR IGNORE INTO media_tags (media_id, tag, category, confidence, source, state)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (media_id, tag["tag"], tag["category"], tag["confidence"], tag["source"], tag["state"]),
        ).rowcount
    return inserted


def save_transcript(conn, media_id: int, result: dict, model_name: str, include_text_tags: bool = True) -> None:
    text = str(result.get("text") or "")
    language = str(result.get("language") or "")
    segments = result.get("segments") or []
    engine = str(result.get("engine") or "unknown")
    conn.execute("SAVEPOINT save_transcript")
    try:
        conn.execute(
            """
            INSERT INTO media_transcripts (
                media_id, language, text, segments_json, model, source, quality_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(media_id) DO UPDATE SET
                language=excluded.language,
                text=excluded.text,
                segments_json=excluded.segments_json,
                model=excluded.model,
                source=excluded.source,
                quality_json=excluded.quality_json,
                updated_at=CURRENT_TIMESTAMP
            """,
            (
                media_id,
                language,
                text,
                json.dumps(segments, ensure_ascii=False),
                model_name,
                engine,
                json.dumps(result.get("quality") or {}, ensure_ascii=False, separators=(",", ":")),
            ),
        )
        conn.execute(
            "DELETE FROM media_tags WHERE media_id=? AND state!='rejected' AND source IN ('subtitle-semantic', 'audio', 'sensevoice-gguf', 'faster-whisper', 'stable-faster-whisper', 'transcript', 'sensevoice-audio', 'funasr-nano-onnx')",
            (media_id,),
        )
        if include_text_tags:
            tag_text = str(result.get("tag_text") or text)
            tag_source = "sensevoice-audio" if engine == "sensevoice-gguf" else "transcript"
            save_audio_tags(conn, media_id, tag_text, language, tag_source, replace=False)
            for sem_tag in subtitle_semantic_tags(text):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO media_tags (media_id, tag, category, confidence, source, state)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        media_id,
                        sem_tag["tag"],
                        sem_tag["category"],
                        sem_tag["confidence"],
                        sem_tag["source"],
                        sem_tag["state"],
                    ),
                )
        conn.execute(
            "INSERT INTO media_operations (media_id, operation, detail) VALUES (?, 'transcribe', ?)",
            (
                media_id,
                f"segments={len(segments)} model={model_name} engine={engine} "
                f"parameters={json.dumps(result.get('parameters') or {}, ensure_ascii=False, separators=(',', ':'))}",
            ),
        )
        replace_chunks(conn, media_id, segments)
        if not write_subtitle_files(conn, media_id, segments, text):
            remove_subtitle_files(conn, media_id)
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT save_transcript")
        conn.execute("RELEASE SAVEPOINT save_transcript")
        raise
    conn.execute("RELEASE SAVEPOINT save_transcript")


def transcript_needs_timed_rerun(
    segments_json: str | None, text: str | None = "", source: str | None = ""
) -> bool:
    try:
        segments = json.loads(segments_json or "[]")
    except (TypeError, json.JSONDecodeError):
        return True
    if not str(text or "").strip() and str(source or "").lower() in {"faster-whisper", "stable-faster-whisper"}:
        return False
    return not bool(timed_transcript_segments(segments if isinstance(segments, list) else []))


def transcription_fingerprint(row: object) -> str:
    def value(name: str, default: object = "") -> object:
        try:
            return row[name]  # type: ignore[index]
        except (KeyError, TypeError, IndexError):
            return default

    media_identity = str(value("sha256") or "").strip() or (
        f"{value('path')}:{value('size_bytes', 0)}:{value('mtime', 0)}"
    )
    engine = (os.environ.get("TRANSCRIPT_ENGINE") or os.environ.get("ASR_ENGINE", "auto")).strip().lower()
    engine = {
        "whisper": "faster-whisper",
        "stable-whisper": "stable-faster-whisper",
        "stable-ts": "stable-faster-whisper",
        "sensevoice": "sensevoice-gguf",
        "funasr-nano": "funasr-nano-onnx",
    }.get(engine, engine)
    configuration = {
        "pipeline_version": 2,
        "media": media_identity,
        "engine": engine,
        "model": os.environ.get("WHISPER_MODEL", "medium").strip(),
        "compute_type": os.environ.get("WHISPER_COMPUTE_TYPE", "int8").strip().lower(),
        "beam_size": configured_int("WHISPER_BEAM_SIZE", 5, 1, 10),
        "language": os.environ.get("WHISPER_LANGUAGE", "").strip().lower(),
        "prompt": os.environ.get("WHISPER_INITIAL_PROMPT", ""),
        "stable": configured_bool("WHISPER_STABLE_TIMESTAMPS", True),
        "condition_on_previous_text": configured_bool("WHISPER_CONDITION_ON_PREVIOUS_TEXT", True),
        "vad_threshold": configured_float("WHISPER_VAD_THRESHOLD", 0.5, 0.1, 0.95),
        "min_silence_ms": configured_int("WHISPER_MIN_SILENCE_MS", 500, 100, 5000),
        "no_speech_threshold": configured_float("WHISPER_NO_SPEECH_THRESHOLD", 0.6, 0.1, 0.95),
        "log_prob_threshold": configured_float("WHISPER_LOG_PROB_THRESHOLD", -1.0, -5.0, 0.0),
        "compression_ratio_threshold": configured_float("WHISPER_COMPRESSION_RATIO_THRESHOLD", 2.4, 1.0, 10.0),
        "transcribe_max_seconds": configured_seconds("TRANSCRIBE_MAX_SECONDS", 0),
        "generate_timed_subtitles": configured_bool("GENERATE_TIMED_SUBTITLES", True),
        "max_chars": configured_int("SUBTITLE_MAX_CHARS", 24, 8, 80),
        "max_seconds": configured_float("SUBTITLE_MAX_SECONDS", 7.0, 1.0, 20.0),
        "min_seconds": configured_float("SUBTITLE_MIN_SECONDS", 0.8, 0.4, 4.0),
        "max_gap": configured_float("SUBTITLE_MAX_GAP", 0.8, 0.1, 5.0),
        "funasr_model": os.environ.get("FUNASR_NANO_MODEL_DIR", "").strip(),
        "funasr_command": os.environ.get("FUNASR_NANO_COMMAND", "").strip(),
        "sensevoice_model": os.environ.get("SENSEVOICE_GGUF_MODEL", "").strip(),
        "sensevoice_command": os.environ.get("SENSEVOICE_GGUF_COMMAND", "").strip(),
    }
    payload = json.dumps(configuration, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_transcription_started(conn, media_id: int, fingerprint: str, engine: str, model: str) -> None:
    conn.execute(
        """
        INSERT INTO media_transcription_state (
            media_id, fingerprint, status, attempt_count, engine, model,
            last_error, next_retry_at, started_at, finished_at, updated_at
        )
        VALUES (?, ?, 'running', 1, ?, ?, '', 0, CURRENT_TIMESTAMP, NULL, CURRENT_TIMESTAMP)
        ON CONFLICT(media_id) DO UPDATE SET
            fingerprint=excluded.fingerprint,
            status='running',
            attempt_count=CASE
                WHEN media_transcription_state.fingerprint=excluded.fingerprint
                THEN media_transcription_state.attempt_count + 1
                ELSE 1
            END,
            engine=excluded.engine,
            model=excluded.model,
            last_error='',
            next_retry_at=0,
            started_at=CURRENT_TIMESTAMP,
            finished_at=NULL,
            updated_at=CURRENT_TIMESTAMP
        """,
        (media_id, fingerprint, engine, model),
    )


def record_transcription_failure(
    conn,
    media_id: int,
    fingerprint: str,
    error: object,
    *,
    permanent: bool = False,
) -> None:
    row = conn.execute(
        "SELECT attempt_count FROM media_transcription_state WHERE media_id=? AND fingerprint=?",
        (media_id, fingerprint),
    ).fetchone()
    attempt = max(1, int(row["attempt_count"] if row else 1))
    retry_at = 0 if permanent else int(time.time()) + min(86_400, 300 * (2 ** min(attempt - 1, 8)))
    conn.execute(
        """
        UPDATE media_transcription_state
        SET status=?, last_error=?, next_retry_at=?, finished_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP
        WHERE media_id=? AND fingerprint=?
        """,
        (
            "permanent_failure" if permanent else "retry",
            str(error or "unknown transcription error")[:2000],
            retry_at,
            media_id,
            fingerprint,
        ),
    )


def record_transcription_succeeded(
    conn,
    media_id: int,
    fingerprint: str,
    *,
    engine: str | None = None,
    model: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE media_transcription_state
        SET status='done',
            engine=COALESCE(?, engine),
            model=COALESCE(?, model),
            last_error='', next_retry_at=0,
            finished_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP
        WHERE media_id=? AND fingerprint=?
        """,
        (engine, model, media_id, fingerprint),
    )


def transcription_candidates(root: Path, limit: int | None = None) -> list:
    query = """
        SELECT
            m.id, m.path, m.filename, m.size_bytes, m.mtime, m.sha256,
            tr.text AS transcript_text, tr.segments_json, tr.source AS transcript_source,
            ts.fingerprint AS state_fingerprint, ts.status AS transcription_status,
            ts.next_retry_at
        FROM media_items m
        LEFT JOIN media_transcripts tr ON tr.media_id=m.id
        LEFT JOIN media_transcription_state ts ON ts.media_id=m.id
        WHERE m.media_type='video' AND m.root=? AND m.missing_since IS NULL AND m.risk_state='normal'
        ORDER BY m.mtime DESC
    """
    with connect() as conn:
        candidates = conn.execute(query, (str(root),)).fetchall()
    now = int(time.time())
    rows = []
    for candidate in candidates:
        row = dict(candidate)
        fingerprint = transcription_fingerprint(row)
        same_attempt = str(row.get("state_fingerprint") or "") == fingerprint
        status = str(row.get("transcription_status") or "")
        has_usable_transcript = candidate["segments_json"] is not None and not transcript_needs_timed_rerun(
            candidate["segments_json"],
            candidate["transcript_text"],
            candidate["transcript_source"],
        )
        # Preserve valid pre-v1.5 transcripts that have no state row. Once a
        # transcript is managed by v1.5, media/config changes invalidate the
        # successful fingerprint and make it eligible for regeneration.
        if has_usable_transcript and not row.get("state_fingerprint"):
            continue
        if has_usable_transcript and same_attempt and status == "done":
            continue
        if same_attempt and status == "permanent_failure":
            continue
        if same_attempt and status == "retry" and int(row.get("next_retry_at") or 0) > now:
            continue
        row["transcription_fingerprint"] = fingerprint
        rows.append(row)
    if limit is not None:
        rows = rows[: max(0, int(limit))]
    return rows


def transcribe_videos(root: Path, limit: int | None = 12, model_size: str = "medium") -> dict:
    rows = transcription_candidates(root, limit)
    if not rows:
        return {"ok": True, "processed": 0, "segments": 0, "timed_subtitles": 0, "failed": 0, "errors": []}
    total = len(rows)
    print(
        "TGMM_PROGRESS "
        + json.dumps(
            {"stage": "transcribe", "processed": 0, "total": total, "progress": 0, "message": "loading model"},
            ensure_ascii=False,
        ),
        flush=True,
    )
    legacy_engine = os.environ.get("ASR_ENGINE", "auto").strip().lower()
    transcript_engine = os.environ.get("TRANSCRIPT_ENGINE", legacy_engine).strip().lower()
    audio_tag_mode = os.environ.get("AUDIO_TAG_MODE", "sensevoice-sample").strip().lower()
    audio_tag_sample_seconds = configured_seconds("AUDIO_TAG_SAMPLE_SECONDS", 30)
    generate_timed_subtitles = os.environ.get("GENERATE_TIMED_SUBTITLES", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if transcript_engine == "whisper":
        transcript_engine = "faster-whisper"
    if transcript_engine in {"stable-whisper", "stable-ts"}:
        transcript_engine = "stable-faster-whisper"
    if transcript_engine == "sensevoice":
        transcript_engine = "sensevoice-gguf"
    sensevoice_available = sensevoice_command(Path("__probe__.wav")) is not None
    funasr_available = funasr_nano_command(Path("__probe__.wav")) is not None
    model = None
    model_name = os.environ.get("WHISPER_MODEL", model_size)
    model_is_stable = False
    warnings = []

    def ensure_whisper_model(prefer_stable: bool) -> Exception | None:
        nonlocal model, model_is_stable
        if model is not None and (model_is_stable or not prefer_stable):
            return None
        try:
            model = load_faster_whisper_model(model_name, stable_timestamps=prefer_stable)
            model_is_stable = prefer_stable
            return None
        except Exception as exc:
            if prefer_stable and transcript_engine == "auto":
                try:
                    model = load_faster_whisper_model(model_name, stable_timestamps=False)
                    model_is_stable = False
                    warnings.append(
                        {
                            "warning": "stable timestamp wrapper unavailable; using faster-whisper",
                            "detail": repr(exc),
                        }
                    )
                    return None
                except Exception as fallback_exc:
                    return fallback_exc
            return exc

    should_load_whisper = transcript_engine in {"faster-whisper", "stable-faster-whisper"} or (
        transcript_engine == "auto" and not funasr_available and not sensevoice_available
    )
    if should_load_whisper:
        prefer_stable = transcript_engine == "stable-faster-whisper" or (
            transcript_engine == "auto" and configured_bool("WHISPER_STABLE_TIMESTAMPS", True)
        )
        load_error = ensure_whisper_model(prefer_stable)
        if load_error is not None:
            if transcript_engine != "auto":
                error_text = f"The selected Whisper subtitle engine is unavailable in this image: {load_error!r}"
                failure_rows = []
                with connect() as conn:
                    for row in rows:
                        media_id = int(row["id"])
                        fingerprint = str(row["transcription_fingerprint"])
                        record_transcription_started(
                            conn,
                            media_id,
                            fingerprint,
                            transcript_engine,
                            model_name,
                        )
                        record_transcription_failure(
                            conn,
                            media_id,
                            fingerprint,
                            error_text,
                        )
                        failure_rows.append({"id": media_id, "error": error_text})
                return {
                    "ok": False,
                    "error": "The selected Whisper subtitle engine is unavailable in this image.",
                    "detail": repr(load_error),
                    "processed": 0,
                    "failed": len(failure_rows),
                    "errors": failure_rows[:20],
                }
    processed = 0
    segment_count = 0
    errors = []
    timed_count = 0
    with TemporaryDirectory(prefix="tgmm_audio_") as tmpdir:
        tmp_root = Path(tmpdir)
        with connect() as conn:

            def fail_row(row: object, error: object, *, permanent: bool = False) -> None:
                media_id = int(row["id"])  # type: ignore[index]
                fingerprint = str(row["transcription_fingerprint"])  # type: ignore[index]
                record_transcription_failure(conn, media_id, fingerprint, error, permanent=permanent)
                conn.commit()
                errors.append({"id": media_id, "error": str(error)})

            for index, row in enumerate(rows, start=1):
                cancel_file = os.environ.get("TGMM_CANCEL_FILE", "")
                if cancel_file and Path(cancel_file).exists():
                    return {
                        "ok": False,
                        "processed": processed,
                        "segments": segment_count,
                        "cancelled": True,
                        "errors": errors[:20],
                    }
                path = Path(row["path"])
                media_id = int(row["id"])
                fingerprint = str(row["transcription_fingerprint"])
                record_transcription_started(conn, media_id, fingerprint, transcript_engine, model_name)
                conn.commit()
                if not path.exists():
                    fail_row(row, "media file missing", permanent=True)
                    continue
                wav = tmp_root / f"{row['id']}.wav"
                tag_wav: Path | None = None
                try:
                    try:
                        ok, audio_error = extract_audio_wav(path, wav)
                    except Exception as exc:
                        fail_row(row, repr(exc))
                        continue
                    if not ok:
                        if cancel_requested() or "cancelled" in str(audio_error or "").lower():
                            return {
                                "ok": False,
                                "processed": processed,
                                "segments": segment_count,
                                "cancelled": True,
                                "errors": errors[:20],
                            }
                        normalized_audio_error = str(audio_error or "").lower()
                        permanent_audio_error = any(
                            marker in normalized_audio_error
                            for marker in (
                                "does not contain any stream",
                                "stream map",
                                "invalid data found",
                                "no audio",
                            )
                        )
                        fail_row(row, audio_error, permanent=permanent_audio_error)
                        continue
                    audio_offset = audio_stream_start_offset(path)
                    try:
                        result = None
                        if transcript_engine in {"auto", "funasr-nano-onnx", "funasr-nano"} and funasr_available:
                            result = transcribe_with_funasr_nano_onnx(wav)
                            if result and (result.get("cancelled") or cancel_requested()):
                                return {
                                    "ok": False,
                                    "processed": processed,
                                    "segments": segment_count,
                                    "cancelled": True,
                                    "errors": errors[:20],
                                }
                            if result and not result.get("ok"):
                                if transcript_engine != "auto":
                                    fail_row(row, result.get("error", "funasr-nano failed"))
                                    continue
                                warnings.append(
                                    {
                                        "id": row["id"],
                                        "warning": "funasr-nano fallback",
                                        "detail": result.get("error", "funasr-nano failed"),
                                    }
                                )
                                result = None
                        if (
                            result is None
                            and transcript_engine in {"auto", "sensevoice", "sensevoice-gguf"}
                            and sensevoice_available
                        ):
                            result = transcribe_with_sensevoice_gguf(wav)
                            if result and (result.get("cancelled") or cancel_requested()):
                                return {
                                    "ok": False,
                                    "processed": processed,
                                    "segments": segment_count,
                                    "cancelled": True,
                                    "errors": errors[:20],
                                }
                            if result and not result.get("ok"):
                                if transcript_engine != "auto":
                                    fail_row(row, result.get("error", "sensevoice failed"))
                                    continue
                                warnings.append(
                                    {
                                        "id": row["id"],
                                        "warning": "sensevoice fallback",
                                        "detail": result.get("error", "sensevoice failed"),
                                    }
                                )
                                result = None
                        if result is None:
                            if transcript_engine == "auto" and model is None:
                                load_error = ensure_whisper_model(configured_bool("WHISPER_STABLE_TIMESTAMPS", True))
                                if load_error is not None:
                                    warnings.append(
                                        {
                                            "id": row["id"],
                                            "warning": "fallback faster-whisper unavailable",
                                            "detail": repr(load_error),
                                        }
                                    )
                            if model is None:
                                fail_row(row, "no ASR engine available")
                                continue
                            result = transcribe_with_faster_whisper(
                                wav,
                                model,
                                model_name,
                                stable_timestamps=model_is_stable,
                                offset_seconds=audio_offset,
                            )
                        if (
                            result
                            and not timed_transcript_segments(result.get("segments") or [])
                            and generate_timed_subtitles
                        ):
                            if model is None:
                                load_error = ensure_whisper_model(configured_bool("WHISPER_STABLE_TIMESTAMPS", True))
                                if load_error is not None:
                                    warnings.append(
                                        {
                                            "id": row["id"],
                                            "warning": "timed subtitle fallback unavailable",
                                            "detail": repr(load_error),
                                        }
                                    )
                            if model is not None:
                                timed_result = transcribe_with_faster_whisper(
                                    wav,
                                    model,
                                    model_name,
                                    stable_timestamps=model_is_stable,
                                    offset_seconds=audio_offset,
                                )
                                if timed_transcript_segments(timed_result.get("segments") or []):
                                    result = timed_result
                                else:
                                    warnings.append(
                                        {
                                            "id": row["id"],
                                            "warning": "ASR returned transcript without usable timestamps",
                                        }
                                    )
                        actual_engine = str(result.get("engine") or transcript_engine)
                        actual_model = str(
                            result.get("model") or os.environ.get("SENSEVOICE_GGUF_MODEL", "SenseVoiceSmall.gguf")
                        )
                        save_transcript(
                            conn,
                            int(row["id"]),
                            result,
                            actual_model,
                            include_text_tags=audio_tag_mode != "off",
                        )
                        has_text_without_timing = bool(
                            str(result.get("text") or "").strip()
                            and not timed_transcript_segments(result.get("segments") or [])
                            and generate_timed_subtitles
                        )
                        if has_text_without_timing:
                            timing_error = "transcript has text but no usable timestamps"
                            conn.execute(
                                """
                                UPDATE media_transcription_state
                                SET engine=?, model=?
                                WHERE media_id=? AND fingerprint=?
                                """,
                                (actual_engine, actual_model, media_id, fingerprint),
                            )
                            record_transcription_failure(
                                conn,
                                media_id,
                                fingerprint,
                                timing_error,
                            )
                            errors.append({"id": media_id, "error": timing_error})
                        else:
                            record_transcription_succeeded(
                                conn,
                                media_id,
                                fingerprint,
                                engine=actual_engine,
                                model=actual_model,
                            )
                        conn.commit()
                        if (
                            result.get("engine") != "sensevoice-gguf"
                            and audio_tag_mode in {"sensevoice-sample", "sensevoice-multipoint", "sensevoice-full"}
                            and sensevoice_available
                        ):
                            try:
                                tag_wav = wav
                                if audio_tag_mode in {"sensevoice-sample", "sensevoice-multipoint"}:
                                    tag_wav = tmp_root / f"{row['id']}.tags.wav"
                                    if audio_tag_mode == "sensevoice-multipoint":
                                        point_seconds = max(10, (audio_tag_sample_seconds // 2) if audio_tag_sample_seconds > 0 else 15)
                                        tag_ok, tag_audio_error = extract_multipoint_audio_wav(
                                            path, tag_wav, sample_seconds=point_seconds, points=3
                                        )
                                    elif audio_tag_sample_seconds > 0:
                                        tag_ok, tag_audio_error = extract_audio_wav(
                                            path, tag_wav, audio_tag_sample_seconds
                                        )
                                    else:
                                        tag_wav = wav
                                        tag_ok, tag_audio_error = True, ""
                                    if not tag_ok:
                                        if cancel_requested() or "cancelled" in str(tag_audio_error or "").lower():
                                            return {
                                                "ok": False,
                                                "processed": processed,
                                                "segments": segment_count,
                                                "cancelled": True,
                                                "errors": errors[:20],
                                            }
                                        warnings.append(
                                            {
                                                "id": row["id"],
                                                "warning": "audio tag sample failed",
                                                "detail": tag_audio_error,
                                            }
                                        )
                                        tag_wav = None
                                if tag_wav is not None:
                                    tag_result = transcribe_with_sensevoice_gguf(tag_wav)
                                    if tag_result and (tag_result.get("cancelled") or cancel_requested()):
                                        return {
                                            "ok": False,
                                            "processed": processed,
                                            "segments": segment_count,
                                            "cancelled": True,
                                            "errors": errors[:20],
                                        }
                                    if tag_result and tag_result.get("ok"):
                                        tags_inserted = save_audio_tags(
                                            conn,
                                            int(row["id"]),
                                            str(tag_result.get("tag_text") or tag_result.get("text") or ""),
                                            str(tag_result.get("language") or result.get("language") or ""),
                                            "sensevoice-audio",
                                            replace=True,
                                        )
                                        conn.execute(
                                            "INSERT INTO media_operations (media_id, operation, detail) VALUES (?, 'audio_tag', ?)",
                                            (
                                                int(row["id"]),
                                                f"engine=sensevoice-gguf mode={audio_tag_mode} tags={tags_inserted}",
                                            ),
                                        )
                                        conn.commit()
                                    elif tag_result:
                                        warnings.append(
                                            {
                                                "id": row["id"],
                                                "warning": "sensevoice audio tag failed",
                                                "detail": tag_result.get("error", ""),
                                            }
                                        )
                            except Exception as tag_exc:
                                conn.rollback()
                                warnings.append(
                                    {
                                        "id": row["id"],
                                        "warning": "audio tag post-processing failed",
                                        "detail": repr(tag_exc),
                                    }
                                )
                        processed += 1
                        segment_count += len(result.get("segments") or [])
                        if timed_transcript_segments(result.get("segments") or []):
                            timed_count += 1
                    except Exception as exc:
                        fail_row(row, repr(exc))
                finally:
                    if tag_wav is not None and tag_wav != wav:
                        tag_wav.unlink(missing_ok=True)
                    wav.unlink(missing_ok=True)
                print(
                    "TGMM_PROGRESS "
                    + json.dumps(
                        {
                            "stage": "transcribe",
                            "processed": index,
                            "total": total,
                            "progress": int(index / total * 100) if total else 0,
                            "failed": len(errors),
                            "current": str(path),
                            "message": f"transcribed {processed}/{total}",
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
    response = {
        "ok": len(errors) == 0,
        "partial": bool(processed and errors),
        "processed": processed,
        "segments": segment_count,
        "timed_subtitles": timed_count,
        "failed": len(errors),
        "errors": errors[:20],
    }
    if warnings:
        response["warnings"] = warnings[:20]
    return response
