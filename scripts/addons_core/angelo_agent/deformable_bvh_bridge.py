# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone ctypes bridge to ``bf_intern_angelo_deformable`` batched BVH + pseudo-normal queries.

Lazy-imports ``numpy`` so pure-Python callers and bare-Python governance gates remain dependency-free.
Falls back cleanly to ``None`` when the native library or BVH query symbols are unavailable.
"""

import ctypes
import threading

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)

CLEARANCE_STATE_NAMES = {
    0: "DISJOINT",
    1: "NEAR_GAP",
    2: "CONTACT",
    3: "INTERSECTING",
}


class _ClearanceResultC(ctypes.Structure):
    _fields_ = [
        ("min_dist_m", ctypes.c_double),
        ("surface_dist_m", ctypes.c_double),
        ("aabb_gap_m", ctypes.c_double),
        ("penetration_m", ctypes.c_double),
        ("point_a", ctypes.c_double * 3),
        ("point_b", ctypes.c_double * 3),
        ("tri_a", ctypes.c_int32),
        ("tri_b", ctypes.c_int32),
        ("crossing_pairs", ctypes.c_int32),
        ("contained", ctypes.c_int32),
        ("state", ctypes.c_int32),
    ]


class _UvQualityResultC(ctypes.Structure):
    _fields_ = [
        ("p95_stretch", ctypes.c_float),
        ("flipped_ratio", ctypes.c_float),
        ("zero_area_ratio", ctypes.c_float),
        ("flipped_count", ctypes.c_int32),
        ("zero_area_count", ctypes.c_int32),
        ("valid_tris", ctypes.c_int32),
        ("canonical_hash", ctypes.c_uint64),
    ]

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
    try:
        from . import deformable_native_bridge as dnb
        lib = dnb._load_library()
    except (ImportError, OSError, RuntimeError):
        return None
    if lib is None:
        _BVH_LIB_TRIED = True
        return None
    for sym in ("angelo_def_bvh_create", "angelo_def_bvh_destroy", "angelo_def_bvh_query"):
        if not hasattr(lib, sym):
            _BVH_LIB_TRIED = True
            return None
    for fn_name, argtypes, restype in (
        ("angelo_def_bvh_create", [_c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32], ctypes.c_void_p),
        ("angelo_def_bvh_destroy", [ctypes.c_void_p], None),
        ("angelo_def_bvh_query", [ctypes.c_void_p, _c_f32_p, ctypes.c_int32, ctypes.c_float, _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p, _c_f32_p], ctypes.c_int32),
    ):
        fn = getattr(lib, fn_name)
        fn.argtypes, fn.restype = argtypes, restype
    for fn_name, argtypes, restype in (
        ("angelo_def_bvh_create_geom_only", [_c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32], ctypes.c_void_p),
        ("angelo_def_bvh_refit", [ctypes.c_void_p, _c_f32_p, ctypes.c_int32], ctypes.c_int32),
        ("angelo_def_count_mesh_crossings", [_c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32], ctypes.c_int32),
        ("angelo_def_bvh_raycast_batch", [ctypes.c_void_p, _c_f32_p, _c_f32_p, ctypes.c_int32, ctypes.c_float, _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p], ctypes.c_int32),
        ("angelo_def_hair_resolve_clearance", [ctypes.c_void_p, ctypes.c_void_p, _c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32, _c_f32_p, _c_i32_p, _c_i32_p, ctypes.c_float, ctypes.c_float, ctypes.c_int32, ctypes.c_int32, _c_i32_p], ctypes.c_int32),
        ("angelo_def_bvh4_create", [_c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32], ctypes.c_void_p),
        ("angelo_def_bvh4_destroy", [ctypes.c_void_p], None),
        ("angelo_def_bvh4_clearance", [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double, ctypes.c_double, ctypes.POINTER(_ClearanceResultC)], ctypes.c_int32),
        ("angelo_def_uv_quality_batch", [_c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32, _c_f32_p, ctypes.POINTER(_UvQualityResultC)], ctypes.c_int32),
    ):
        if (fn := getattr(lib, fn_name, None)) is not None:
            fn.argtypes, fn.restype = argtypes, restype
    _BVH_LIB_TRIED = True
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

    def __init__(self, verts, tris, *, geom_only=False):
        import numpy as np

        self._handle = None
        self._lock = threading.RLock()
        self._lib = _load_bvh_lib()
        if self._lib is None:
            raise RuntimeError("Native batched BVH query library is unavailable")
        v_raw = np.asarray(verts, dtype=np.float64)
        t_raw = np.asarray(tris)
        if v_raw.ndim != 2 or v_raw.shape[1] != 3 or t_raw.ndim != 2 or t_raw.shape[1] != 3:
            raise ValueError(f"NativeBvh requires (N, 3) verts and (T, 3) tris, got {v_raw.shape} and {t_raw.shape}")
        if len(v_raw) == 0 or len(t_raw) == 0:
            raise ValueError("NativeBvh requires non-empty vertices and triangles")
        if not np.all(np.isfinite(v_raw)):
            raise ValueError("NativeBvh received non-finite collider vertices")
        if not np.issubdtype(t_raw.dtype, np.integer) or t_raw.dtype == np.bool_:
            raise ValueError(f"NativeBvh triangles must be integer indices, got {t_raw.dtype}")
        if int(t_raw.min()) < 0 or int(t_raw.max()) >= len(v_raw):
            raise ValueError("NativeBvh received out-of-range triangle vertex indices")
        v_arr = np.ascontiguousarray(v_raw, dtype=np.float32)
        t_arr = np.ascontiguousarray(t_raw, dtype=np.int32)
        ctor = (
            getattr(self._lib, "angelo_def_bvh_create_geom_only", self._lib.angelo_def_bvh_create)
            if geom_only else self._lib.angelo_def_bvh_create
        )
        handle = ctor(_f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr))
        if not handle:
            raise RuntimeError("Failed to construct NativeBvh handle")
        self._handle = handle
        self.num_verts, self.num_tris, self.geom_only = len(v_arr), len(t_arr), bool(geom_only)

    def close(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:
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

    def refit(self, verts):
        """In-place O(N) BVH AABB and angle-weighted pseudo-normal refit for updated vertices."""
        import numpy as np

        v_raw = np.asarray(verts, dtype=np.float64)
        if v_raw.ndim != 2 or v_raw.shape != (self.num_verts, 3):
            raise ValueError(f"NativeBvh refit requires shape ({self.num_verts}, 3), got {v_raw.shape}")
        if not np.all(np.isfinite(v_raw)):
            raise ValueError("NativeBvh refit received non-finite vertices")
        v_arr = np.ascontiguousarray(v_raw, dtype=np.float32)
        with self._lock:
            if self._handle is None:
                raise RuntimeError("NativeBvh handle has been closed")
            fn = getattr(self._lib, "angelo_def_bvh_refit", None)
            if fn is None:
                return False
            rc = int(fn(self._handle, _f32_ptr(v_arr), len(v_arr)))
        if rc != 0:
            raise RuntimeError("NativeBvh refit failed (rc=%d)" % rc)
        return True

    def query(self, points, *, max_radius=0.0, return_tri=False, return_bary=False):
        """Batch-query closest point, pseudo-normal, signed distance, and optional tri/bary."""
        import numpy as np

        pts = np.asarray(points, dtype=np.float64)
        n = len(pts)
        if n == 0:
            empty_v, empty_s = np.zeros((0, 3), dtype=np.float64), np.zeros(0, dtype=np.float64)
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
        near, nrm, sd = np.empty((n, 3), dtype=np.float32), np.empty((n, 3), dtype=np.float32), np.empty(n, dtype=np.float32)
        tri = np.empty(n, dtype=np.int32) if return_tri else None
        bary = np.empty((n, 3), dtype=np.float32) if return_bary else None
        with self._lock:
            if self._handle is None:
                raise RuntimeError("NativeBvh handle has been closed")
            rc = self._lib.angelo_def_bvh_query(
                self._handle, _f32_ptr(p_f32), n, float(max_radius),
                _f32_ptr(near), _f32_ptr(nrm), _f32_ptr(sd), _i32_ptr(tri), _f32_ptr(bary),
            )
        if rc != 0:
            raise RuntimeError("NativeBvh query failed (rc=%d)" % int(rc))
        near_d, nrm_d, sd_d = near.astype(np.float64), nrm.astype(np.float64), sd.astype(np.float64)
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

    def raycast_batch(self, origins, dirs, *, max_dist=1e6):
        """Multi-threaded C++ Moller-Trumbore BVH raycast batch."""
        import numpy as np

        o_raw = np.asarray(origins, dtype=np.float64)
        d_raw = np.asarray(dirs, dtype=np.float64)
        if o_raw.ndim != 2 or o_raw.shape[1] != 3 or d_raw.shape != o_raw.shape:
            raise ValueError(f"raycast_batch requires matching (N, 3) origins/dirs, got {o_raw.shape} vs {d_raw.shape}")
        if not (np.all(np.isfinite(o_raw)) and np.all(np.isfinite(d_raw))):
            raise ValueError("raycast_batch origins/dirs contain non-finite values")
        o_arr = np.ascontiguousarray(o_raw, dtype=np.float32)
        d_arr = np.ascontiguousarray(d_raw, dtype=np.float32)
        n = len(o_arr)
        if n == 0:
            return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.float32), np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.int32)
        hpos, hnrm = np.empty((n, 3), dtype=np.float32), np.empty((n, 3), dtype=np.float32)
        hdist, htri = np.empty(n, dtype=np.float32), np.empty(n, dtype=np.int32)
        with self._lock:
            if self._handle is None or not hasattr(self._lib, "angelo_def_bvh_raycast_batch"):
                return None
            rc = self._lib.angelo_def_bvh_raycast_batch(
                self._handle, _f32_ptr(o_arr), _f32_ptr(d_arr), n, float(max_dist),
                _f32_ptr(hpos), _f32_ptr(hnrm), _f32_ptr(hdist), _i32_ptr(htri),
            )
        return None if rc != 0 else (hpos, hnrm, hdist, htri)


def resolve_hair_clearance_native(body_bvh, positions, *, prev_layer_bvh=None,
                                  ring_offsets=None, root_exempt_weights=None,
                                  adj_row_ptr=None, adj_nbrs=None,
                                  body_clearance=0.0025, layer_clearance=0.0,
                                  max_iters=6, smooth_iters=2):
    """Run native multi-threaded C++ hair clearance solver against body & prev-layer NativeBvhs."""
    lib = _load_bvh_lib()
    if lib is None or body_bvh is None or not hasattr(lib, "angelo_def_hair_resolve_clearance"):
        return None
    if not isinstance(body_bvh, NativeBvh):
        raise TypeError(f"body_bvh must be a NativeBvh instance, got {type(body_bvh).__name__}")
    if prev_layer_bvh is not None and not isinstance(prev_layer_bvh, NativeBvh):
        raise TypeError(f"prev_layer_bvh must be a NativeBvh instance, got {type(prev_layer_bvh).__name__}")
    import contextlib
    import numpy as np
    p_raw = np.asarray(positions, dtype=np.float64)
    if p_raw.ndim != 2 or p_raw.shape[1] != 3 or not np.all(np.isfinite(p_raw)):
        raise ValueError(f"positions must be finite (N, 3), got {p_raw.shape}")
    pos = np.ascontiguousarray(p_raw, dtype=np.float32).copy()
    nv = len(pos)
    if nv == 0:
        return pos, 0
    roff = _checked_int_1d(ring_offsets, "ring_offsets", 0, nv) if ring_offsets is not None else None
    nrings = int(len(roff) - 1) if roff is not None and len(roff) >= 2 else 0
    rew = None
    if root_exempt_weights is not None:
        rew_raw = np.asarray(root_exempt_weights, dtype=np.float64)
        if rew_raw.shape != (nv,) or not np.all(np.isfinite(rew_raw)):
            raise ValueError(f"root_exempt_weights must be finite ({nv},), got {rew_raw.shape}")
        rew = np.ascontiguousarray(rew_raw, dtype=np.float32)
    arow = _checked_int_1d(adj_row_ptr, "adj_row_ptr", 0, 1 << 30) if adj_row_ptr is not None else None
    anbr = _checked_int_1d(adj_nbrs, "adj_nbrs", 0, max(0, nv - 1)) if adj_nbrs is not None else None
    if arow is not None and anbr is not None:
        if len(arow) != nv + 1 or int(arow[-1]) > len(anbr):
            raise ValueError("adj_row_ptr / adj_nbrs shape mismatch for hair clearance")
    moved = ctypes.c_int32(0)
    bvhs = [body_bvh] + ([prev_layer_bvh] if (prev_layer_bvh is not None and prev_layer_bvh is not body_bvh) else [])
    bvhs.sort(key=id)
    with contextlib.ExitStack() as stk:
        for b in bvhs:
            stk.enter_context(b._lock)
        if body_bvh._handle is None or (prev_layer_bvh is not None and prev_layer_bvh._handle is None):
            raise RuntimeError("NativeBvh handle has been closed")
        prev_h = prev_layer_bvh._handle if prev_layer_bvh is not None else ctypes.c_void_p(0)
        rc = lib.angelo_def_hair_resolve_clearance(
            body_bvh._handle, prev_h, _f32_ptr(pos), nv,
            _i32_ptr(roff) if nrings > 0 else _c_i32_p(), nrings,
            _f32_ptr(rew) if rew is not None else _c_f32_p(),
            _i32_ptr(arow) if (arow is not None and anbr is not None) else _c_i32_p(),
            _i32_ptr(anbr) if (arow is not None and anbr is not None) else _c_i32_p(),
            float(body_clearance), float(layer_clearance), int(max_iters), int(smooth_iters),
            ctypes.byref(moved),
        )
    if rc != 0:
        return None
    return pos, int(moved.value)


def _checked_int_1d(arr, name, lo, hi):
    import numpy as np
    raw = np.asarray(arr)
    if raw.ndim != 1 or not np.issubdtype(raw.dtype, np.integer) or raw.dtype == np.bool_:
        raise ValueError(f"{name} must be 1D integer array, got {raw.shape} {raw.dtype}")
    if raw.size and (int(raw.min()) < lo or int(raw.max()) > hi):
        raise ValueError(f"{name} values out of range [{lo}, {hi}]")
    return np.ascontiguousarray(raw, dtype=np.int32)


def try_create_native_bvh(verts, tris):
    """Create a ``NativeBvh`` when supported, or return ``None`` cleanly on fallback."""
    if not bvh_native_available():
        return None
    try:
        return NativeBvh(verts, tris)
    except (RuntimeError, OSError):
        return None


def bvh4_native_available():
    """Return True iff the bundled native library exports the v3.2.0 BVH4 clearance ABI."""
    lib = _load_bvh_lib()
    return lib is not None and hasattr(lib, "angelo_def_bvh4_clearance")


class NativeBvh4:
    """4-wide C++20 BVH4 for exact f64 pairwise mesh clearance, crossing, and containment."""

    def __init__(self, verts, tris):
        import numpy as np

        self._handle = None
        self._lock = threading.RLock()
        self._lib = _load_bvh_lib()
        if self._lib is None or not hasattr(self._lib, "angelo_def_bvh4_create"):
            raise RuntimeError("Native BVH4 clearance library is unavailable")
        v_raw, t_raw = np.asarray(verts, dtype=np.float64), np.asarray(tris)
        if v_raw.ndim != 2 or v_raw.shape[1] != 3 or t_raw.ndim != 2 or t_raw.shape[1] != 3:
            raise ValueError("NativeBvh4 requires (V, 3) verts and (T, 3) tris")
        if len(v_raw) == 0 or len(t_raw) == 0 or not np.all(np.isfinite(v_raw)):
            raise ValueError("NativeBvh4 requires non-empty finite vertices and triangles")
        if not np.issubdtype(t_raw.dtype, np.integer) or t_raw.dtype == np.bool_:
            raise ValueError(f"NativeBvh4 tris must have integer dtype, got {t_raw.dtype}")
        if int(t_raw.min()) < 0 or int(t_raw.max()) >= len(v_raw):
            raise ValueError("NativeBvh4 received out-of-range triangle vertex indices")
        v_arr = np.ascontiguousarray(v_raw, dtype=np.float32)
        t_arr = np.ascontiguousarray(t_raw, dtype=np.int32)
        handle = self._lib.angelo_def_bvh4_create(_f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr))
        if not handle:
            raise RuntimeError("Failed to construct NativeBvh4 handle")
        self._handle, self.num_verts, self.num_tris = handle, len(v_arr), len(t_arr)

    def close(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:
            if self._handle is not None and self._lib is not None:
                self._lib.angelo_def_bvh4_destroy(self._handle)
                self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.close()
        return False

    def __del__(self):
        self.close()

    def clearance(self, other, *, contact_mm=0.5, near_gap_mm=5.0):
        """Exact dual-tree BVH4 branch-and-bound clearance against another ``NativeBvh4``."""
        import contextlib
        if not isinstance(other, NativeBvh4):
            raise TypeError(f"NativeBvh4.clearance requires another NativeBvh4, got {type(other).__name__}")
        res = _ClearanceResultC()
        pair = [self] if other is self else sorted([self, other], key=id)
        with contextlib.ExitStack() as stk:
            for h in pair:
                stk.enter_context(h._lock)
            if self._handle is None or other._handle is None:
                raise RuntimeError("NativeBvh4 handle has been closed")
            rc = int(self._lib.angelo_def_bvh4_clearance(
                self._handle, other._handle, float(contact_mm) / 1000.0, float(near_gap_mm) / 1000.0, ctypes.byref(res),
            ))
        if rc != 0:
            raise RuntimeError("NativeBvh4 clearance failed (rc=%d)" % rc)
        contained = "A_IN_B" if res.contained == 1 else ("B_IN_A" if res.contained == 2 else None)
        min_d, surf_d, aabb_gap, pen_m = float(res.min_dist_m), float(res.surface_dist_m), float(res.aabb_gap_m), float(res.penetration_m)
        return {
            "min_distance": round(min_d, 7), "surface_distance": round(surf_d, 7),
            "_raw_min_distance": min_d, "_raw_surface_distance": surf_d,
            "aabb_gap": round(aabb_gap, 7), "penetration_m": round(pen_m, 7),
            "gap_mm": round(min_d * 1000.0, 4), "penetration_mm": round(pen_m * 1000.0, 4),
            "point_a": [round(float(res.point_a[i]), 6) for i in range(3)],
            "point_b": [round(float(res.point_b[i]), 6) for i in range(3)],
            "tri_a": int(res.tri_a), "tri_b": int(res.tri_b),
            "crossing_pairs": int(res.crossing_pairs), "contained": contained,
            "intersecting": bool(res.state == 3 or res.crossing_pairs > 0 or contained is not None),
            "touching": bool(surf_d <= 1e-6), "state": CLEARANCE_STATE_NAMES.get(int(res.state), "DISJOINT"),
            "backend": "NATIVE_CPP_BVH4",
        }


def try_create_native_bvh4(verts, tris):
    """Create a ``NativeBvh4`` when supported, or return ``None`` cleanly on fallback."""
    if not bvh4_native_available():
        return None
    try:
        return NativeBvh4(verts, tris)
    except (RuntimeError, OSError, ValueError):
        return None


def try_uv_quality_batch(verts, tris, loop_uvs):
    """Run multi-threaded C++ UV stretch/flip/zero-area + canonical hash if exported."""
    lib = _load_bvh_lib()
    if lib is None or not hasattr(lib, "angelo_def_uv_quality_batch"):
        return None
    if loop_uvs is None:
        return None
    import numpy as np

    v_arr = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
    t_arr = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
    uv_arr = np.ascontiguousarray(loop_uvs, dtype=np.float32).reshape(-1, 2)
    if len(v_arr) == 0 or len(t_arr) == 0 or len(uv_arr) != len(t_arr) * 3:
        return None
    res = _UvQualityResultC()
    rc = int(lib.angelo_def_uv_quality_batch(
        _f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr), _f32_ptr(uv_arr),
        ctypes.byref(res),
    ))
    if rc != 0:
        return None
    return {
        "p95_stretch": float(res.p95_stretch),
        "flipped_ratio": float(res.flipped_ratio),
        "zero_area_ratio": float(res.zero_area_ratio),
        "flipped_count": int(res.flipped_count),
        "zero_area_count": int(res.zero_area_count),
        "valid_tris": int(res.valid_tris),
        "canonical_hash": f"{int(res.canonical_hash):016x}",
        "backend": "NATIVE_CPP_UV_BATCH",
    }
