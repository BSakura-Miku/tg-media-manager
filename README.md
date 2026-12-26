# TG Media Manager

**v2.2.2** · [升级、运维与回滚说明](docs/v2-upgrade.md)

Local Dockerized manager for a Telegram-downloaded media library.

## v2.2.2 使用提示

- 宽度不超过 480px 时，图片和视频预览的文件名与操作按钮分行显示，长文件名在行尾省略。

- 常规抽帧完全失败时，尝试从损坏的 MP4/M4V 读取后段关键帧。支持不超过 256 MiB、尾部索引完整且有可解码 H.264 关键帧的部分文件。临时校正仅作用于副本。原视频仍可能无法播放。
- 抽帧成功后，`frame_index.csv` 中 `recovery=mp4_avc` 表示恢复帧。运行视觉索引后可通过“视频损坏”标签查找。替换为完整文件后重新抽帧并运行视觉索引，正常抽帧会清除自动标记。手动标记不会被清除。

- 数据库沿用 Schema 10。AI 入库包含文件整理和移动，启用前请检查源目录。默认保留已有监控流程。
- 相似组只提供逐项处理。仅完全重复组支持批量回收，执行时会再次校验保留文件与每个副本的 SHA-256。
- 新安装默认使用 SigLIP 2，已保存的模型配置继续生效。切换模型前请准备好权重。迁移期间按模型分别检索可用的视觉向量，模型页显示当前模型的索引覆盖率。
- [MCP 接口](docs/mcp-control-plane-design.md)默认关闭。启用后需独立密钥，任务调度和元数据写入要分别授权。标签和描述批次支持按批次号回退。
- VLM 默认未配置。开启打标后会发送缩小后的图片，中文查询翻译需要单独开启。仅使用可信服务，公网地址需 HTTPS。NAS 若要使用内网地址，可在受限环境文件中设置 `ALLOW_CUSTOM_VLM_URL=true` 并重建两个服务。
- 画面描述可直接用普通搜索查找。语义向量需要运行文本语义索引后更新。

## Quick Start

```bash
docker compose up --build
```

Open:

```text
http://localhost:8787
```

Default media mount in `docker-compose.yml`:

```text
/tmp/bssecondary_mount/BS-Media2/BS-Lsp/Tgdownloads/LSP:/media
```

## Safety

- The dashboard and summary endpoints are read-only.
- Jobs that move files must be started explicitly.
- File moves use a verified SQLite journal. The original apply command also exports `_MANIFESTS/applied_moves.csv` for compatibility.
- Face and image model support is designed for local-only inference; no uploads are performed.
- Web Settings are stored in `/data/tg_media_manager.sqlite3`, not baked into the Docker image.
- NAS deployments require `APP_PASSWORD` and an independent random `APP_SECRET` in the local Compose `.env` file.
- Authentication uses a signed, expiring, HTTP-only session cookie. Model downloads reject private-network targets, redirects to unsafe targets, unbounded payloads, and unverified custom sources by default.
- `.env`, databases, media, models, embeddings, thumbnails, and transcripts must stay outside Git. The repository contains variable names and examples only, never deployment secrets.

## Web Features

- Dark and light themes.
- English and Simplified Chinese UI.
- Settings page for container media source root, organized library root, and source subdirectories.
- Face Groups card view with local cached thumbnails and manual group naming.
- Search across manifests, move plans, applied moves, filename analysis, and face groups.

Path settings use container paths. Add Docker volumes first, then select those mounted paths in the Web UI.

## Mac ARM and x86 NAS

Local Mac development can use the default ARM build. For an x86_64 NAS, build or push linux/amd64 images with Buildx:

```bash
make build-amd64
make push-base-amd64 DOCKERHUB_REPO=bsakuramiku/tg-media-manager
```

For the full local face-clustering image:

```bash
make push-vision-amd64 DOCKERHUB_REPO=bsakuramiku/tg-media-manager
```

If Docker Hub is unavailable, export a tar for transfer:

```bash
make save-amd64
make save-vision-amd64
```

When creating a small hotfix context from macOS, prefix manual `tar` commands with `COPYFILE_DISABLE=1` to avoid Apple extended-attribute headers in the NAS extraction log.

NAS compose is designed to live at:

```text
/volume1/docker/tg-media-manager/docker-compose.yaml
```

It follows the existing NAS style: project data is stored in relative `./data` and `./models`, while the media library is mounted from:

