# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""ctypes bridge to Angelo's native Metal GPU / CUDA / Apple Accelerate / C++17 Deformable Physics engine."""

import ctypes
import os
import threading

from .deformable_native_ctypes import (  # noqa: F401
    BACKEND_CODES,
    BACKEND_NAMES,
    INIT_MODE_CODES,
    _BackendInfoC,
    _BackendInfoV2C,
    _MeshDescC,
    _ParamsC,
    _StepResultC,
    _WeightsC,
    _c_f32_p,
    _c_i32_p,
    _c_u8_p,
    find_native_library,
    library_meta,
    load_native_library as _load_library,
)


def native_backend_info():
    """Return hardware acceleration capabilities reported by the compiled native deformable engine."""
    lib = _load_library()
    lib_path, load_err = library_meta()
    if lib is None:
        return {
            "available": False, "has_metal": False, "has_cuda": False,
            "has_hip": False, "has_oneapi": False,
            "has_accelerate": False, "unified_memory": False,
            "recommended_backend": "NUMPY", "device_name": "NumPy CPU",
            "cpu_cores": os.cpu_count() or 1, "library_path": "", "load_error": load_err,
        }
    if hasattr(lib, "angelo_def_query_backend_v2"):
        lib.angelo_def_query_backend_v2.argtypes = [ctypes.POINTER(_BackendInfoV2C)]
        lib.angelo_def_query_backend_v2.restype = ctypes.c_int32
        info2 = _BackendInfoV2C()
        lib.angelo_def_query_backend_v2(ctypes.byref(info2))
        return {
            "available": True,
            "has_metal": bool(info2.has_metal), "has_cuda": bool(info2.has_cuda),
            "has_hip": bool(info2.has_hip), "has_oneapi": bool(info2.has_oneapi),
            "has_accelerate": bool(info2.has_accelerate), "unified_memory": bool(info2.unified_memory),
            "recommended_backend": BACKEND_NAMES.get(int(info2.recommended_backend), "CPU"),
            "device_name": info2.device_name.decode("utf-8", errors="replace"),
            "cpu_cores": int(info2.cpu_cores),
            "gpu_max_threads_per_group": int(info2.gpu_max_threads_per_group),
            "library_path": lib_path, "load_error": "",
        }
    info = _BackendInfoC()
    lib.angelo_def_query_backend(ctypes.byref(info))
    return {
        "available": True,
        "has_metal": bool(info.has_metal), "has_cuda": bool(info.has_cuda),
        "has_hip": False, "has_oneapi": False,
        "has_accelerate": bool(info.has_accelerate), "unified_memory": bool(info.unified_memory),
        "recommended_backend": BACKEND_NAMES.get(int(info.recommended_backend), "CPU"),
        "device_name": info.device_name.decode("utf-8", errors="replace"),
        "cpu_cores": int(info.cpu_cores),
        "gpu_max_threads_per_group": int(info.gpu_max_threads_per_group),
        "library_path": lib_path, "load_error": "",
    }


def _f32_ptr(arr):
    return _c_f32_p() if (arr is None or arr.size == 0) else arr.ctypes.data_as(_c_f32_p)


def _i32_ptr(arr):
    return _c_i32_p() if (arr is None or arr.size == 0) else arr.ctypes.data_as(_c_i32_p)


def _u8_ptr(arr):
    return _c_u8_p() if (arr is None or arr.size == 0) else arr.ctypes.data_as(_c_u8_p)


def _check_rc(rc, label):
    if rc != 0:
        raise RuntimeError(f"Native {label} failed (rc={rc})")


def _checked_arr(arr, shape, dtype, label):
    import numpy as np
    out = np.ascontiguousarray(arr, dtype=dtype)
    need = 1
    for d in shape:
        need *= int(d)
    if out.size != need:
        raise ValueError(f"{label} expected {need} element(s) for shape {shape}, got {out.size}")
    if np.issubdtype(out.dtype, np.floating) and out.size and not np.all(np.isfinite(out)):
        raise ValueError(f"{label} contains non-finite values")
    return out.reshape(shape)


