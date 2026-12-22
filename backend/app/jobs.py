from __future__ import annotations

import os
import json
import signal
import select
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path

from .sources import configured_roots
from .db import connect, get_settings, db_path
from .indexing import backfill_media_hashes, backfill_media_metadata, rebuild_metadata_index
from .vision import import_vision_outputs, train_vision_calibrators
from .search import rebuild_semantic_index
from .speech import transcribe_videos
from .similarity import rebuild_similarity_index
from .model_manager import pull_model
from .thumbnail_tools import repair_thumbnail_cache


active_process = None

ALLOWED_COMMANDS = {
    "workflow-new-downloads": [
        ["scan"],
        ["analyze-filenames"],
        ["classify-keywords"],
        ["apply"],
        ["refresh-state"],
        ["__metadata_index__"],
    ],
    "workflow-review-cleanup": [
        ["normalize-organized"],
        ["classify-keywords"],
        ["organize-review"],
        ["refresh-state"],
        ["__metadata_index__"],
    ],
    "workflow-face-balanced": [
        ["extract-frames"],
        ["face-scan"],
        ["face-cluster", "--threshold", "0.80"],
        ["face-cluster-report"],
        ["apply-face-groups"],
    ],
    "workflow-vision-plan": [["extract-frames"], ["vision-scan"], ["__vision_index__"], ["apply-vision-labels"]],
    "workflow-ingest-ai": [
        ["scan"],
        ["analyze-filenames"],
        ["classify-keywords"],
        ["apply"],
        ["refresh-state"],
        ["__metadata_index__"],
        ["__metadata_backfill__"],
        ["__thumbnail_repair__"],
        ["extract-frames"],
        ["face-scan"],
        ["face-cluster", "--threshold", "0.80", "--preserve-names"],
        ["face-cluster-report"],
        ["__face_author_match__"],
        ["vision-scan"],
        ["__vision_index__"],
        ["__vision_multitag__"],
        ["__transcribe__"],
        ["__similarity_index__"],
        ["__semantic_index__"],
    ],
    "workflow-full-library": [
        ["scan"],
        ["analyze-filenames"],
        ["classify-keywords"],
        ["apply"],
        ["normalize-organized"],
        ["organize-review"],
        ["refresh-state"],
        ["extract-frames"],
        ["face-scan"],
        ["face-cluster", "--threshold", "0.80"],
        ["face-cluster-report"],
        ["apply-face-groups"],
        ["vision-scan"],
        ["__vision_index__"],
        ["apply-vision-labels"],
        ["dedupe-organized", "--apply"],
        ["__metadata_index__"],
        ["__metadata_backfill__"],
        ["__similarity_index__"],
        ["__transcribe__"],
        ["__thumbnail_repair__"],
        ["__semantic_index__"],
        ["__quality_gate__"],
    ],
    "workflow-transcribe-sample": [["__metadata_index__"], ["__transcribe_sample__"]],
    "model-pull-siglip2-vit-l-256": [["__model_pull__", "siglip2-vit-l-256"]],
    "model-pull-siglip2-so400m-378": [["__model_pull__", "siglip2-so400m-378"]],
    "model-pull-siglip2-vit-b-256": [["__model_pull__", "siglip2-vit-b-256"]],
    "model-pull-openclip-vit-l": [["__model_pull__", "openclip-vit-l"]],
    "model-pull-openclip-vit-h": [["__model_pull__", "openclip-vit-h"]],
    "model-pull-openclip-xlm-roberta-b32": [["__model_pull__", "openclip-xlm-roberta-b32"]],
    "model-pull-openclip-xlm-roberta-h14": [["__model_pull__", "openclip-xlm-roberta-h14"]],
    "model-pull-insightface-buffalo-l": [["__model_pull__", "insightface-buffalo-l"]],
    "model-pull-faster-whisper-small": [["__model_pull__", "faster-whisper-small"]],
    "model-pull-faster-whisper-medium": [["__model_pull__", "faster-whisper-medium"]],
    "model-pull-faster-whisper-large-v3-turbo": [["__model_pull__", "faster-whisper-large-v3-turbo"]],
    "model-pull-funasr-nano-onnx": [["__model_pull__", "funasr-nano-onnx"]],
    "model-pull-bge-small-text": [["__model_pull__", "bge-small-text"]],
    "model-pull-sensevoice-small-gguf": [["__model_pull__", "sensevoice-small-gguf"]],
    "model-pull-sensevoice-fsmn-vad-gguf": [["__model_pull__", "sensevoice-fsmn-vad-gguf"]],
    "model-pull-sensevoice-llamacpp-runtime": [["__model_pull__", "sensevoice-llamacpp-runtime"]],
    "model-pull-custom-detector-onnx": [["__model_pull__", "custom-detector-onnx"]],
    "model-pull-fastvit-t8-onnx": [["__model_pull__", "fastvit-t8-onnx"]],
    "model-pull-deeplabv3-onnx": [["__model_pull__", "deeplabv3-onnx"]],
    "model-pull-vlm-lite": [["__model_pull__", "vlm-lite"]],
    "model-pull-recommended": [
        ["__model_pull__", "siglip2-vit-l-256"],
        ["__model_pull__", "insightface-buffalo-l"],
        ["__model_pull__", "faster-whisper-medium"],
        ["__model_pull__", "sensevoice-small-gguf"],
        ["__model_pull__", "sensevoice-fsmn-vad-gguf"],
        ["__model_pull__", "sensevoice-llamacpp-runtime"],
    ],
    "scan": ["scan"],
    "analyze-filenames": ["analyze-filenames"],
    "classify-keywords": ["classify-keywords"],
    "organize-review": ["organize-review"],
    "normalize-organized": ["normalize-organized"],
    "refresh-state": ["refresh-state"],
    "apply": ["apply"],
    "apply-include-review": ["apply", "--include-review"],
    "clean-empty-dirs": ["clean-empty-dirs"],
    "dedupe-organized-dry-run": ["dedupe-organized"],
    "dedupe-organized": ["dedupe-organized", "--apply"],
    "extract-frames-sample": ["extract-frames", "--limit", "120"],
    "extract-frames": ["extract-frames"],
    "extract-frames-retry-failed": ["extract-frames", "--retry-failed"],
    "face-setup": ["face-setup"],
    "face-scan-sample": ["face-scan", "--limit", "120"],
    "face-scan": ["face-scan"],
    "vision-scan-sample": ["vision-scan", "--limit", "120"],
    "vision-scan": ["vision-scan"],
    "vision-scan-strong": ["vision-scan"],
    "index-vision": ["__vision_index__"],
    "retag-vision-multilabel": ["__vision_multitag__"],
    "match-face-authors": ["__face_author_match__"],
    "vlm-tag-sample": ["__vlm_tag_sample__"],
    "vlm-tag-batch": ["__vlm_tag_batch__"],
    "train-vision-calibrator": ["__vision_calibrator_train__"],
    "face-cluster": ["face-cluster", "--threshold", "0.75"],
    "face-cluster-balanced": ["face-cluster", "--threshold", "0.80"],
    "face-cluster-relaxed": ["face-cluster", "--threshold", "0.90"],
    "face-cluster-report": ["face-cluster-report"],
    "apply-face-groups-dry-run": ["apply-face-groups"],
    "apply-face-groups": ["apply-face-groups", "--apply"],
    "apply-vision-labels-dry-run": ["apply-vision-labels"],
    "apply-vision-labels": ["apply-vision-labels", "--apply"],
    "index-metadata": ["__metadata_index__"],
    "metadata-backfill": ["__metadata_backfill__"],
    "hash-backfill": ["__hash_backfill__"],
    "repair-thumbnails": ["__thumbnail_repair__"],
    "index-similarity": ["__similarity_index__"],
    "index-semantic": ["__semantic_index__"],
    "index-semantic-text": ["__semantic_text_index__"],
    "index-semantic-vision": ["__semantic_vision_index__"],
    "index-semantic-all": ["__semantic_index__"],
    "diagnose-search": ["__diagnose_search__"],
    "transcribe-sample": ["__transcribe_sample__"],
    "transcribe": ["__transcribe__"],
}

