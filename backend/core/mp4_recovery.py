"""Recover preview frames from a damaged MP4 without modifying its source."""

from __future__ import annotations

import math
import struct
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image

# Bound work across the frame pool. Recovery is only for small, non-fragmented AVC files.
MAX_FILE = 256 * 1024 * 1024
MAX_INDEX = 16 * 1024 * 1024
MAX_SAMPLE = 8 * 1024 * 1024
_LOCK = threading.Lock()
_START = b"\0\0\0\1"
_FTYP = struct.pack(">I", 32) + b"ftypisom\0\0\2\0isomiso2avc1mp41"


def _u32(data, offset):
    return struct.unpack_from(">I", data, offset)[0]


def _layout(src, size):
    """Require an intact terminal moov/mvhd and a damaged MP4 data boundary."""
    start = max(0, size - MAX_INDEX)
    src.seek(start)
    tail = src.read(size - start)
    pos = tail.rfind(b"moov")
    if pos < 4 or tail[pos + 8 : pos + 12] != b"mvhd" or _u32(tail, pos - 4) != len(tail) - pos + 4:
        raise ValueError("no complete terminal moov")
    moov = start + pos - 4
    src.seek(0)
    head = src.read(4096)
    if not any(head):
        if moov <= 40:
            raise ValueError("no media")
        return _FTYP + struct.pack(">I", moov - 32) + b"mdat", tail[pos - 4 :]
    if head[4:8] != b"ftyp":
        raise ValueError("not MP4")
    offset = _u32(head, 0)
    while 8 <= offset <= len(head) - 8 and offset + 8 < moov:
        kind = head[offset + 4 : offset + 8]
        length = _u32(head, offset)
        if kind == b"mdat" and length != 1 and offset + length != moov:
            return head[:offset] + struct.pack(">I", moov - offset), tail[pos - 4 :]
        if kind not in (b"free", b"wide", b"skip") or length < 8:
            break
        offset += length
    raise ValueError("unsupported or intact layout")


def _parameters(index):
    """Read SPS/PPS for a single AVC stream with 4-byte NAL lengths."""
    pos = index.find(b"avcC")
    if pos < 4 or index.count(b"avcC") != 1:
        raise ValueError("ambiguous AVC configuration")
    end = pos - 4 + _u32(index, pos - 4)
    if end > len(index) or end < pos + 11 or index[pos + 4] != 1 or index[pos + 8] & 3 != 3:
        raise ValueError("unsupported AVC configuration")
    i = pos + 9
    raw = bytearray()
    for kind in (7, 8):
        count = index[i] & (31 if kind == 7 else 255)
        i += 1
        if not count:
            raise ValueError("missing parameter set")
        for _ in range(count):
            length = struct.unpack_from(">H", index, i)[0]
            i += 2
            if not length or i + length > end or index[i] & 31 != kind:
                raise ValueError("bad parameter set")
            raw.extend(_START + index[i : i + length])
            i += length
    return raw


def _sample(data, keyframe):
    i = 0
    raw = bytearray()
    idr = False
    while i < len(data):
        if i + 4 >= len(data):
            return None
        length = _u32(data, i)
        i += 4
        if length == 0 or i + length > len(data) or data[i] & 128:
            return None
        if keyframe:
            idr |= (data[i] & 31) == 5
            raw.extend(_START + data[i : i + length])
        i += length
    return raw if not keyframe or idr else None


def _keyframes(copy, end):
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=pos,size,flags,pts_time,dts_time",
            "-of",
            "compact=p=0:nk=0",
            str(copy),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=20,
    )
    clean = []
    with copy.open("rb") as src:
        for line in probe.stdout.splitlines():
            fields = dict(part.split(b"=", 1) for part in line.split(b"|") if b"=" in part)
            if b"pos" not in fields:
                continue
            offset = int(fields[b"pos"])
            size = int(fields[b"size"])
            if not (0 < size <= MAX_SAMPLE and 0 <= offset <= end - size):
                raise ValueError("invalid packet bounds")
            src.seek(offset)
            key = b"K" in fields[b"flags"]
            if _sample(src.read(size), key) is None:
                # Never mix earlier, possibly unrelated, bytes with the valid suffix.
                clean.clear()
            elif key:
                timestamp: float | None = None
                for field_name in (b"pts_time", b"dts_time"):
                    raw_time = fields.get(field_name)
                    if not raw_time:
                        continue
                    try:
                        parsed_time = float(raw_time)
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(parsed_time) and parsed_time >= 0:
                        timestamp = parsed_time
                        break
                if timestamp is not None:
                    clean.append((timestamp, offset, size))
    return sorted(clean)


def _decode(raw, out):
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "1",
            "-max_pixels",
            "16777216",
            "-f",
            "h264",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-vf",
            "scale=640:640:force_original_aspect_ratio=decrease",
            "-q:v",
            "3",
            "-c:v",
            "mjpeg",
            "-f",
            "image2pipe",
            "pipe:1",
        ],
        check=False,
        input=raw,
        capture_output=True,
        timeout=10,
    )
    if result.returncode or result.stderr or len(result.stdout) <= 1024:
        return False
    with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as handle:
        tmp = Path(handle.name)
    try:
        tmp.write_bytes(result.stdout)
        with Image.open(tmp) as image:
            if max(high - low for low, high in image.convert("RGB").getextrema()) < 12:
                return False
        tmp.replace(out)
        return True
    finally:
        tmp.unlink(missing_ok=True)


def recover_frames(path: Path, out_dir: Path, cancelled=lambda: False):
    """Return up to three (time, JPEG) pairs. Fail closed for unknown layouts."""
    if path.suffix.lower() not in {".mp4", ".m4v"}:
        return []
    try:
        with _LOCK, path.open("rb") as src, tempfile.TemporaryDirectory() as work:
            size = src.seek(0, 2)
            if cancelled() or not 40 < size <= MAX_FILE:
                return []
            header, index = _layout(src, size)
            params = _parameters(index)
            copy = Path(work) / "preview.mp4"
            src.seek(len(header))
            with copy.open("wb") as dst:
                dst.write(header)
                remaining = size - len(header)
                while remaining:
                    chunk = src.read(min(1048576, remaining))
                    if not chunk or cancelled():
                        return []
                    dst.write(chunk)
                    remaining -= len(chunk)
            keys = _keyframes(copy, size - len(index))
            if not keys:
                return []
            recovered = []
            tried = set()
            for fraction in (0.5, 0.2, 0.8, 0.35, 0.65, 0.1, 0.9, 0, 1):
                stamp, offset, length = keys[round(fraction * (len(keys) - 1))]
                if cancelled():
                    return []
                if offset in tried:
                    continue
                tried.add(offset)
                src.seek(offset)
                sample = _sample(src.read(length), True)
                out = out_dir / f"recovered_{offset}.jpg"
                if sample and _decode(params + sample, out):
                    recovered.append((stamp, out))
                    if len(recovered) == 3:
                        break
            return sorted(recovered)
    except (OSError, ValueError, IndexError, KeyError, struct.error, subprocess.SubprocessError):
        return []
