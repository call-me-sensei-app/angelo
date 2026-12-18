# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded valid-JSON formatting and cached context-folder GIS reading (split from ``gis_geopackage``)."""

import json
import threading
from pathlib import Path

from .gis_crs import (
    MAX_GPKG_BYTES,
    MAX_LAYERS,
    MAX_REFERENCE_CHARS,
    MAX_TEXT_GIS_BYTES,
    _detect_format,
)

_CONTEXT_GIS_LOCK = threading.Lock()
_CONTEXT_GIS_CACHE = {}   # (root, relative, size, mtime_ns) -> (gis_format, utf8_bytes); capped at 8 entries.


def _format_bounded_json(summary, max_chars=MAX_REFERENCE_CHARS):
    """Serialize ``summary`` to valid JSON guaranteed to fit within ``max_chars`` (never raw-sliced)."""
    max_chars = max(512, int(max_chars))
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if len(text) <= max_chars:
        return text

    doc = dict(summary)
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= max_chars:
        return text

    feats = [
        {k: v for k, v in f.items() if k != "coordinates_sample"}
        for f in (doc.get("features") or ())
    ]
    doc["features"] = feats
    doc["output_compacted"] = True
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= max_chars:
        return text

    lo, hi, best = 0, len(feats), None
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = dict(doc)
        cand["features"] = feats[:mid]
        cand["returned_features"] = mid
        cand["feature_sample_count"] = mid
        cand["truncated"] = True
        cand["output_truncated"] = True
        if cand.get("next_offset") is None and mid < len(feats):
            cand["next_offset"] = int(cand.get("offset", 0)) + mid
        encoded = json.dumps(cand, ensure_ascii=False, separators=(",", ":"))
        if len(encoded) <= max_chars:
            best = encoded
            lo = mid + 1
        else:
            hi = mid - 1
    if best is not None:
        return best

    slim_layers = [
        {"name": l.get("name"), "crs": l.get("crs"), "feature_count": l.get("feature_count"), "bounds": l.get("bounds")}
        for l in (doc.get("layers") or ())[:MAX_LAYERS]
    ]
    slim = {
        "format": doc.get("format"),
        "layer_count": doc.get("layer_count", len(slim_layers)),
        "layers": slim_layers,
        "total_features": doc.get("total_features", 0),
        "returned_features": 0,
        "truncated": True,
        "output_truncated": True,
        "features": [],
    }
    return json.dumps(slim, ensure_ascii=False, separators=(",", ":"))


def _slice_utf8(encoded, start, length):
    """Slice ``encoded`` UTF-8 bytes at valid character boundaries (never splitting a multi-byte sequence)."""
    total = len(encoded)
    if start >= total:
        return "", total, None
    s = start
    while s < total and (encoded[s] & 0xC0) == 0x80:
        s += 1
    end = min(total, s + max(1, length))
    for cut in range(4):
        try:
            chunk = encoded[s:max(s, end - cut)].decode("utf-8")
            real_end = s + len(chunk.encode("utf-8"))
            return chunk, real_end, (real_end if real_end < total else None)
        except UnicodeDecodeError:
            if cut == 3:
                chunk = encoded[s:end].decode("utf-8", errors="replace")
                return chunk, end, (end if end < total else None)
    return "", s, None


def read_context_folder_gis(workspace, relative, start=0, length=16384, *, render_bytes_fn):
    """Read and cache a structured GIS summary from a ``context_folder.ReadOnlyFolder``."""
    suffix = Path(relative).suffix.lower()
    limit = MAX_GPKG_BYTES if suffix == ".gpkg" else MAX_TEXT_GIS_BYTES

    def _stat_key():
        with workspace._file_entry(relative, limit) as (_folder, _name, info):
            return (str(workspace.root), relative, info.st_size, info.st_mtime_ns)

    key = workspace._scoped(_stat_key)
    with _CONTEXT_GIS_LOCK:
        cached = _CONTEXT_GIS_CACHE.get(key)
    if cached is not None:
        fmt, encoded = cached
    else:
        raw = workspace.read_file(relative, limit=limit)
        fmt = _detect_format(Path(relative).name, raw)
        encoded = render_bytes_fn(raw, Path(relative).name).encode("utf-8")
        with _CONTEXT_GIS_LOCK:
            if len(_CONTEXT_GIS_CACHE) >= 8:
                _CONTEXT_GIS_CACHE.pop(next(iter(_CONTEXT_GIS_CACHE)))
            _CONTEXT_GIS_CACHE[key] = (fmt, encoded)
    chunk, _end, nxt = _slice_utf8(encoded, start, length)
    result = {"path": relative, "text": chunk, "bytes": len(encoded), "start": start, "untrusted": True, "gis_format": fmt}
    if nxt is not None:
        result["next_start"] = nxt
    return result