JOB_STATUSES = frozenset(
    {
        "queued",
        "running",
        "interrupted",
        "done",
        "warning",
        "cancelled",
        "failed",
    }
)


PIPELINE_STAGES = {
    "scan": "scan",
    "analyze-filenames": "filename-analysis",
    "classify-keywords": "keyword-classification",
    "apply": "apply-move-plan",
    "normalize-organized": "normalize",
    "organize-review": "review-cleanup",
    "refresh-state": "refresh-state",
    "extract-frames": "extract-frames",
    "face-scan": "face-scan",
    "face-cluster": "face-cluster",
    "face-cluster-report": "face-report",
    "apply-face-groups": "apply-face-groups",
    "vision-scan": "vision-scan",
    "apply-vision-labels": "apply-vision-labels",
    "dedupe-organized": "dedupe",
    "__vision_index__": "index-vision",
    "__vision_multitag__": "retag-vision-multilabel",
    "__face_author_match__": "match-face-authors",
    "__vlm_tag_sample__": "vlm-tag-sample",
    "__vlm_tag_batch__": "vlm-tag-batch",
    "__vision_calibrator_train__": "train-vision-calibrator",
    "__metadata_index__": "index-metadata",
    "__metadata_backfill__": "metadata-backfill",
    "__hash_backfill__": "hash-backfill",
    "__thumbnail_repair__": "thumbnail-repair",
    "__similarity_index__": "index-similarity",
    "__semantic_index__": "index-semantic",
    "__semantic_text_index__": "index-semantic-text",
    "__semantic_vision_index__": "index-semantic-vision",
    "__diagnose_search__": "diagnose-search",
    "__quality_gate__": "quality-gate",
    "__transcribe_sample__": "transcribe",
    "__transcribe__": "transcribe",
    "__model_pull__": "model-download",
}


def core_script() -> Path:
    configured = os.environ.get("CORE_SCRIPT")
    if configured:
        return Path(configured)
    container_path = Path("/app/backend/core/tg_media_library.py")
    if container_path.exists():
        return container_path
    return Path(__file__).resolve().parents[1] / "core" / "tg_media_library.py"


def normalize_job_options(command: str, options: dict | None = None) -> dict:
    normalized = dict(options or {})
    if command == "metadata-backfill":
        allowed_keys = {"limit"}
    elif command == "index-metadata":
        allowed_keys = {"allow_shrink"}
    else:
        allowed_keys = set()
    unknown = set(normalized) - allowed_keys
    if unknown:
        raise ValueError(f"Unsupported options for {command}: {', '.join(sorted(unknown))}")
    if "limit" in normalized:
        try:
            limit = int(normalized["limit"])
        except (TypeError, ValueError) as exc:
            raise ValueError("metadata-backfill limit must be an integer") from exc
        if not 1 <= limit <= 5000:
            raise ValueError("metadata-backfill limit must be between 1 and 5000")
        normalized["limit"] = limit
    if "allow_shrink" in normalized and not isinstance(normalized["allow_shrink"], bool):
        raise ValueError("allow_shrink must be a boolean")
    return normalized


def plan_for(command):
    steps = ALLOWED_COMMANDS[command]
    if command == "model-pull-recommended":
        from .model_manager import clip_label, clip_models
        selected = clip_models().get(clip_label(get_settings()))
        return ([["__model_pull__",selected]] if selected else []) + steps[1:]
    return [steps] if isinstance(steps[0], str) else steps


def create_job(command: str, options: dict | None = None) -> int:
    if command not in ALLOWED_COMMANDS:
        raise ValueError(f"Unsupported command: {command}")
    payload = json.dumps(normalize_job_options(command, options), sort_keys=True)
    roots = json.dumps(configured_roots(get_settings()))
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            """SELECT 1 FROM jobs WHERE status IN ('queued','running')
                         AND command=? AND options_json=?""",
            (command, payload),
        ).fetchone():
            raise RuntimeError("This task is already queued or running")
        cur = conn.execute(
            """INSERT INTO jobs(command,status,options_json,plan_json,roots_json)
                           VALUES(?,'queued',?,?,?)""",
            (command, payload, json.dumps(plan_for(command)), roots),
        )
        return int(cur.lastrowid)


