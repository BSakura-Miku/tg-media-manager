"""Keep subtitle search cues consistent with the playable transcript."""
import json
import math

from .vectors import hashed_text_vector, pack_vector


def timed_transcript_segments(segments: list[dict]) -> list[dict]:
    out: list[dict] = []
    for item in segments:
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            continue
        try:
            start = float(item.get("start", item.get("start_seconds")))
            end = float(item.get("end", item.get("end_seconds")))
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(start) or not math.isfinite(end) or start < 0:
            continue
        if end <= start or (start == 0 and end <= 4 and len(str(item.get("text") or "")) > 240):
            continue
        out.append(item)
    return out


def chunk_transcript_segments(
    segments: list[dict],
    max_chars: int = 320,
    max_seconds: float = 45.0,
) -> list[dict]:
    chunks: list[dict] = []
    cur_text_parts: list[str] = []
    cur_chars = 0
    cur_start: float | None = None
    cur_end = 0.0
    for seg in timed_transcript_segments(segments or []):
        text = str(seg["text"]).strip()
        start = float(seg.get("start", seg.get("start_seconds")))
        end = float(seg.get("end", seg.get("end_seconds")))
        if cur_start is None:
            cur_start = start
            cur_end = end
            cur_text_parts = [text]
            cur_chars = len(text)
            continue
        projected_chars = cur_chars + 1 + len(text)
        projected_span = end - cur_start
        if projected_chars > max_chars or projected_span > max_seconds:
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "start_seconds": round(cur_start, 3),
                    "end_seconds": round(cur_end, 3),
                    "text": " ".join(cur_text_parts),
                }
            )
            cur_start = start
            cur_end = end
            cur_text_parts = [text]
            cur_chars = len(text)
        else:
            cur_text_parts.append(text)
            cur_chars = projected_chars
            cur_end = max(cur_end, end)
    if cur_start is not None and cur_text_parts:
        chunks.append(
            {
                "chunk_index": len(chunks),
                "start_seconds": round(cur_start, 3),
                "end_seconds": round(cur_end, 3),
                "text": " ".join(cur_text_parts),
            }
        )
    return chunks


def replace_chunks(conn, media_id: int, segments) -> None:
    """Participate in the caller's transaction, including transcription savepoints."""
    if isinstance(segments, str):
        try:
            segments = json.loads(segments)
        except ValueError:
            segments = []
    conn.execute("DELETE FROM media_subtitle_chunks WHERE media_id=?", (media_id,))
    if not isinstance(segments, list):
        return
    for cue in chunk_transcript_segments(segments):
        vector = hashed_text_vector(cue["text"], dim=128)
        conn.execute(
            """INSERT INTO media_subtitle_chunks
            (media_id,chunk_index,start_seconds,end_seconds,text,dim,vector)
            VALUES (?,?,?,?,?,?,?)""",
            (media_id, cue["chunk_index"], cue["start_seconds"], cue["end_seconds"],
             cue["text"][:1000], len(vector), pack_vector(vector)),
        )
