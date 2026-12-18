# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast C++ ``_bpy._angelo_reduce`` nearest-surface BVH queries with transparent fallback."""

import numpy as np


def try_native_bvh_nearest(verts, tris, *, with_tri=False):
    """Return a TBB-parallel C++ nearest-surface query ``(points, normals[, tri_idx])``, or ``None``."""
    v32 = np.ascontiguousarray(verts, dtype=np.float32)
    t32 = (np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
           if len(tris) else np.zeros((0, 3), dtype=np.int32))
    if len(v32) == 0 or len(t32) == 0:
        return None
    try:
        from _bpy import _angelo_reduce
        surf = _angelo_reduce.surface(v32, t32)
        _angelo_reduce.nearest(surf, v32[:1], normals=True)
    except (ImportError, AttributeError, TypeError, ValueError, RuntimeError):
        return None

    def _query(pts):
        arr = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
        if not len(arr):
            z = np.zeros((0, 3), dtype=np.float64)
            return (z, z.copy(), np.zeros(0, dtype=np.int64)) if with_tri else (z, z.copy())
        _d, tb, pb, nb = _angelo_reduce.nearest(
            surf, np.ascontiguousarray(arr, dtype=np.float32), normals=True)
        out_p = np.frombuffer(pb, dtype=np.float32).reshape(-1, 3).astype(np.float64)
        out_n = np.frombuffer(nb, dtype=np.float32).reshape(-1, 3).astype(np.float64)
        if with_tri:
            return out_p, out_n, np.frombuffer(tb, dtype=np.int32).astype(np.int64)
        return out_p, out_n

    return _query
