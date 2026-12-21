from __future__ import annotations

import hashlib
import math
import re
import struct

TOKEN_RE = re.compile(r"[\w\u3040-\u30ff\u3400-\u9fff]+", re.UNICODE)


def semantic_tokens(text: str) -> list[str]:
    tokens = []
    for token in TOKEN_RE.findall((text or "").lower()):
        token = token.strip("_-")
        if len(token) >= 2:
            tokens.append(token[:48])
    return tokens


def hashed_text_vector(text: str, dim: int = 128) -> list[float]:
    vector = [0.0] * dim
    for token in semantic_tokens(text):
        digest = hashlib.blake2b(token.encode("utf-8", errors="ignore"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[bucket] += sign
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def hash_bits_vector(signature: str, dim: int = 64) -> list[float]:
    cleaned = re.sub(r"[^0-9a-fA-F]", "", signature or "")
    if not cleaned:
        return []
    value = int(cleaned[:16].ljust(16, "0"), 16)
    vector = [1.0 if (value >> bit) & 1 else -1.0 for bit in range(min(dim, 64))]
    if len(vector) < dim:
        vector.extend([0.0] * (dim - len(vector)))
    norm = math.sqrt(sum(item * item for item in vector)) or 1.0
    return [item / norm for item in vector]


def pack_vector(vector: list[float]) -> bytes:
    return struct.pack(f"{len(vector)}f", *vector) if vector else b""


def unpack_vector(blob: bytes | memoryview | None, dim: int) -> list[float]:
    if not blob or dim <= 0:
        return []
    raw = bytes(blob)
    expected = dim * 4
    if len(raw) < expected:
        return []
    return list(struct.unpack(f"{dim}f", raw[:expected]))


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right:
        return 0.0
    count = min(len(left), len(right))
    return float(sum(left[i] * right[i] for i in range(count)))


def batch_cosine_scores(
    query_vector: list[float],
    blobs: list[bytes | memoryview | None],
    dim: int,
) -> list[float]:
    if not blobs or not query_vector or dim <= 0:
        return [0.0] * len(blobs)
    expected = dim * 4
    if len(query_vector) != dim:
        if len(query_vector) < dim:
            return [0.0] * len(blobs)
        q_vec = query_vector[:dim]
    else:
        q_vec = query_vector
    try:
        import numpy as np  # type: ignore

        valid_indices: list[int] = []
        valid_slices: list[bytes] = []
        for idx, blob in enumerate(blobs):
            if not blob:
                continue
            raw = bytes(blob)
            if len(raw) < expected:
                continue
            valid_indices.append(idx)
            valid_slices.append(raw[:expected])
        scores = [0.0] * len(blobs)
        if valid_slices:
            matrix = np.frombuffer(b"".join(valid_slices), dtype=np.float32).reshape(len(valid_slices), dim)
            q_arr = np.asarray(q_vec, dtype=np.float32)
            dots = matrix @ q_arr
            for pos, idx in enumerate(valid_indices):
                scores[idx] = float(dots[pos])
        return scores
    except Exception:
        scores = []
        for blob in blobs:
            vec = unpack_vector(blob, dim)
            scores.append(cosine_similarity(q_vec, vec) if len(vec) == dim else 0.0)
        return scores