_WEIGHT_FIELD_MAP = (
    ("enc0_w", "input_encoder.0.weight", (96, 9)), ("enc0_b", "input_encoder.0.bias", (96,)),
    ("enc2_w", "input_encoder.2.weight", (96, 96)), ("enc2_b", "input_encoder.2.bias", (96,)),
    ("norm1_w", "blocks.0.norm1.weight", (96,)), ("norm1_b", "blocks.0.norm1.bias", (96,)),
    ("proj_w", "blocks.0.projection.weight", (96, 96)), ("proj_b", "blocks.0.projection.bias", (96,)),
    ("norm2_w", "blocks.0.norm2.weight", (96,)), ("norm2_b", "blocks.0.norm2.bias", (96,)),
    ("mlp0_w", "blocks.0.mlp.0.weight", (384, 96)), ("mlp0_b", "blocks.0.mlp.0.bias", (384,)),
    ("mlp2_w", "blocks.0.mlp.2.weight", (96, 384)), ("mlp2_b", "blocks.0.mlp.2.bias", (96,)),
    ("out_norm_w", "output_norm.weight", (96,)), ("out_norm_b", "output_norm.bias", (96,)),
    ("dir0_w", "direction_head.0.weight", (96, 96)), ("dir0_b", "direction_head.0.bias", (96,)),
    ("dir2_w", "direction_head.2.weight", (3, 96)), ("dir2_b", "direction_head.2.bias", (3,)),
    ("scale0_w", "scale_head.0.weight", (96, 96)), ("scale0_b", "scale_head.0.bias", (96,)),
    ("scale2_w", "scale_head.2.weight", (3, 96)), ("scale2_b", "scale_head.2.bias", (3,)),
)


