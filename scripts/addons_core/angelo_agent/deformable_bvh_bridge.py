# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone ctypes bridge to ``bf_intern_angelo_deformable`` batched BVH + pseudo-normal queries.

Lazy-imports ``numpy`` so pure-Python callers and bare-Python governance gates remain dependency-free.
Falls back cleanly to ``None`` when the native library or BVH query symbols are unavailable.
"""

import ctypes

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)

_BVH_LIB_TRIED = False
_BVH_LIB_CACHE = None


def _f32_ptr(arr):
    if arr is None:
        return _c_f32_p()
    return arr.ctypes.data_as(_c_f32_p)


def _i32_ptr(arr):
    if arr is None:
        return _c_i32_p()
    return arr.ctypes.data_as(_c_i32_p)


def _load_bvh_lib():
    global _BVH_LIB_TRIED, _BVH_LIB_CACHE
    if _BVH_LIB_TRIED:
        return _BVH_LIB_CACHE
    _BVH_LIB_TRIED = True
    try:
        from . import deformable_native_bridge as dnb
        lib = dnb._load_library()
    except Exception:
        return None
    if lib is None:
        return None
    for sym in ("angelo_def_bvh_create", "angelo_def_bvh_destroy", "angelo_def_bvh_query"):
        if not hasattr(lib, sym):
            return None
    lib.angelo_def_bvh_create.argtypes = [_c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32]
    lib.angelo_def_bvh_create.restype = ctypes.c_void_p
    lib.angelo_def_bvh_destroy.argtypes = [ctypes.c_void_p]
    lib.angelo_def_bvh_destroy.restype = None
    lib.angelo_def_bvh_query.argtypes = [
        ctypes.c_void_p,
        _c_f32_p,
        ctypes.c_int32,
        ctypes.c_float,
        _c_f32_p,
        _c_f32_p,
        _c_f32_p,
        _c_i32_p,
        _c_f32_p,
    ]
    lib.angelo_def_bvh_query.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_count_mesh_crossings"):
        lib.angelo_def_count_mesh_crossings.argtypes = [
            _c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32,
        ]
        lib.angelo_def_count_mesh_crossings.restype = ctypes.c_int32
    _BVH_LIB_CACHE = lib
    return lib


def try_count_mesh_crossings(verts, tris, *, max_pairs=256):
    """Run C++ meshlet-accelerated self-crossing check if exported; return dict or None."""
    lib = _load_bvh_lib()
    if lib is None or not hasattr(lib, "angelo_def_count_mesh_crossings"):
        return None
    import numpy as np

    v_arr = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
    t_arr = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
    if len(v_arr) == 0 or len(t_arr) == 0:
        return {"crossing_count": 0, "pairs": [], "backend": "NATIVE_CPP_MESHLET"}
    mp = max(0, int(max_pairs))
    pair_buf = np.empty((mp, 2), dtype=np.int32) if mp > 0 else np.zeros((0, 2), dtype=np.int32)
    rc = int(lib.angelo_def_count_mesh_crossings(
        _f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr),
        _i32_ptr(pair_buf) if mp > 0 else _c_i32_p(), mp,
    ))
    if rc < 0:
        return None
    n_pairs = min(rc, mp)
    pairs = [(int(pair_buf[i, 0]), int(pair_buf[i, 1])) for i in range(n_pairs)]
    return {"crossing_count": rc, "pairs": pairs, "backend": "NATIVE_CPP_MESHLET"}


def bvh_native_available():
    """Return True iff the bundled native library exports the batched BVH query ABI."""
    return _load_bvh_lib() is not None


def reset_bvh_cache():
    """Reset cached library lookup (used by unit tests switching library paths)."""
    global _BVH_LIB_TRIED, _BVH_LIB_CACHE
    _BVH_LIB_TRIED = False
    _BVH_LIB_CACHE = None


class NativeBvh:
    """Multi-threaded C++17 BVH closest-point + angle-weighted pseudo-normal query handle."""

    def __init__(self, verts, tris):
        import numpy as np

        self._handle = None
        self._lib = _load_bvh_lib()
        if self._lib is None:
            raise RuntimeError("Native batched BVH query library is unavailable")
        v_arr = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
        t_arr = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
        if len(v_arr) == 0 or len(t_arr) == 0:
            raise ValueError("NativeBvh requires non-empty vertices and triangles")
        if not np.all(np.isfinite(v_arr)):
            raise ValueError("NativeBvh received non-finite collider vertices")
        if int(t_arr.min()) < 0 or int(t_arr.max()) >= len(v_arr):
            raise ValueError("NativeBvh received out-of-range triangle vertex indices")
        handle = self._lib.angelo_def_bvh_create(
            _f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr),
        )
        if not handle:
            raise RuntimeError("Failed to construct NativeBvh handle")
        self._handle = handle
        self.num_verts = len(v_arr)
        self.num_tris = len(t_arr)

    def close(self):
        if self._handle is not None and self._lib is not None:
            self._lib.angelo_def_bvh_destroy(self._handle)
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.close()
        return False

    def __del__(self):
        self.close()

    def query(self, points, *, max_radius=0.0, return_tri=False, return_bary=False):
        """Batch-query closest point, pseudo-normal, signed distance, and optional tri/bary."""
        import numpy as np

        if self._handle is None:
            raise RuntimeError("NativeBvh handle has been closed")
        pts = np.asarray(points, dtype=np.float64)
        n = len(pts)
        if n == 0:
            empty_v = np.zeros((0, 3), dtype=np.float64)
            empty_s = np.zeros(0, dtype=np.float64)
            if not return_tri and not return_bary:
                return empty_v, empty_v.copy(), empty_s
            out = [empty_v, empty_v.copy(), empty_s]
            if return_tri:
                out.append(np.zeros(0, dtype=np.int32))
            if return_bary:
                out.append(np.zeros((0, 3), dtype=np.float64))
            return tuple(out)

        if pts.ndim != 2 or pts.shape[1] != 3 or not np.all(np.isfinite(pts)):
            raise ValueError("NativeBvh query received non-finite coordinates")
        p_f32 = np.ascontiguousarray(pts, dtype=np.float32)
        near = np.empty((n, 3), dtype=np.float32)
        nrm = np.empty((n, 3), dtype=np.float32)
        sd = np.empty(n, dtype=np.float32)
        tri = np.empty(n, dtype=np.int32) if return_tri else None
        bary = np.empty((n, 3), dtype=np.float32) if return_bary else None

        rc = self._lib.angelo_def_bvh_query(
            self._handle,
            _f32_ptr(p_f32),
            n,
            float(max_radius),
            _f32_ptr(near),
            _f32_ptr(nrm),
            _f32_ptr(sd),
            _i32_ptr(tri),
            _f32_ptr(bary),
        )
        if rc != 0:
            raise RuntimeError("NativeBvh query failed (rc=%d)" % int(rc))
        near_d = near.astype(np.float64)
        nrm_d = nrm.astype(np.float64)
        sd_d = sd.astype(np.float64)
        if not (np.all(np.isfinite(near_d)) and np.all(np.isfinite(nrm_d)) and np.all(np.isfinite(sd_d))):
            raise ValueError("NativeBvh query produced non-finite output")
        if not return_tri and not return_bary:
            return near_d, nrm_d, sd_d
        out = [near_d, nrm_d, sd_d]
        if return_tri:
            out.append(tri)
        if return_bary:
            out.append(bary.astype(np.float64))
        return tuple(out)


def try_create_native_bvh(verts, tris):
    """Create a ``NativeBvh`` when supported, or return ``None`` cleanly on fallback."""
    if not bvh_native_available():
        return None
    try:
        return NativeBvh(verts, tris)
    except (RuntimeError, OSError):
        return None