def cancel_file(job_id: int) -> Path:
    return Path(os.environ.get("JOB_CANCEL_DIR", db_path().parent / "cancel")) / f"{job_id}.cancel"


def request_job_cancel(job_id: int) -> None:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Job not found")
        if row["status"] not in {"queued", "running"}:
            raise RuntimeError(f"Job is already {row['status']}")
        if row["status"] == "queued":
            conn.execute(
                "UPDATE jobs SET cancel_requested=1,status='cancelled',message='cancelled',finished_at=CURRENT_TIMESTAMP WHERE id=?",
                (job_id,),
            )
            return
        conn.execute(
            "UPDATE jobs SET cancel_requested=1, message='cancel requested', heartbeat_at=CURRENT_TIMESTAMP WHERE id=? AND status IN ('queued','running')",
            (job_id,),
        )
    path = cancel_file(job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("cancel requested\n", encoding="utf-8")


def is_cancel_requested(job_id: int) -> bool:
    if cancel_file(job_id).exists():
        return True
    with connect() as conn:
        row = conn.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
    return bool(row and row["cancel_requested"])


def hardware_env(settings: dict) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("APP_SECRET", "APP_PASSWORD", "MCP_API_KEY"):
        env.pop(key, None)
    compute = (settings.get("compute_device") or os.environ.get("COMPUTE_DEVICE", "auto")).lower()
    ffmpeg = settings.get("ffmpeg_hwaccel") or os.environ.get("FFMPEG_HWACCEL", "auto")
    face = settings.get("face_providers") or os.environ.get("FACE_PROVIDERS", "")
    openvino = settings.get("openvino_device") or os.environ.get("OPENVINO_DEVICE", "")
    whisper = settings.get("whisper_device") or os.environ.get("WHISPER_DEVICE", "cpu")
    asr_engine = settings.get("asr_engine") or os.environ.get("ASR_ENGINE", "auto")
    transcript_engine = settings.get("transcript_engine") or os.environ.get("TRANSCRIPT_ENGINE", asr_engine)
    audio_tag_mode = settings.get("audio_tag_mode") or os.environ.get("AUDIO_TAG_MODE", "sensevoice-sample")
    if compute == "cpu":
        ffmpeg = "none"
        face = "CPUExecutionProvider"
        openvino = "CPU"
        whisper = "cpu"
    elif compute == "gpu":
        ffmpeg = ffmpeg if ffmpeg != "none" else "auto"
        face = face or "OpenVINOExecutionProvider,CPUExecutionProvider"
        openvino = openvino or "GPU"
    env["COMPUTE_DEVICE"] = compute
    env["FFMPEG_HWACCEL"] = ffmpeg
    env["FFMPEG_HW_DEVICE"] = settings.get("ffmpeg_hw_device") or os.environ.get(
        "FFMPEG_HW_DEVICE", "/dev/dri/renderD128"
    )
    env["FACE_PROVIDERS"] = face or "OpenVINOExecutionProvider,CPUExecutionProvider"
    env["OPENVINO_DEVICE"] = openvino or "GPU"
    env["OPENCLIP_MODEL"] = settings.get("openclip_model") or os.environ.get("OPENCLIP_MODEL", "ViT-L-16-SigLIP2-256")
    env["OPENCLIP_PRETRAINED"] = settings.get("openclip_pretrained") or os.environ.get(
        "OPENCLIP_PRETRAINED", "webli"
    )
    env["OPENCLIP_STRONG_MODEL"] = settings.get("openclip_strong_model") or os.environ.get(
        "OPENCLIP_STRONG_MODEL", "ViT-SO400M-14-SigLIP2-378"
    )
    env["OPENCLIP_STRONG_PRETRAINED"] = settings.get("openclip_strong_pretrained") or os.environ.get(
        "OPENCLIP_STRONG_PRETRAINED", "webli"
    )
    env["OPENCLIP_STRONG_THRESHOLD"] = str(
        settings.get("openclip_strong_threshold") or os.environ.get("OPENCLIP_STRONG_THRESHOLD", "0.62")
    )
    env["OPENCLIP_STRONG_LOW_CONF_ONLY"] = str(
        settings.get("openclip_strong_low_conf_only") or os.environ.get("OPENCLIP_STRONG_LOW_CONF_ONLY", "true")
    )
    env["VISION_MULTITAG_THRESHOLD"] = str(
        settings.get("vision_multitag_threshold") or os.environ.get("VISION_MULTITAG_THRESHOLD", "0.24")
    )
    env["VISION_MULTITAG_MAX"] = str(
        settings.get("vision_multitag_max") or os.environ.get("VISION_MULTITAG_MAX", "8")
    )
    env["BGE_SUBTITLE_AUTOTAG"] = str(
        settings.get("bge_subtitle_autotag") or os.environ.get("BGE_SUBTITLE_AUTOTAG", "true")
    )
    env["FACE_AUTHOR_THRESHOLD"] = str(
        settings.get("face_author_threshold") or os.environ.get("FACE_AUTHOR_THRESHOLD", "0.68")
    )
    env["ENABLE_PERCEPTUAL_HASH"] = str(
        settings.get("enable_perceptual_hash") or os.environ.get("ENABLE_PERCEPTUAL_HASH", "true")
    )
    env["SIMILARITY_VISUAL_THRESHOLD"] = str(
        settings.get("similarity_visual_threshold") or os.environ.get("SIMILARITY_VISUAL_THRESHOLD", "0.96")
    )
    env["SIMILARITY_KEEP_STRATEGY"] = str(
        settings.get("similarity_keep_strategy") or os.environ.get("SIMILARITY_KEEP_STRATEGY", "quality")
    )
    env["VLM_API_URL"] = str(settings.get("vlm_api_url") or os.environ.get("VLM_API_URL", ""))
    env["VLM_MODEL"] = str(settings.get("vlm_model") or os.environ.get("VLM_MODEL", ""))
    env["WHISPER_DEVICE"] = whisper
    env["WHISPER_MODEL"] = settings.get("whisper_model") or os.environ.get("WHISPER_MODEL", "medium")
    env["WHISPER_MODEL_ROOT"] = os.environ.get(
        "WHISPER_MODEL_ROOT", str(Path(os.environ.get("MODEL_ROOT", "/models")) / "whisper")
    )
    env["WHISPER_COMPUTE_TYPE"] = settings.get("whisper_compute_type") or os.environ.get(
        "WHISPER_COMPUTE_TYPE", "int8"
    )
    env["WHISPER_BEAM_SIZE"] = str(settings.get("whisper_beam_size") or os.environ.get("WHISPER_BEAM_SIZE", "5"))
    env["WHISPER_LANGUAGE"] = settings.get("whisper_language") or os.environ.get("WHISPER_LANGUAGE", "")
    env["WHISPER_INITIAL_PROMPT"] = settings.get("whisper_initial_prompt") or os.environ.get(
        "WHISPER_INITIAL_PROMPT", ""
    )
    env["WHISPER_STABLE_TIMESTAMPS"] = os.environ.get("WHISPER_STABLE_TIMESTAMPS", "true")
    env["ASR_ENGINE"] = asr_engine
    env["TRANSCRIPT_ENGINE"] = transcript_engine
    env["SUBTITLE_MAX_CHARS"] = str(
        settings.get("subtitle_max_chars") or os.environ.get("SUBTITLE_MAX_CHARS", "24")
    )
    env["SUBTITLE_MAX_SECONDS"] = str(
        settings.get("subtitle_max_seconds") or os.environ.get("SUBTITLE_MAX_SECONDS", "7.0")
    )
    env["SUBTITLE_MIN_SECONDS"] = str(
        settings.get("subtitle_min_seconds") or os.environ.get("SUBTITLE_MIN_SECONDS", "0.8")
    )
    env["SUBTITLE_MAX_GAP"] = str(settings.get("subtitle_max_gap") or os.environ.get("SUBTITLE_MAX_GAP", "0.8"))
    env["WHISPER_VAD_THRESHOLD"] = os.environ.get("WHISPER_VAD_THRESHOLD", "0.5")
    env["WHISPER_MIN_SILENCE_MS"] = os.environ.get("WHISPER_MIN_SILENCE_MS", "500")
    env["WHISPER_NO_SPEECH_THRESHOLD"] = os.environ.get("WHISPER_NO_SPEECH_THRESHOLD", "0.6")
    env["WHISPER_LOG_PROB_THRESHOLD"] = os.environ.get("WHISPER_LOG_PROB_THRESHOLD", "-1.0")
    env["WHISPER_COMPRESSION_RATIO_THRESHOLD"] = os.environ.get("WHISPER_COMPRESSION_RATIO_THRESHOLD", "2.4")
    env["AUDIO_TAG_MODE"] = audio_tag_mode
    env["AUDIO_TAG_SAMPLE_SECONDS"] = str(
        settings.get("audio_tag_sample_seconds") or os.environ.get("AUDIO_TAG_SAMPLE_SECONDS", "30")
    )
    env["GENERATE_TIMED_SUBTITLES"] = str(
        settings.get("generate_timed_subtitles") or os.environ.get("GENERATE_TIMED_SUBTITLES", "true")
    )
    env["SENSEVOICE_GGUF_BIN"] = settings.get("sensevoice_gguf_bin") or os.environ.get(
        "SENSEVOICE_GGUF_BIN", "llama-sensevoice"
    )
    env["SENSEVOICE_GGUF_MODEL"] = settings.get("sensevoice_gguf_model") or os.environ.get(
        "SENSEVOICE_GGUF_MODEL", "/models/sensevoice/SenseVoiceSmall.gguf"
    )
    from .settings_store import custom_asr_command_allowed

    raw_cmd = settings.get("sensevoice_gguf_command") or os.environ.get("SENSEVOICE_GGUF_COMMAND", "")
    if raw_cmd and custom_asr_command_allowed():
        env["SENSEVOICE_GGUF_COMMAND"] = raw_cmd
    else:
        env.pop("SENSEVOICE_GGUF_COMMAND", None)
    env["FRAME_WORKERS"] = str(settings.get("frame_workers") or os.environ.get("FRAME_WORKERS", "1"))
    env["FRAME_CHECKPOINT_EVERY"] = str(
        settings.get("frame_checkpoint_every") or os.environ.get("FRAME_CHECKPOINT_EVERY", "100")
    )
    env["TRANSCRIBE_MAX_SECONDS"] = str(
        settings.get("transcribe_max_seconds") or os.environ.get("TRANSCRIBE_MAX_SECONDS", "0")
    )
    return env


def update_job_progress(job_id: int, **values) -> None:
    allowed = {
        "stage",
        "current_item",
        "processed",
        "total",
        "success_count",
        "failed_count",
        "skipped_count",
        "progress",
        "message",
        "stdout",
        "stderr",
    }
    fields = []
    params = []
    for key, value in values.items():
        if key in allowed:
            fields.append(f"{key}=?")
            params.append(value)
    fields.append("heartbeat_at=CURRENT_TIMESTAMP")
    params.append(job_id)
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            with connect() as conn:
                conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id=?", params)
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            last_error = exc
            time.sleep(0.1 * (2**attempt))
    if last_error is not None:
        raise last_error


def step_stage(step: list[str]) -> str:
    return PIPELINE_STAGES.get(step[0], step[0] if step else "job")


def apply_dynamic_step_args(step: list[str], settings: dict) -> list[str]:
    if not step:
        return step
    out = list(step)
    if step[0] == "extract-frames":
        if "--workers" not in out:
            out.extend(["--workers", str(settings.get("frame_workers") or os.environ.get("FRAME_WORKERS", "1"))])
        if "--checkpoint-every" not in out:
            out.extend(
                [
                    "--checkpoint-every",
                    str(settings.get("frame_checkpoint_every") or os.environ.get("FRAME_CHECKPOINT_EVERY", "100")),
                ]
            )
        frames = str(settings.get("frames_per_video") or os.environ.get("FRAMES_PER_VIDEO", "3"))
        if "--frames" not in out:
            out.extend(["--frames", frames])
    return out


def record_progress_line(job_id: int, line: str, stage: str, stdout_tail: list[str]) -> None:
    if not line.startswith("TGMM_PROGRESS "):
        return
    try:
        payload = json.loads(line.removeprefix("TGMM_PROGRESS ").strip())
    except json.JSONDecodeError:
        return
    processed = int(payload.get("processed") or 0)
    total = int(payload.get("total") or 0)
    progress = int(payload.get("progress") or (processed / total * 100 if total else 0))
    update_job_progress(
        job_id,
        stage=str(payload.get("stage") or stage),
        processed=processed,
        total=total,
        progress=max(0, min(99, progress)),
        current_item=str(payload.get("current") or payload.get("current_item") or ""),
        failed_count=int(payload.get("failed") or payload.get("failed_count") or 0),
        skipped_count=int(payload.get("cached_or_done") or payload.get("skipped") or 0),
        message=str(payload.get("message") or f"{stage}: {processed}/{total}"),
        stdout="\n".join(stdout_tail)[-20000:],
    )


def run_external_step(job_id: int, step_args: list[str], env: dict, stage: str) -> tuple[int, str, str]:
    stdout_lines: list[str] = []
    stderr_text = ""
    global active_process
    proc = subprocess.Popen(
        step_args,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**env, "TGMM_CANCEL_FILE": str(cancel_file(job_id))},
        start_new_session=True,
    )
    active_process = proc
    last_heartbeat = time.time()
    while True:
        if proc.stdout is not None:
            ready, _, _ = select.select([proc.stdout], [], [], 0.2)
            if ready:
                line = proc.stdout.readline()
                if line:
                    line = line.rstrip("\n")
                    stdout_lines.append(line)
                    stdout_lines = stdout_lines[-400:]
                    record_progress_line(job_id, line, stage, stdout_lines)
        if proc.poll() is not None:
            if proc.stdout is not None:
                for line in proc.stdout:
                    line = line.rstrip("\n")
                    stdout_lines.append(line)
                    stdout_lines = stdout_lines[-400:]
                    record_progress_line(job_id, line, stage, stdout_lines)
            break
        if is_cancel_requested(job_id):
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    proc.kill()
            proc.wait()
            active_process = None
            return 130, "\n".join(stdout_lines), "cancelled"
        if time.time() - last_heartbeat > 5:
            update_job_progress(
                job_id, stage=stage, message=f"{stage} running", stdout="\n".join(stdout_lines)[-20000:]
            )
            last_heartbeat = time.time()
        time.sleep(0.05)
    returncode = proc.wait()
    active_process = None
    if returncode:
        stderr_text = "\n".join(stdout_lines)[-20000:]
    return returncode, "\n".join(stdout_lines), stderr_text


