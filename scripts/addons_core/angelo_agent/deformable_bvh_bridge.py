# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone ctypes bridge to ``bf_intern_angelo_deformable`` batched BVH + pseudo-normal queries.

Lazy-imports ``numpy`` so pure-Python callers and bare-Python governance gates remain dependency-free.
Falls back cleanly to ``None`` when the native library or BVH query symbols are unavailable.
"""

import ctypes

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
    if hasattr(lib, "angelo_def_bvh_raycast_batch"):
        lib.angelo_def_bvh_raycast_batch.argtypes = [
            ctypes.c_void_p, _c_f32_p, _c_f32_p, ctypes.c_int32, ctypes.c_float,
            _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p,
        ]
        lib.angelo_def_bvh_raycast_batch.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_hair_resolve_clearance"):
        lib.angelo_def_hair_resolve_clearance.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, _c_f32_p, ctypes.c_int32,
            _c_i32_p, ctypes.c_int32, _c_f32_p, _c_i32_p, _c_i32_p,
            ctypes.c_float, ctypes.c_float, ctypes.c_int32, ctypes.c_int32, _c_i32_p,
        ]
        lib.angelo_def_hair_resolve_clearance.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_bvh4_create"):
        lib.angelo_def_bvh4_create.argtypes = [_c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32]
        lib.angelo_def_bvh4_create.restype = ctypes.c_void_p
        lib.angelo_def_bvh4_destroy.argtypes = [ctypes.c_void_p]
        lib.angelo_def_bvh4_destroy.restype = None
        lib.angelo_def_bvh4_clearance.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double, ctypes.c_double,
            ctypes.POINTER(_ClearanceResultC),
        ]
        lib.angelo_def_bvh4_clearance.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_uv_quality_batch"):
        lib.angelo_def_uv_quality_batch.argtypes = [
            _c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32, _c_f32_p,
            ctypes.POINTER(_UvQualityResultC),
        ]
        lib.angelo_def_uv_quality_batch.restype = ctypes.c_int32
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

    def raycast_batch(self, origins, dirs, *, max_dist=1e6):
        """Multi-threaded C++ Moller-Trumbore BVH raycast batch."""
        import numpy as np
        if self._handle is None or not hasattr(self._lib, "angelo_def_bvh_raycast_batch"):
            return None
        o_arr = np.ascontiguousarray(origins, dtype=np.float32).reshape(-1, 3)
        d_arr = np.ascontiguousarray(dirs, dtype=np.float32).reshape(-1, 3)
        if len(o_arr) != len(d_arr):
            raise ValueError(f"raycast_batch origins ({len(o_arr)}) and dirs ({len(d_arr)}) length mismatch")
        n = len(o_arr)
        if n == 0:
            return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.float32), np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.int32)
        hpos = np.empty((n, 3), dtype=np.float32)
        hnrm = np.empty((n, 3), dtype=np.float32)
        hdist = np.empty(n, dtype=np.float32)
        htri = np.empty(n, dtype=np.int32)
        rc = self._lib.angelo_def_bvh_raycast_batch(
            self._handle, _f32_ptr(o_arr), _f32_ptr(d_arr), n, float(max_dist),
            _f32_ptr(hpos), _f32_ptr(hnrm), _f32_ptr(hdist), _i32_ptr(htri),
        )
        if rc != 0:
            return None
        return hpos, hnrm, hdist, htri


def resolve_hair_clearance_native(body_bvh, positions, *, prev_layer_bvh=None,
                                  ring_offsets=None, root_exempt_weights=None,
                                  adj_row_ptr=None, adj_nbrs=None,
                                  body_clearance=0.0025, layer_clearance=0.0,
                                  max_iters=6, smooth_iters=2):
    """Run native multi-threaded C++ hair clearance solver against body & prev-layer NativeBvhs."""
    lib = _load_bvh_lib()
    if (lib is None or body_bvh is None or getattr(body_bvh, "_handle", None) is None or
            not hasattr(lib, "angelo_def_hair_resolve_clearance")):
        return None
    import numpy as np
    pos = np.ascontiguousarray(positions, dtype=np.float32).reshape(-1, 3).copy()
    nv = len(pos)
    if nv == 0:
        return pos, 0
    roff = np.ascontiguousarray(ring_offsets, dtype=np.int32).ravel() if ring_offsets is not None else None
    nrings = int(len(roff) - 1) if roff is not None and len(roff) >= 2 else 0
    rew = np.ascontiguousarray(root_exempt_weights, dtype=np.float32).ravel() if root_exempt_weights is not None else None
    arow = np.ascontiguousarray(adj_row_ptr, dtype=np.int32).ravel() if adj_row_ptr is not None else None
    anbr = np.ascontiguousarray(adj_nbrs, dtype=np.int32).ravel() if adj_nbrs is not None else None
    moved = ctypes.c_int32(0)
    prev_h = getattr(prev_layer_bvh, "_handle", None) if prev_layer_bvh is not None else None
    rc = lib.angelo_def_hair_resolve_clearance(
        body_bvh._handle, prev_h or ctypes.c_void_p(0), _f32_ptr(pos), nv,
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
        self._lib = _load_bvh_lib()
        if self._lib is None or not hasattr(self._lib, "angelo_def_bvh4_create"):
            raise RuntimeError("Native BVH4 clearance library is unavailable")
        v_arr = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
        t_arr = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
        if len(v_arr) == 0 or len(t_arr) == 0:
            raise ValueError("NativeBvh4 requires non-empty vertices and triangles")
        if not np.all(np.isfinite(v_arr)):
            raise ValueError("NativeBvh4 received non-finite vertices")
        if int(t_arr.min()) < 0 or int(t_arr.max()) >= len(v_arr):
            raise ValueError("NativeBvh4 received out-of-range triangle vertex indices")
        handle = self._lib.angelo_def_bvh4_create(
            _f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr),
        )
        if not handle:
            raise RuntimeError("Failed to construct NativeBvh4 handle")
        self._handle = handle
        self.num_verts = len(v_arr)
        self.num_tris = len(t_arr)

    def close(self):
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
        if self._handle is None or other is None or getattr(other, "_handle", None) is None:
            raise RuntimeError("NativeBvh4 handle has been closed")
        res = _ClearanceResultC()
        rc = int(self._lib.angelo_def_bvh4_clearance(
            self._handle,
            other._handle,
            float(contact_mm) / 1000.0,
            float(near_gap_mm) / 1000.0,
            ctypes.byref(res),
        ))
        if rc != 0:
            raise RuntimeError("NativeBvh4 clearance failed (rc=%d)" % rc)
        contained = None
        if res.contained == 1:
            contained = "A_IN_B"
        elif res.contained == 2:
            contained = "B_IN_A"
        intersecting = bool(res.state == 3 or res.crossing_pairs > 0 or contained is not None)
        state = CLEARANCE_STATE_NAMES.get(int(res.state), "DISJOINT")
        min_d = float(res.min_dist_m)
        surf_d = float(res.surface_dist_m)
        aabb_gap = float(res.aabb_gap_m)
        pen_m = float(res.penetration_m)
        return {
            "min_distance": round(min_d, 7),
            "surface_distance": round(surf_d, 7),
            "_raw_min_distance": min_d,
            "_raw_surface_distance": surf_d,
            "aabb_gap": round(aabb_gap, 7),
            "penetration_m": round(pen_m, 7),
            "gap_mm": round(min_d * 1000.0, 4),
            "penetration_mm": round(pen_m * 1000.0, 4),
            "point_a": [round(float(res.point_a[i]), 6) for i in range(3)],
            "point_b": [round(float(res.point_b[i]), 6) for i in range(3)],
            "tri_a": int(res.tri_a),
            "tri_b": int(res.tri_b),
            "crossing_pairs": int(res.crossing_pairs),
            "contained": contained,
            "intersecting": intersecting,
            "touching": bool(surf_d <= 1e-6),
            "state": state,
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
