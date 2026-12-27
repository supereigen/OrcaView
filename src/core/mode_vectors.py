"""Lossless, independently readable columns for large vibrational reports."""

import base64
import zlib
from functools import lru_cache

import numpy as np

from core.cancellation import parsing_checkpoint


def pack(column):
    vec = np.array(column, dtype="<f8").reshape(-1, 3)
    if len(vec) < 192:
        return vec.tolist()
    return {
        "z64": base64.b64encode(zlib.compress(vec.tobytes(), 1)).decode("ascii"),
        "n": len(vec),
        "peak": float(np.linalg.norm(vec, axis=1).max()),
    }


@lru_cache(32)
def _unpack(s, n):
    if not 0 < n <= 1000000:
        raise ValueError("Invalid mode length")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(base64.b64decode(s, validate=True), n * 24 + 1)
    if not decoder.eof or len(raw) != n * 24:
        raise ValueError("Incomplete mode column")
    return np.frombuffer(raw, dtype="<f8").reshape(n, 3)


def column_array(data):
    if isinstance(data, dict):
        return _unpack(data["z64"], data["n"])
    return np.asarray(data, dtype=float)


def columns(lines, size, *, hess=False):
    """Validate a group at a time. Missing cells are not measured zeroes."""
    result = {}
    rejected = set()
    current = []
    seen = set()
    declared = not hess

    def commit():
        if not current:
            return
        for j, c in enumerate(current):
            if (
                c in result
                or c in rejected
                or len(seen) != size
                or not np.isfinite(matrix[:, j]).all()
            ):
                result.pop(c, None)
                rejected.add(c)
            else:
                result[c] = pack(matrix[:, j])

    for line in lines:
        parts = line.split()
        if not parts:
            continue
        if not declared:
            if parts != [str(size), str(size)]:
                return {}
            declared = True
            continue
        if not parts[0].isdigit():
            continue
        # A full row of literal integer zeros is data as well.
        if all(p.isdigit() for p in parts) and not (
            current
            and len(parts) == len(current) + 1
            and len(seen) < size
            and not (len(set(parts)) == len(parts) and int(parts[0]) > current[-1])
        ):
            parsing_checkpoint()
            commit()
            current = list(map(int, parts))
            seen = set()
            if len(set(current)) != len(current) or any(c >= size for c in current):
                rejected.update(current)
                current = []
                continue
            matrix = np.full((size, len(current)), np.nan)
        elif current:
            row = int(parts[0])
            if row % 256 == 0:
                parsing_checkpoint()
            if row >= size or row in seen:
                rejected.update(current)
                continue
            seen.add(row)
            if len(parts) != len(current) + 1:
                continue
            try:
                matrix[row] = [
                    float(x.replace("D", "E").replace("d", "e")) for x in parts[1:]
                ]
            except ValueError:
                for j, token in enumerate(parts[1:]):
                    try:
                        matrix[row, j] = float(token.upper().replace("D", "E"))
                    except ValueError:
                        pass
    commit()
    return result