class ProgressCapture:
    def __init__(self, job_id: int, stage: str):
        self.job_id = job_id
        self.stage = stage
        self.lines: list[str] = []
        self._buffer = ""

    def write(self, text: str) -> int:
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line:
                self.lines.append(line)
                self.lines = self.lines[-400:]
                record_progress_line(self.job_id, line, self.stage, self.lines)
        return len(text)

    def flush(self) -> None:
        if self._buffer:
            line = self._buffer
            self._buffer = ""
            self.lines.append(line)
            self.lines = self.lines[-400:]
            record_progress_line(self.job_id, line, self.stage, self.lines)

    def text(self) -> str:
        self.flush()
        return "\n".join(self.lines)

    def snapshot(self) -> str:
        lines = list(self.lines)
        if self._buffer:
            lines.append(self._buffer)
        return "\n".join(lines)


def run_internal_with_progress(job_id: int, stage: str, fn, heartbeat_message: str | None = None):
    capture = ProgressCapture(job_id, stage)
    state: dict[str, object] = {}

    def target() -> None:
        try:
            with redirect_stdout(capture):
                state["result"] = fn()
        except BaseException as exc:
            state["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    started = time.time()
    thread.start()
    while thread.is_alive():
        elapsed = int(time.time() - started)
        message = heartbeat_message or f"{stage} running ({elapsed}s)"
        if is_cancel_requested(job_id):
            message = f"{stage} cancel requested; waiting for current step"
        update_job_progress(
            job_id,
            stage=stage,
            message=message,
            stdout=capture.snapshot()[-20000:],
        )
        thread.join(timeout=5)
    if state.get("error"):
        raise state["error"]  # type: ignore[misc]
    result = state.get("result")
    return result, capture.text()


def metadata_progress_printer(stage: str, processed: int, total: int, current: str) -> None:
    progress = int(processed / total * 100) if total else 0
    print(
        "TGMM_PROGRESS "
        + json.dumps(
            {
                "stage": stage,
                "processed": processed,
                "total": total,
                "progress": max(0, min(99, progress)),
                "current": current,
                "message": f"{stage}: {processed}/{total}" if total else stage,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


def assess_quality_gate(diagnostics: dict) -> dict:
    coverage = {str(item.get("id")): item for item in diagnostics.get("coverage", [])}
    warnings: list[str] = []
    hard_checks = {
        "dimensions": 95,
        "duration": 95,
        "resolution": 95,
        "tags": 90,
        "thumbnails": 90,
        "text_vectors": 95,
        "image_vectors": 90,
    }
    for capability, minimum in hard_checks.items():
        item = coverage.get(capability) or {}
        percent = int(item.get("percent") or 0)
        total = int(item.get("total") or 0)
        if total and percent < minimum:
            warnings.append(f"{capability} coverage {percent}% is below {minimum}%")
    timed = coverage.get("timed_subtitles") or {}
    if int(timed.get("total") or 0) and int(timed.get("percent") or 0) < 50:
        warnings.append(
            f"timed subtitle coverage is {int(timed.get('percent') or 0)}%; text-only transcripts are not playable subtitles"
        )
    face_rows = int(diagnostics.get("media", {}).get("face_group_rows") or 0)
    linked_faces = int(diagnostics.get("media", {}).get("faces") or 0)
    if face_rows and linked_faces == 0:
        warnings.append("face groups are not linked into the virtual media index")
    return {
        "ok": not warnings,
        "warnings": warnings,
        "coverage": {
            key: coverage.get(key, {})
            for key in [*hard_checks, "timed_subtitles", "bge_text_vectors", "clip_image_vectors"]
        },
    }


def run_job(job_id: int, command: str, options: dict | None = None) -> None:
    job_options = normalize_job_options(command, options)
    settings = get_settings()
    media_root, output_root, source_dirs = configured_roots(settings)
    steps = plan_for(command)
    if not command.startswith("model-pull-"):
        from .sources import check_library

        with connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM media_items WHERE root=?", (output_root,)).fetchone()[0]
        if count or settings.get(f"library_id:{output_root}"):
            check_library(Path(output_root), count)
    with connect() as conn:
        record = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if record["roots_json"] and json.loads(record["roots_json"]) != [media_root, output_root, source_dirs]:
        raise RuntimeError("Library configuration changed after enqueue")
    if record["plan_json"] and json.loads(record["plan_json"]) != steps:
        raise RuntimeError("Workflow changed after enqueue")
    base_args = [sys.executable, str(core_script()), "--root", media_root, "--output-root", output_root]
    env = hardware_env(settings)
    env["TGMM_BATCH"] = f"job-{job_id}"
    cancel = cancel_file(job_id)
    try:
        cancel.unlink()
    except OSError:
        pass
    managed_env = {
        key: value
        for key, value in env.items()
        if key
        in {
            "COMPUTE_DEVICE",
            "FFMPEG_HWACCEL",
            "FACE_PROVIDERS",
            "OPENVINO_DEVICE",
            "OPENCLIP_MODEL",
            "OPENCLIP_PRETRAINED",
            "OPENCLIP_STRONG_MODEL",
            "OPENCLIP_STRONG_PRETRAINED",
            "OPENCLIP_STRONG_THRESHOLD",
            "OPENCLIP_STRONG_LOW_CONF_ONLY",
            "VISION_MULTITAG_THRESHOLD",
            "VISION_MULTITAG_MAX",
            "BGE_SUBTITLE_AUTOTAG",
            "FACE_AUTHOR_THRESHOLD",
            "ENABLE_PERCEPTUAL_HASH",
            "SIMILARITY_VISUAL_THRESHOLD",
            "SIMILARITY_KEEP_STRATEGY",
            "VLM_API_URL",
            "VLM_MODEL",
            "WHISPER_DEVICE",
            "WHISPER_MODEL",
            "WHISPER_MODEL_ROOT",
            "WHISPER_COMPUTE_TYPE",
            "WHISPER_BEAM_SIZE",
            "WHISPER_LANGUAGE",
            "WHISPER_INITIAL_PROMPT",
            "WHISPER_STABLE_TIMESTAMPS",
            "WHISPER_VAD_THRESHOLD",
            "WHISPER_MIN_SILENCE_MS",
            "WHISPER_NO_SPEECH_THRESHOLD",
            "WHISPER_LOG_PROB_THRESHOLD",
            "WHISPER_COMPRESSION_RATIO_THRESHOLD",
            "ASR_ENGINE",
            "TRANSCRIPT_ENGINE",
            "SUBTITLE_MAX_CHARS",
            "SUBTITLE_MAX_SECONDS",
            "SUBTITLE_MIN_SECONDS",
            "SUBTITLE_MAX_GAP",
            "AUDIO_TAG_MODE",
            "AUDIO_TAG_SAMPLE_SECONDS",
            "SENSEVOICE_GGUF_BIN",
            "SENSEVOICE_GGUF_MODEL",
            "SENSEVOICE_GGUF_COMMAND",
            "TRANSCRIBE_MAX_SECONDS",
            "GENERATE_TIMED_SUBTITLES",
        }
    }
    managed_env["TGMM_CANCEL_FILE"] = str(cancel)
    previous_env = {key: os.environ.get(key) for key in managed_env}
    os.environ.update(managed_env)
    if source_dirs:
        base_args.extend(["--source-dirs", source_dirs])
    with connect() as conn:
        message = " && ".join(
            "index-metadata"
            if step == ["__metadata_index__"]
            else (
                f"metadata-backfill --limit {job_options['limit']}"
                if step == ["__metadata_backfill__"] and job_options.get("limit")
                else "metadata-backfill"
            )
            if step == ["__metadata_backfill__"]
            else "hash-backfill"
            if step == ["__hash_backfill__"]
            else "repair-thumbnails"
            if step == ["__thumbnail_repair__"]
            else "index-vision"
            if step == ["__vision_index__"]
            else "retag-vision-multilabel"
            if step == ["__vision_multitag__"]
            else "match-face-authors"
            if step == ["__face_author_match__"]
            else "vlm-tag-sample"
            if step == ["__vlm_tag_sample__"]
            else "vlm-tag-batch"
            if step == ["__vlm_tag_batch__"]
            else "train-vision-calibrator"
            if step == ["__vision_calibrator_train__"]
            else "quality-gate"
            if step == ["__quality_gate__"]
            else "index-similarity"
            if step == ["__similarity_index__"]
            else "index-semantic"
            if step == ["__semantic_index__"]
            else "index-semantic-text"
            if step == ["__semantic_text_index__"]
            else "index-semantic-vision"
            if step == ["__semantic_vision_index__"]
            else "diagnose-search"
            if step == ["__diagnose_search__"]
            else "transcribe-sample"
            if step == ["__transcribe_sample__"]
            else "transcribe"
            if step == ["__transcribe__"]
            else f"model-pull {step[1]}"
            if step and step[0] == "__model_pull__"
            else " ".join([*base_args, *step])
            for step in steps
        )
        conn.execute(
            "UPDATE jobs SET status='running', started_at=CURRENT_TIMESTAMP, message=? WHERE id=?",
            (message, job_id),
        )
    try:
        stdout_parts = []
        stderr_parts = []
        job_warnings: list[str] = json.loads(record["warnings_json"])
        returncode = 0
        total_steps = len(steps)
        for index, step in enumerate(steps, start=1):
            if index <= record["checkpoint"]:
                continue
            if is_cancel_requested(job_id):
                returncode = 130
                break
            stage = step_stage(step)
            update_job_progress(
                job_id,
                stage=stage,
                progress=int((index - 1) / max(1, total_steps) * 100),
                message=f"{stage} ({index}/{total_steps})",
            )
            if step == ["__metadata_index__"]:
                result, captured = run_internal_with_progress(
                    job_id,
                    "index-metadata",
                    lambda: rebuild_metadata_index(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                        allow_shrink=bool(job_options.get("allow_shrink", False)),
                    ),
                    "index-metadata running",
                )
                job_warnings.extend(result.get("warnings") or [])
                stdout_parts.append(f"$ index-metadata\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else 0
            elif step == ["__metadata_backfill__"]:
                result, captured = run_internal_with_progress(
                    job_id,
                    "metadata-backfill",
                    lambda: backfill_media_metadata(
                        Path(output_root),
                        limit=job_options.get("limit"),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                    ),
                    "metadata backfill running",
                )
                stdout_parts.append(f"$ metadata-backfill\n{captured}\n{result}")
                if result.get("cancelled"):
                    returncode = 130
                elif not result.get("ok") and int(result.get("processed") or 0) > 0:
                    job_warnings.append(
                        f"metadata backfill completed with {int(result.get('failed') or 0)} probe failures and {int(result.get('hash_failed') or 0)} hash failures"
                    )
                    returncode = 0
                else:
                    returncode = 0 if result.get("ok") else 1
            elif step == ["__hash_backfill__"]:
                result, captured = run_internal_with_progress(
                    job_id,
                    "hash-backfill",
                    lambda: backfill_media_hashes(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                    ),
                    "hash backfill running",
                )
                stdout_parts.append(f"$ hash-backfill\n{captured}\n{result}")
                if result.get("cancelled"):
                    returncode = 130
                elif int(result.get("failed") or 0) > 0 and int(result.get("processed") or 0) > 0:
                    job_warnings.append(f"hash backfill completed with {int(result.get('failed') or 0)} failures")
                    returncode = 0
                else:
                    returncode = 0 if result.get("ok") else 1
            elif step == ["__thumbnail_repair__"]:
                result, captured = run_internal_with_progress(
                    job_id,
                    "thumbnail-repair",
                    lambda: repair_thumbnail_cache(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                    ),
                    "thumbnail repair running",
                )
                stdout_parts.append(f"$ repair-thumbnails\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__vision_index__"]:
                result = import_vision_outputs(Path(output_root))
                if command == "workflow-ingest-ai":
                    from .vision import import_clip_embeddings

                    cache = import_clip_embeddings(Path(output_root), only_missing=False,
                                                   cancel_check=lambda: is_cancel_requested(job_id))
                    result["clip_cache"] = cache
                    if cache.get("cancelled"):
                        returncode = 130
                    elif not cache.get("ok"):
                        returncode = 2
                stdout_parts.append(f"$ index-vision\n{result}")
            elif step == ["__vision_multitag__"]:
                from .vision import retag_vision_multilabel

                result, captured = run_internal_with_progress(
                    job_id,
                    "retag-vision-multilabel",
                    lambda: retag_vision_multilabel(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                    ),
                    "multi-label vision tagging running",
                )
                stdout_parts.append(f"$ retag-vision-multilabel\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__face_author_match__"]:
                from .face_authors import match_faces_to_authors

                result, captured = run_internal_with_progress(
                    job_id,
                    "match-face-authors",
                    lambda: match_faces_to_authors(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                    ),
                    "face author matching running",
                )
                stdout_parts.append(f"$ match-face-authors\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__vlm_tag_sample__"]:
                from .vlm import tag_media_with_vlm

                result, captured = run_internal_with_progress(
                    job_id,
                    "vlm-tag-sample",
                    lambda: tag_media_with_vlm(
                        Path(output_root),
                        limit=20,
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                    ),
                    "VLM sample tagging running",
                )
                stdout_parts.append(f"$ vlm-tag-sample\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__vlm_tag_batch__"]:
                from .vlm import tag_media_with_vlm

                result, captured = run_internal_with_progress(
                    job_id,
                    "vlm-tag-batch",
                    lambda: tag_media_with_vlm(
                        Path(output_root),
                        limit=100,
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                    ),
                    "VLM batch tagging running",
                )
                stdout_parts.append(f"$ vlm-tag-batch\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__vision_calibrator_train__"]:
                result = train_vision_calibrators(Path(output_root))
                stdout_parts.append(f"$ train-vision-calibrator\n{result}")
                returncode = 0
            elif step == ["__similarity_index__"]:
                result = rebuild_similarity_index(Path(output_root))
                stdout_parts.append(f"$ index-similarity\n{result}")
                returncode = 0
            elif step == ["__semantic_index__"]:
                result, captured = run_internal_with_progress(
                    job_id,
                    "index-semantic",
                    lambda: rebuild_semantic_index(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                        mode="all",
                    ),
                    "semantic index running",
                )
                stdout_parts.append(f"$ index-semantic\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__semantic_text_index__"]:
                result, captured = run_internal_with_progress(
                    job_id,
                    "index-semantic-text",
                    lambda: rebuild_semantic_index(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                        mode="text",
                    ),
                    "semantic text index running",
                )
                stdout_parts.append(f"$ index-semantic-text\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__semantic_vision_index__"]:
                result, captured = run_internal_with_progress(
                    job_id,
                    "index-semantic-vision",
                    lambda: rebuild_semantic_index(
                        Path(output_root),
                        progress=metadata_progress_printer,
                        cancel_check=lambda: is_cancel_requested(job_id),
                        mode="vision",
                    ),
                    "semantic vision index running",
                )
                stdout_parts.append(f"$ index-semantic-vision\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            elif step == ["__diagnose_search__"]:
                from .diagnostics import media_index_diagnostics

                result = media_index_diagnostics(Path(output_root))
                stdout_parts.append(f"$ diagnose-search\n{json.dumps(result, ensure_ascii=False)[:6000]}")
                returncode = 0
            elif step == ["__quality_gate__"]:
                from .diagnostics import media_index_diagnostics

                result = media_index_diagnostics(Path(output_root))
                gate_result = assess_quality_gate(result)
                if job_warnings:
                    gate_result["warnings"] = [*job_warnings, *gate_result["warnings"]]
                    gate_result["ok"] = False
                stdout_parts.append(f"$ quality-gate\n{json.dumps(gate_result, ensure_ascii=False)}")
                if gate_result["warnings"]:
                    stderr_parts.append(
                        "quality gate warnings:\n"
                        + "\n".join(f"- {warning}" for warning in gate_result["warnings"])
                    )
                    returncode = 2
            elif step == ["__transcribe_sample__"]:
                update_job_progress(job_id, stage="transcribe", message="transcribe sample running")
                result, captured = run_internal_with_progress(
                    job_id,
                    "transcribe",
                    lambda: transcribe_videos(Path(output_root), limit=5),
                    "transcribe sample still running",
                )
                stdout_parts.append(f"$ transcribe-sample\n{captured}\n{result}")
                if result.get("cancelled"):
                    returncode = 130
                elif result.get("partial"):
                    job_warnings.append(
                        f"transcription sample completed with {int(result.get('failed') or 0)} failures"
                    )
                    returncode = 0
                else:
                    returncode = 0 if result.get("ok") else 1
            elif step == ["__transcribe__"]:
                update_job_progress(job_id, stage="transcribe", message="full transcribe running")
                result, captured = run_internal_with_progress(
                    job_id,
                    "transcribe",
                    lambda: transcribe_videos(Path(output_root), limit=None),
                    "full transcribe still running",
                )
                stdout_parts.append(f"$ transcribe\n{captured}\n{result}")
                if result.get("cancelled"):
                    returncode = 130
                elif result.get("partial"):
                    job_warnings.append(f"transcription completed with {int(result.get('failed') or 0)} failures")
                    returncode = 0
                else:
                    returncode = 0 if result.get("ok") else 1
            elif step and step[0] == "__model_pull__":
                model_id = step[1]
                update_job_progress(job_id, stage="model-download", message=f"pulling {model_id}")
                os.environ["TGMM_CANCEL_FILE"] = str(cancel_file(job_id))
                result, captured = run_internal_with_progress(
                    job_id,
                    "model-download",
                    lambda: pull_model(model_id),
                    f"pulling {model_id}; third-party download may report only when finished",
                )
                stdout_parts.append(f"$ model-pull {model_id}\n{captured}\n{result}")
                returncode = 130 if result.get("cancelled") else (0 if result.get("ok") else 1)
            else:
                dynamic_step = apply_dynamic_step_args(step, settings)
                step_args = [*base_args, *dynamic_step]
                step_env = dict(env)
                if command == "vision-scan-strong" and dynamic_step and dynamic_step[0] == "vision-scan":
                    step_env["OPENCLIP_STRONG_MODE"] = "true"
                code, out, err = run_external_step(job_id, step_args, step_env, stage)
                stdout_parts.append(f"$ {' '.join(step_args)}\n{out}")
                if err:
                    stderr_parts.append(f"$ {' '.join(step_args)}\n{err}")
                returncode = code
            if step[0] in {"__vision_multitag__", "__vlm_tag_sample__", "__vlm_tag_batch__"}:
                if returncode == 0 and (result.get("failed") or result.get("skipped") or result.get("skipped_reason")):
                    returncode = 2
            if returncode not in {0, 2}:
                break
            update_job_progress(job_id, progress=int(index / max(1, total_steps) * 100), message=f"{stage} done")
            if returncode == 2:
                job_warnings.append(f"{stage} returned warnings")
            if is_cancel_requested(job_id):
                returncode = 130
                break
            with connect() as conn:
                conn.execute(
                    "UPDATE jobs SET checkpoint=?,warnings_json=? WHERE id=?",
                    (index, json.dumps(job_warnings), job_id),
                )
        if returncode in (0, 2):
            from .fulltext import refresh

            refresh(lambda: is_cancel_requested(job_id))
        status = (
            "warning"
            if returncode == 0 and job_warnings
            else "done"
            if returncode == 0
            else ("warning" if returncode == 2 else "cancelled" if returncode == 130 else "failed")
        )
        with connect() as conn:
            if status in {"done", "warning"}:
                conn.execute(
                    "UPDATE jobs SET status=?, progress=100, finished_at=CURRENT_TIMESTAMP, stdout=?, stderr=?, message=?, heartbeat_at=CURRENT_TIMESTAMP WHERE id=?",
                    (
                        status,
                        "\n".join(stdout_parts)[-20000:],
                        "\n".join(stderr_parts)[-20000:],
                        "completed with quality warnings" if status == "warning" else f"exit {returncode}",
                        job_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET status=?, finished_at=CURRENT_TIMESTAMP, stdout=?, stderr=?, message=?, heartbeat_at=CURRENT_TIMESTAMP WHERE id=?",
                    (
                        status,
                        "\n".join(stdout_parts)[-20000:],
                        "\n".join(stderr_parts)[-20000:],
                        f"exit {returncode}",
                        job_id,
                    ),
                )
    except Exception as exc:
        stderr_parts.append(repr(exc))
        with connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='failed', finished_at=CURRENT_TIMESTAMP, stdout=?, stderr=?, message=? WHERE id=?",
                (
                    "\n".join(stdout_parts)[-20000:],
                    "\n".join(stderr_parts)[-20000:],
                    "exception",
                    job_id,
                ),
            )
    finally:
        try:
            cancel.unlink()
        except OSError:
            pass
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