```text
/volume4/BS-Secondary/BS-Media2/BS-Lsp/Tgdownloads/LSP
```

For a new NAS install, prepare a fresh project directory with the NAS Compose file and environment template. Existing installations should follow [the upgrade guide](docs/v2-upgrade.md).

```bash
cd /volume1/docker/tg-media-manager
cp docker-compose.nas.yml docker-compose.yaml
cp .env.nas.example .env
# Replace both placeholder values before starting. Keep APP_SECRET different
# from APP_PASSWORD; `openssl rand -hex 32` is suitable for APP_SECRET.
docker compose up -d
```

The NAS image can also be transferred without Docker Hub:

```bash
docker buildx build --platform linux/amd64 \
  --build-arg APP_SEMVER=2.2.2 \
  -t tg-media-manager:2.2.2-amd64 \
  -f docker/Dockerfile.clip --load .
docker save tg-media-manager:2.2.2-amd64 -o /tmp/tg-media-manager-2.2.2.tar
```

Back up the database before changing the image. Because SQLite runs in WAL
mode, do not copy only the live `.sqlite3` file. Create an online, checksummed
backup and verify a temporary restore:

```bash
python3 scripts/sqlite_backup.py create \
  --source data/tg_media_manager.sqlite3 \
  --output-dir data/backups
```

Keep the generated `.sqlite3` and `.manifest.json` files together. See
[`docs/backup-recovery.md`](docs/backup-recovery.md) for verification,
retention, and restore instructions. Schema upgrades are additive and
idempotent, but a verified database backup remains the rollback boundary.

## Search And Indexing

- Filename, tags, authors, face groups, subtitles, and media metadata remain directly searchable.
- BGE text embeddings and OpenCLIP image embeddings provide local semantic ranking. If a model is absent, the API reports the fallback instead of labelling a hash vector as an AI embedding.
- Existing OpenCLIP JSONL caches and face-group CSV manifests are imported into SQLite, avoiding a full inference rerun after an upgrade.
- Full workflows repair missing thumbnails, preserve the earliest original filename, backfill hashes incrementally, and finish with a quality gate. Partial coverage is reported as `warning`, not a false success.
- Timed subtitles use Faster-Whisper when SenseVoice output lacks usable timestamps. Confirmed no-speech results are not repeatedly reprocessed.
- The recommended subtitle engine is `stable-faster-whisper`: it keeps word timestamps, compensates for audio-stream offsets, suppresses silence, and regroups Chinese/Japanese cues to readable lengths. The NAS profile defaults to `medium` + `int8`; use `small` for faster previews.
- Subtitle tuning is available in Settings (`WHISPER_MODEL`, beam size, optional language/prompt, cue length, duration, and silence gap). Raw word timestamps remain in `segments_json`, so cue formatting can be improved without losing recognition timing.

Run the local quality gate before deployment:

```bash
make check
```

Release builds have a stricter clean-source and exact-tag gate:

```bash
make release-gate
make release-build
```

Use the isolated staging profile and promote the exact image that passed the
browser route matrix. See
[`docs/release-process.md`](docs/release-process.md); do not use the normal
development Compose file as release staging because it mounts the configured
media library.

## Vision Builds

The base image does not install ML packages. For local-only face clustering:

```bash
docker compose -f docker-compose.yml -f docker-compose.vision.yml up --build
```

This installs InsightFace, ONNX Runtime, and OpenCV in the container, not on the host.

OpenCLIP image classification is intentionally separate because Torch wheels are large:

```bash
docker compose -f docker-compose.yml -f docker-compose.clip.yml up --build
```

## CLI Commands

```bash
python backend/core/tg_media_library.py --root /media --output-root /media scan
python backend/core/tg_media_library.py --root /media --output-root /media analyze-filenames
python backend/core/tg_media_library.py --root /media --output-root /media classify-keywords
python backend/core/tg_media_library.py --root /media --output-root /media refresh-state
python backend/core/tg_media_library.py --root /media --output-root /media extract-frames --limit 120
python backend/core/tg_media_library.py --root /media --output-root /media face-scan --limit 120
python backend/core/tg_media_library.py --root /media --output-root /media face-cluster
python backend/core/tg_media_library.py --root /media --output-root /media face-cluster-report
python backend/core/tg_media_library.py --root /media --output-root /media apply-face-groups
```

`apply-face-groups` is dry-run by default. Add `--apply` only after reviewing `_MANIFESTS/face_move_plan.csv`.
