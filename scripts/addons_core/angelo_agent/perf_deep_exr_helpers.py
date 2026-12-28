# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compact binary incremental-undo codec & evaluated polygon estimator for heavy scenes."""

import base64
import json
import struct
import zlib

import numpy as np


def estimate_evaluated_polys(obj):
    """Estimate evaluated viewport polygon count across Subsurf/Multires/Array/Mirror/Solidify modifiers."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return 0
    polys = float(len(obj.data.polygons))
    for mod in getattr(obj, "modifiers", ()):
        if not getattr(mod, "show_viewport", True):
            continue
        mt = mod.type
        if mt in {"SUBSURF", "MULTIRES"}:
            polys *= 4.0 ** max(0, min(6, int(getattr(mod, "levels", 0))))
        elif mt == "ARRAY" and getattr(mod, "fit_type", "FIXED_COUNT") == "FIXED_COUNT":
            polys *= max(1, min(1024, int(getattr(mod, "count", 1))))
        elif mt == "MIRROR":
            axes = sum(1 for a in getattr(mod, "use_axis", (False, False, False)) if a)
            polys *= float(1 << max(0, axes))
        elif mt == "SOLIDIFY":
            polys *= 2.0
    return int(polys)


def pack_inc_undo_state(base_arr, deltas_list):
    """Pack incremental undo state into compact zlib-compressed base64 binary (10x-30x smaller than JSON)."""
    n_v = int(base_arr.shape[0])
    buf = bytearray()
    buf.extend(struct.pack("<II", n_v, len(deltas_list)))
    buf.extend(np.ascontiguousarray(base_arr, dtype=np.float32).tobytes())
    for delta in deltas_list:
        buf.extend(struct.pack("<I", len(delta)))
        if delta:
            idx_a = np.array([int(d[0]) for d in delta], dtype=np.uint32)
            off_a = np.array([[float(d[1]), float(d[2]), float(d[3])] for d in delta], dtype=np.float32)
            buf.extend(idx_a.tobytes())
            buf.extend(off_a.tobytes())
    compressed = zlib.compress(bytes(buf), level=1)
    return "ANGELO_INCU2:" + base64.b64encode(compressed).decode("ascii")


MAX_INCU2_BYTES = 128 * 1024 * 1024


def unpack_inc_undo_state(raw):
    """Unpack either compact binary v2 incremental undo (bomb-capped) or legacy JSON v1 format."""
    if isinstance(raw, str) and raw.startswith("ANGELO_INCU2:"):
        try:
            comp = base64.b64decode(raw[13:], validate=True)
            dobj = zlib.decompressobj()
            data = dobj.decompress(comp, MAX_INCU2_BYTES + 1)
            if len(data) > MAX_INCU2_BYTES or not dobj.eof:
                raise ValueError(f"Incremental undo payload exceeds {MAX_INCU2_BYTES} byte safety cap")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Corrupt incremental undo payload: {exc}") from exc

        if len(data) < 8:
            raise ValueError("Truncated incremental undo header")
        off = 0
        n_v, n_deltas = struct.unpack_from("<II", data, off)
        off += 8
        base_bytes = n_v * 12
        if base_bytes < 0 or off + base_bytes > len(data):
            raise ValueError("Truncated incremental undo base vertex buffer")
        base = np.frombuffer(data, dtype=np.float32, count=n_v * 3, offset=off).reshape((n_v, 3)).copy()
        off += base_bytes
        deltas = []
        for _ in range(n_deltas):
            if off + 4 > len(data):
                raise ValueError("Truncated incremental undo delta header")
            (cnt,) = struct.unpack_from("<I", data, off)
            off += 4
            if cnt:
                need = cnt * 16
                if off + need > len(data):
                    raise ValueError("Truncated incremental undo delta payload")
                idx_a = np.frombuffer(data, dtype=np.uint32, count=cnt, offset=off)
                off += cnt * 4
                off_a = np.frombuffer(data, dtype=np.float32, count=cnt * 3, offset=off).reshape((cnt, 3))
                off += cnt * 12
                if n_v > 0 and int(idx_a.max()) >= n_v:
                    raise ValueError("Out-of-bounds vertex index in incremental undo payload")
                deltas.append([[int(idx_a[i]), float(off_a[i, 0]), float(off_a[i, 1]), float(off_a[i, 2])] for i in range(cnt)])
            else:
                deltas.append([])
        return base, deltas
    if isinstance(raw, str) and raw.startswith("{"):
        st = json.loads(raw)
        base = np.array(st["base"], dtype=np.float32).reshape((-1, 3))
        return base, list(st.get("deltas") or [])
    return None, None