class NativeDeformableSession:
    """Persistent native GPU/CPU simulation handle backed by ``bf_intern_angelo_deformable``."""

    def __init__(
        self, pos, mass, pinned, pin_targets, stiff_scale, bend_scale,
        tris, tri_dm_inv, tri_area, hinges, hinge_rest, hinge_weight,
        edges, edge_rest_len, stitches, tets, tet_dm_inv, tet_vol,
        csr_row_ptr, csr_nbrs, *, weights=None, backend="AUTO",
    ):
        import numpy as np

        lib = _load_library()
        if lib is None:
            raise RuntimeError("Native deformable library not available")
        self._lib = lib
        self._handle = None
        self._lock = threading.RLock()
        self.num_verts = int(len(pos))

        p_arr = _checked_arr(pos, (self.num_verts, 3), np.float32, "pos")
        m_arr = _checked_arr(mass, (self.num_verts,), np.float32, "mass")
        pin_arr = _checked_arr(pinned, (self.num_verts,), np.uint8, "pinned")
        pt_arr = _checked_arr(pin_targets, (self.num_verts, 3), np.float32, "pin_targets")
        ss_arr = _checked_arr(stiff_scale, (self.num_verts,), np.float32, "stiff_scale")
        bs_arr = _checked_arr(bend_scale, (self.num_verts,), np.float32, "bend_scale")
        def _idx_2d(val, cols, name):
            raw = np.asarray(val)
            if raw.size == 0:
                return np.zeros((0, cols), dtype=np.int32)
            if raw.ndim != 2 or raw.shape[1] != cols or not np.issubdtype(raw.dtype, np.integer) or raw.dtype == np.bool_:
                raise ValueError(f"{name} must be integer (N, {cols}), got {raw.shape} {raw.dtype}")
            if int(raw.min()) < 0 or int(raw.max()) >= self.num_verts:
                raise ValueError(f"{name} vertex indices out of range [0, {self.num_verts})")
            return np.ascontiguousarray(raw, dtype=np.int32)

        t_arr = _idx_2d(tris, 3, "tris")
        tdm_arr = _checked_arr(tri_dm_inv, (len(t_arr), 4), np.float32, "tri_dm_inv") if len(t_arr) else np.zeros((0, 4), dtype=np.float32)
        ta_arr = _checked_arr(tri_area, (len(t_arr),), np.float32, "tri_area") if len(t_arr) else np.zeros(0, dtype=np.float32)
        h_arr = _idx_2d(hinges, 4, "hinges")
        hr_arr = _checked_arr(hinge_rest, (len(h_arr),), np.float32, "hinge_rest") if len(h_arr) else np.zeros(0, dtype=np.float32)
        hw_arr = _checked_arr(hinge_weight, (len(h_arr),), np.float32, "hinge_weight") if len(h_arr) else np.zeros(0, dtype=np.float32)
        e_arr = _idx_2d(edges, 2, "edges")
        el_arr = _checked_arr(edge_rest_len, (len(e_arr),), np.float32, "edge_rest_len") if len(e_arr) else np.zeros(0, dtype=np.float32)
        st_arr = _idx_2d(stitches, 2, "stitches")
        tet_arr = _idx_2d(tets, 4, "tets")
        tet_dm_arr = _checked_arr(tet_dm_inv, (len(tet_arr), 9), np.float32, "tet_dm_inv") if len(tet_arr) else np.zeros((0, 9), dtype=np.float32)
        tet_v_arr = _checked_arr(tet_vol, (len(tet_arr),), np.float32, "tet_vol") if len(tet_arr) else np.zeros(0, dtype=np.float32)
        row_raw = np.asarray(csr_row_ptr)
        if row_raw.shape != (self.num_verts + 1,) or not np.issubdtype(row_raw.dtype, np.integer) or row_raw.dtype == np.bool_:
            raise ValueError(f"csr_row_ptr must be integer ({self.num_verts + 1},), got {row_raw.shape}")
        if int(row_raw[0]) != 0 or int(row_raw[-1]) > 0x7FFFFFFF or bool(np.any(row_raw[1:] < row_raw[:-1])):
            raise ValueError("csr_row_ptr must start at 0, be non-decreasing, and fit int32")
        nnz = int(row_raw[-1])
        row_arr = np.ascontiguousarray(row_raw, dtype=np.int32)
        nbr_raw = np.asarray(csr_nbrs)
        if nbr_raw.shape != (nnz,) or (nnz > 0 and (not np.issubdtype(nbr_raw.dtype, np.integer) or nbr_raw.dtype == np.bool_)):
            raise ValueError(f"csr_nbrs must be integer ({nnz},), got {nbr_raw.shape}")
        if nnz > 0 and (int(nbr_raw.min()) < 0 or int(nbr_raw.max()) >= self.num_verts):
            raise ValueError(f"csr_nbrs out of range [0, {self.num_verts})")
        nbr_arr = np.ascontiguousarray(nbr_raw, dtype=np.int32)
        self.num_tris, self.num_hinges, self.num_edges, self.num_stitches = len(t_arr), len(h_arr), len(e_arr), len(st_arr)

        desc = _MeshDescC(
            num_verts=self.num_verts, pos=_f32_ptr(p_arr), mass=_f32_ptr(m_arr),
            pinned=_u8_ptr(pin_arr), pin_targets=_f32_ptr(pt_arr),
            stiff_scale=_f32_ptr(ss_arr), bend_scale=_f32_ptr(bs_arr),
            num_tris=len(t_arr), tris=_i32_ptr(t_arr), tri_dm_inv=_f32_ptr(tdm_arr), tri_area=_f32_ptr(ta_arr),
            num_hinges=len(h_arr), hinges=_i32_ptr(h_arr), hinge_rest=_f32_ptr(hr_arr), hinge_weight=_f32_ptr(hw_arr),
            num_edges=len(e_arr), edges=_i32_ptr(e_arr), edge_rest_len=_f32_ptr(el_arr),
            num_stitches=len(st_arr), stitches=_i32_ptr(st_arr),
            num_tets=len(tet_arr), tets=_i32_ptr(tet_arr), tet_dm_inv=_f32_ptr(tet_dm_arr), tet_vol=_f32_ptr(tet_v_arr),
            csr_row_ptr=_i32_ptr(row_arr), csr_nbrs=_i32_ptr(nbr_arr),
        )

        w_ptr = None
        w_keep = []
        if weights is not None:
            if not isinstance(weights, dict) or weights.get("_schema") != "full_24" or int(weights.get("_width", 0)) != 96:
                raise ValueError("weights must be a full_24 width=96 dict")
            wc = _WeightsC(width=96)
            for field, key, exp_shape in _WEIGHT_FIELD_MAP:
                if key not in weights:
                    raise ValueError(f"Missing neural weight tensor {key!r}")
                raw = np.asarray(weights[key])
                if raw.shape != exp_shape:
                    raise ValueError(f"Weight {key!r} must have shape {exp_shape}, got {raw.shape}")
                arr = np.ascontiguousarray(raw, dtype=np.float32)
                if not np.all(np.isfinite(arr)):
                    raise ValueError(f"Weight {key!r} contains non-finite values")
                w_keep.append(arr)
                setattr(wc, field, _f32_ptr(arr))
            w_ptr = ctypes.byref(wc)

        pref = BACKEND_CODES.get(str(backend or "AUTO").upper(), 0)
        handle = lib.angelo_def_create(ctypes.byref(desc), w_ptr, pref)
        if not handle:
            raise RuntimeError("Failed to create native deformable physics session")
        self._handle = handle
        self._out_buf = np.empty((self.num_verts, 3), dtype=np.float32)
        self._fallback_reason = ""

    def _require_handle(self):
        if self._handle is None:
            raise RuntimeError("NativeDeformableSession handle has been closed")
        return self._handle

    def close(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:
            h, self._handle = self._handle, None
            lib = getattr(self, "_lib", None)
            if h is not None and lib is not None:
                lib.angelo_def_destroy(h)

    def __del__(self):
        self.close()

    def set_colliders(self, verts, tris):
        import numpy as np
        if verts is None or tris is None or len(verts) == 0 or len(tris) == 0:
            with self._lock:
                _check_rc(self._lib.angelo_def_set_colliders(self._require_handle(), _c_f32_p(), 0, _c_i32_p(), 0), "set_colliders")
            return
        v_raw = np.asarray(verts, dtype=np.float64)
        if v_raw.ndim != 2 or v_raw.shape[1] != 3 or not np.all(np.isfinite(v_raw)):
            raise ValueError(f"collider verts must be finite (N, 3), got {v_raw.shape}")
        t_raw = np.asarray(tris)
        if t_raw.ndim != 2 or t_raw.shape[1] != 3 or not np.issubdtype(t_raw.dtype, np.integer) or t_raw.dtype == np.bool_:
            raise ValueError(f"collider tris must be integer (M, 3), got {t_raw.shape} {t_raw.dtype}")
        if int(t_raw.min()) < 0 or int(t_raw.max()) >= len(v_raw):
            raise ValueError(f"collider tris out of range [0, {len(v_raw)})")
        v_arr = np.ascontiguousarray(v_raw, dtype=np.float32)
        t_arr = np.ascontiguousarray(t_raw, dtype=np.int32)
        with self._lock:
            _check_rc(self._lib.angelo_def_set_colliders(self._require_handle(), _f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr)), "set_colliders")

    def set_pins(self, pinned, pin_targets):
        import numpy as np
        pin_arr = _checked_arr(pinned, (self.num_verts,), np.uint8, "pinned")
        pt_arr = _checked_arr(pin_targets, (self.num_verts, 3), np.float32, "pin_targets")
        with self._lock:
            _check_rc(self._lib.angelo_def_set_pins(self._require_handle(), _u8_ptr(pin_arr), _f32_ptr(pt_arr)), "set_pins")

    def set_anchor_weights(self, anchor_weights=None, anchor_targets=None):
        fn = getattr(self._lib, "angelo_def_set_anchor_weights", None)
        if fn is None:
            self._fallback_reason = "missing_symbol:angelo_def_set_anchor_weights"
            return False
        import numpy as np
        if anchor_weights is None:
            with self._lock:
                _check_rc(fn(self._require_handle(), _c_f32_p(), _c_f32_p()), "set_anchor_weights")
            return True
        aw_arr = _checked_arr(anchor_weights, (self.num_verts,), np.float32, "anchor_weights")
        if bool(np.any(aw_arr < 0.0)):
            raise ValueError("anchor_weights must be non-negative")
        at_arr = _checked_arr(anchor_targets, (self.num_verts, 3), np.float32, "anchor_targets") if anchor_targets is not None else None
        with self._lock:
            _check_rc(fn(self._require_handle(), _f32_ptr(aw_arr), _f32_ptr(at_arr)), "set_anchor_weights")
        return True

    def set_positions(self, pos, vel=None):
        import numpy as np
        p_arr = _checked_arr(pos, (self.num_verts, 3), np.float32, "pos")
        v_arr = _checked_arr(vel, (self.num_verts, 3), np.float32, "vel") if vel is not None else None
        with self._lock:
            _check_rc(self._lib.angelo_def_set_positions(self._require_handle(), _f32_ptr(p_arr), _f32_ptr(v_arr)), "set_positions")

    def get_velocities(self):
        import numpy as np
        v_buf = np.empty((self.num_verts, 3), dtype=np.float32)
        with self._lock:
            _check_rc(self._lib.angelo_def_get_velocities(self._require_handle(), _f32_ptr(v_buf)), "get_velocities")
        return v_buf.astype(np.float64, copy=True)

    def update_rest_state(self, *, tri_dm_inv=None, tri_area=None, hinge_rest=None, hinge_weight=None, edge_rest_len=None, torn_faces=None):
        import numpy as np
        dm_a = _checked_arr(tri_dm_inv, (self.num_tris, 4), np.float32, "tri_dm_inv") if tri_dm_inv is not None else None
        ta_a = _checked_arr(tri_area, (self.num_tris,), np.float32, "tri_area") if tri_area is not None else None
        hr_a = _checked_arr(hinge_rest, (self.num_hinges,), np.float32, "hinge_rest") if hinge_rest is not None else None
        hw_a = _checked_arr(hinge_weight, (self.num_hinges,), np.float32, "hinge_weight") if hinge_weight is not None else None
        el_a = _checked_arr(edge_rest_len, (self.num_edges,), np.float32, "edge_rest_len") if edge_rest_len is not None else None
        tf_a = _checked_arr(torn_faces, (self.num_tris,), np.uint8, "torn_faces") if torn_faces is not None else None
        with self._lock:
            _check_rc(self._lib.angelo_def_update_rest_state(
                self._require_handle(), _f32_ptr(dm_a), _f32_ptr(ta_a), _f32_ptr(hr_a), _f32_ptr(hw_a), _f32_ptr(el_a), _u8_ptr(tf_a),
            ), "update_rest_state")

    def set_cloth_aniso(self, *, tri_ortho=None, stitch_rest=None, stitch_scale=None, bend_nonlinear=0.0):
        fn = getattr(self._lib, "angelo_def_set_cloth_aniso", None)
        if fn is None:
            self._fallback_reason = "missing_symbol:angelo_def_set_cloth_aniso"
            return False
        import numpy as np
        to_a = _checked_arr(tri_ortho, (self.num_tris, 4), np.float32, "tri_ortho") if tri_ortho is not None else None
        sr_a = _checked_arr(stitch_rest, (self.num_stitches,), np.float32, "stitch_rest") if stitch_rest is not None else None
        ss_a = _checked_arr(stitch_scale, (self.num_stitches,), np.float32, "stitch_scale") if stitch_scale is not None else None
        with self._lock:
            _check_rc(fn(self._require_handle(), _f32_ptr(to_a), _f32_ptr(sr_a), _f32_ptr(ss_a), float(bend_nonlinear)), "set_cloth_aniso")
        return True

    def set_vertex_mass(self, mass):
        fn = getattr(self._lib, "angelo_def_set_vertex_mass", None)
        if fn is None:
            return False
        import numpy as np
        m_a = _checked_arr(mass, (self.num_verts,), np.float32, "mass")
        with self._lock:
            _check_rc(fn(self._require_handle(), _f32_ptr(m_a)), "set_vertex_mass")
        return True

    def set_grab(self, vert_ids=None, target=None, *, weights=None, offsets=None, stiffness=1200.0, max_force=2.0):
        fn = getattr(self._lib, "angelo_def_set_grab", None)
        if fn is None:
            return
        import numpy as np
        if vert_ids is None or target is None or len(vert_ids) == 0:
            with self._lock:
                _check_rc(fn(self._require_handle(), 0, _c_i32_p(), _c_f32_p(), _c_f32_p(), _c_f32_p(), float(stiffness), float(max_force)), "set_grab")
            return
        v_arr = np.ascontiguousarray(vert_ids, dtype=np.int32).reshape(-1)
        count = min(int(len(v_arr)), 256)
        v_arr = np.ascontiguousarray(v_arr[:count], dtype=np.int32)
        w_arr = np.ascontiguousarray(weights[:count], dtype=np.float32).reshape(count) if weights is not None else None
        o_arr = np.ascontiguousarray(offsets[:count], dtype=np.float32).reshape(count, 3) if offsets is not None else None
        t_arr = np.ascontiguousarray(target, dtype=np.float32).reshape(3)
        with self._lock:
            _check_rc(fn(self._require_handle(), count, _i32_ptr(v_arr), _f32_ptr(w_arr), _f32_ptr(o_arr), _f32_ptr(t_arr), float(stiffness), float(max_force)), "set_grab")

    def count_crossings(self, *, max_pairs=0):
        fn = getattr(self._lib, "angelo_def_count_crossings", None)
        import numpy as np
        if fn is None:
            return (-1, np.zeros((0, 2), dtype=np.int32)) if max_pairs > 0 else -1
        cnt = ctypes.c_int32(0)
        pairs = np.empty((max_pairs, 2), dtype=np.int32) if max_pairs > 0 else None
        with self._lock:
            _check_rc(fn(self._require_handle(), ctypes.byref(cnt), _i32_ptr(pairs), int(max_pairs)), "count_crossings")
        n = int(cnt.value)
        return (n, pairs[:min(n, max_pairs)].copy()) if pairs is not None else n

    def repair_crossings(self, *, max_passes=4, body_thickness=0.003):
        fn = getattr(self._lib, "angelo_def_repair_crossings", None)
        if fn is None:
            with self._lock:
                return self._out_buf.astype("float64", copy=True), -1
        rem = ctypes.c_int32(0)
        with self._lock:
            _check_rc(fn(self._require_handle(), int(max_passes), float(body_thickness), _f32_ptr(self._out_buf), ctypes.byref(rem)), "repair_crossings")
            return self._out_buf.astype("float64", copy=True), int(rem.value)

    def set_local_sleep(self, quiet_steps):
        if isinstance(quiet_steps, bool) or not isinstance(quiet_steps, int):
            raise ValueError(f"quiet_steps must be an integer (0 or 2..36000), got {quiet_steps!r}")
        if quiet_steps < 0 or quiet_steps == 1 or quiet_steps > 36000:
            raise ValueError(f"quiet_steps ({quiet_steps}) must be 0 (disable) or in [2, 36000]")
        fn = getattr(self._lib, "angelo_def_set_local_sleep", None)
        if fn is None:
            return False
        with self._lock:
            _check_rc(fn(self._require_handle(), quiet_steps), "set_local_sleep")
        return True

    @property
    def is_sleeping(self):
        fn = getattr(self._lib, "angelo_def_is_sleeping", None)
        if fn is None:
            return False
        with self._lock:
            return bool(self._handle is not None and fn(self._handle) == 1)

    def last_fallback_reason(self):
        fn = getattr(self._lib, "angelo_def_last_fallback_reason", None)
        if fn is None:
            return getattr(self, "_fallback_reason", "")
        buf = ctypes.create_string_buffer(256)
        with self._lock:
            if self._handle is None:
                return getattr(self, "_fallback_reason", "")
            n = int(fn(self._handle, buf, 256))
        native_r = buf.value.decode("utf-8", errors="replace") if n > 0 else ""
        return native_r or getattr(self, "_fallback_reason", "")

    def step_frame(
        self, *, dt=1.0 / 24.0, substeps=4, iterations=5, init_mode="ADAPTIVE",
        use_neural=True, soft_attach=False, self_collision=True, enable_dat=True, has_floor=True,
        joint_body_dat=True, tri_ke=200.0, tri_ka=200.0, bend_k=1e-3, tet_mu=1.5e4, tet_lam=1.0e5,
        stitch_k=400.0, attach_k=800.0, gravity=(0.0, 0.0, -9.81), wind=(0.0, 0.0, 0.0),
        air_damping=0.12, body_thickness=0.003, body_stiffness=1.0e4, body_friction=0.3,
        self_thickness=0.0025, self_stiffness=1.0e4, dat_gamma=0.85, floor_z=0.0, max_log_scale=-5.5,
        self_friction=0.0, attach_max_force=0.0, chebyshev_rho=0.0, strain_limit=0.0,
        enable_crossing_repair=False, report_crossings=False,
        settle_damping=0.0, vel_sleep_eps=0.0,
    ):
        import numpy as np
        pc = _ParamsC(
            dt=float(dt), substeps=int(substeps), iterations=int(iterations),
            init_mode=INIT_MODE_CODES.get(str(init_mode or "ADAPTIVE").upper(), 1),
            use_neural=int(bool(use_neural)), soft_attach=int(bool(soft_attach)),
            self_collision=int(bool(self_collision)), enable_dat=int(bool(enable_dat)),
            has_floor=int(bool(has_floor)), joint_body_dat=int(bool(joint_body_dat)),
            tri_ke=float(tri_ke), tri_ka=float(tri_ka), bend_k=float(bend_k),
            tet_mu=float(tet_mu), tet_lam=float(tet_lam), stitch_k=float(stitch_k), attach_k=float(attach_k),
            gravity=(ctypes.c_float * 3)(*(float(g) for g in gravity)),
            wind=(ctypes.c_float * 3)(*(float(w) for w in wind)),
            air_damping=float(air_damping), body_thickness=float(body_thickness),
            body_stiffness=float(body_stiffness), body_friction=float(body_friction),
            self_thickness=float(self_thickness), self_stiffness=float(self_stiffness),
            dat_gamma=float(dat_gamma), floor_z=float(floor_z), max_log_scale=float(max_log_scale),
            self_friction=float(self_friction), attach_max_force=float(attach_max_force),
            chebyshev_rho=float(chebyshev_rho), strain_limit=float(strain_limit),
            enable_crossing_repair=int(bool(enable_crossing_repair)), report_crossings=int(bool(report_crossings)),
            settle_damping=float(settle_damping), vel_sleep_eps=float(vel_sleep_eps),
        )
        res = _StepResultC()
        with self._lock:
            _check_rc(self._lib.angelo_def_step_frame(self._require_handle(), ctypes.byref(pc), _f32_ptr(self._out_buf), ctypes.byref(res)), "step_frame")
            if not np.all(np.isfinite(self._out_buf)):
                raise ValueError("Native deformable step produced non-finite coordinates")
            out_pos = self._out_buf.astype(np.float64, copy=True)
            sleeping = self.is_sleeping
        return out_pos, {
            "backend": BACKEND_NAMES.get(int(res.backend_used), "CPU"),
            "step_ms": round(float(res.step_ms), 3), "physics_ms": round(float(res.physics_ms), 3),
            "nn_ms": round(float(res.nn_ms), 3), "dat_truncations": int(res.dat_truncations),
            "active_vt_pairs": int(res.active_vt_pairs), "active_ee_pairs": int(res.active_ee_pairs),
            "max_stretch_ratio": round(float(res.max_stretch), 4),
            "p95_stretch_ratio": round(float(res.p95_stretch), 4),
            "grab_force_n": round(float(res.grab_force_n), 4),
            "grab_point": [float(res.grab_point[0]), float(res.grab_point[1]), float(res.grab_point[2])],
            "grab_saturated": bool(res.grab_saturated), "crossing_edges": int(res.crossing_edges),
            "log_scale": [float(res.log_scale[0]), float(res.log_scale[1]), float(res.log_scale[2])],
            "is_sleeping": sleeping,
        }

    def neural_forward_eval(self, grad_cur, grad_prev, prev_dx, log_scale, max_log_scale=-5.5, backend="METAL"):
        import numpy as np
        gc = _checked_arr(grad_cur, (self.num_verts, 3), np.float32, "grad_cur")
        gp = _checked_arr(grad_prev, (self.num_verts, 3), np.float32, "grad_prev")
        pd = _checked_arr(prev_dx, (self.num_verts, 3), np.float32, "prev_dx")
        ls = _checked_arr(log_scale, (3,), np.float32, "log_scale")
        out_dx, out_ls = np.empty((self.num_verts, 3), dtype=np.float32), np.empty(3, dtype=np.float32)
        code = BACKEND_CODES.get(str(backend).upper(), 1)
        with self._lock:
            _check_rc(self._lib.angelo_def_neural_forward_eval(
                self._require_handle(), _f32_ptr(gc), _f32_ptr(gp), _f32_ptr(pd), _f32_ptr(ls),
                float(max_log_scale), code, _f32_ptr(out_dx), _f32_ptr(out_ls),
            ), "neural_forward_eval")
        return out_dx.astype(np.float64), out_ls.astype(np.float64)

    def detect_pairs_debug(self, query_radius=0.015, backend="METAL", max_pairs=65536):
        import numpy as np
        vt_buf = np.empty((max_pairs, 2), dtype=np.int32)
        ee_buf = np.empty((max_pairs, 2), dtype=np.int32)
        counts = np.zeros(2, dtype=np.int32)
        code = BACKEND_CODES.get(str(backend).upper(), 1)
        with self._lock:
            _check_rc(self._lib.angelo_def_detect_pairs_debug(
                self._require_handle(), float(query_radius), code, _i32_ptr(vt_buf), max_pairs, _i32_ptr(ee_buf), max_pairs, _i32_ptr(counts),
            ), "detect_pairs_debug")
        return vt_buf[:min(int(counts[0]), max_pairs)].copy(), ee_buf[:min(int(counts[1]), max_pairs)].copy()
