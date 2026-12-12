# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""ctypes bridge to Angelo's native Metal GPU / Apple Accelerate AMX / C++17 Deformable Physics engine.

Loads ``bf_intern_angelo_deformable`` (``.dylib`` / ``.so`` / ``.dll``) from Blender's bundled
library directory and falls back gracefully to pure NumPy if unavailable.
"""

import ctypes
import os
import sys
from pathlib import Path

BACKEND_CODES = {"AUTO": 0, "METAL": 1, "ACCELERATE": 2, "CPU": 3}
BACKEND_NAMES = {0: "AUTO", 1: "METAL", 2: "ACCELERATE", 3: "CPU"}
INIT_MODE_CODES = {"INERTIAL": 0, "ADAPTIVE": 1, "GRAVITY": 2}

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)


class _BackendInfoC(ctypes.Structure):
    _fields_ = [
        ("has_metal", ctypes.c_int32), ("has_accelerate", ctypes.c_int32),
        ("unified_memory", ctypes.c_int32), ("recommended_backend", ctypes.c_int32),
        ("cpu_cores", ctypes.c_int32), ("gpu_max_threads_per_group", ctypes.c_int32),
        ("device_name", ctypes.c_char * 128),
    ]


class _MeshDescC(ctypes.Structure):
    _fields_ = [
        ("num_verts", ctypes.c_int32), ("pos", _c_f32_p), ("mass", _c_f32_p),
        ("pinned", _c_u8_p), ("pin_targets", _c_f32_p), ("stiff_scale", _c_f32_p), ("bend_scale", _c_f32_p),
        ("num_tris", ctypes.c_int32), ("tris", _c_i32_p), ("tri_dm_inv", _c_f32_p), ("tri_area", _c_f32_p),
        ("num_hinges", ctypes.c_int32), ("hinges", _c_i32_p), ("hinge_rest", _c_f32_p), ("hinge_weight", _c_f32_p),
        ("num_edges", ctypes.c_int32), ("edges", _c_i32_p), ("edge_rest_len", _c_f32_p),
        ("num_stitches", ctypes.c_int32), ("stitches", _c_i32_p),
        ("num_tets", ctypes.c_int32), ("tets", _c_i32_p), ("tet_dm_inv", _c_f32_p), ("tet_vol", _c_f32_p),
        ("csr_row_ptr", _c_i32_p), ("csr_nbrs", _c_i32_p),
    ]


class _WeightsC(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int32),
        ("enc0_w", _c_f32_p), ("enc0_b", _c_f32_p), ("enc2_w", _c_f32_p), ("enc2_b", _c_f32_p),
        ("norm1_w", _c_f32_p), ("norm1_b", _c_f32_p), ("proj_w", _c_f32_p), ("proj_b", _c_f32_p),
        ("norm2_w", _c_f32_p), ("norm2_b", _c_f32_p), ("mlp0_w", _c_f32_p), ("mlp0_b", _c_f32_p),
        ("mlp2_w", _c_f32_p), ("mlp2_b", _c_f32_p), ("out_norm_w", _c_f32_p), ("out_norm_b", _c_f32_p),
        ("dir0_w", _c_f32_p), ("dir0_b", _c_f32_p), ("dir2_w", _c_f32_p), ("dir2_b", _c_f32_p),
        ("scale0_w", _c_f32_p), ("scale0_b", _c_f32_p), ("scale2_w", _c_f32_p), ("scale2_b", _c_f32_p),
    ]


class _ParamsC(ctypes.Structure):
    _fields_ = [
        ("dt", ctypes.c_float), ("substeps", ctypes.c_int32), ("iterations", ctypes.c_int32),
        ("init_mode", ctypes.c_int32), ("use_neural", ctypes.c_int32), ("soft_attach", ctypes.c_int32),
        ("self_collision", ctypes.c_int32), ("enable_dat", ctypes.c_int32), ("has_floor", ctypes.c_int32),
        ("joint_body_dat", ctypes.c_int32), ("tri_ke", ctypes.c_float), ("tri_ka", ctypes.c_float),
        ("bend_k", ctypes.c_float), ("tet_mu", ctypes.c_float), ("tet_lam", ctypes.c_float),
        ("stitch_k", ctypes.c_float), ("attach_k", ctypes.c_float), ("gravity", ctypes.c_float * 3),
        ("wind", ctypes.c_float * 3), ("air_damping", ctypes.c_float), ("body_thickness", ctypes.c_float),
        ("body_stiffness", ctypes.c_float), ("body_friction", ctypes.c_float), ("self_thickness", ctypes.c_float),
        ("self_stiffness", ctypes.c_float), ("dat_gamma", ctypes.c_float), ("floor_z", ctypes.c_float),
        ("max_log_scale", ctypes.c_float),
    ]


class _StepResultC(ctypes.Structure):
    _fields_ = [
        ("backend_used", ctypes.c_int32), ("step_ms", ctypes.c_float), ("physics_ms", ctypes.c_float),
        ("nn_ms", ctypes.c_float), ("dat_truncations", ctypes.c_int32), ("active_vt_pairs", ctypes.c_int32),
        ("active_ee_pairs", ctypes.c_int32), ("max_stretch", ctypes.c_float), ("log_scale", ctypes.c_float * 3),
    ]


_LIB_CACHE = None
_LIB_TRIED = False
_LIB_PATH = ""


def _library_filename():
    if sys.platform == "darwin":
        return "libbf_intern_angelo_deformable.dylib"
    if sys.platform == "win32":
        return "bf_intern_angelo_deformable.dll"
    return "libbf_intern_angelo_deformable.so"


def _is_script_confined(err):
    try:
        from . import script_confinement
        return isinstance(err, script_confinement.ScriptConfined)
    except Exception:
        return type(err).__name__ == "ScriptConfined"


def _is_release_install():
    """Return True when running inside a packaged release bundle (has agent-runtime-release.json)."""
    exe_dir = Path(sys.executable).resolve().parent
    markers = [
        exe_dir / "agent-runtime-release.json",
        exe_dir.parent / "Resources" / "agent-runtime-release.json",
        exe_dir.parent / "agent-runtime-release.json",
    ]
    try:
        import bpy
        for scope in ("SYSTEM", "LOCAL"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                markers.extend([
                    p / "agent-runtime-release.json",
                    p.parent / "agent-runtime-release.json",
                ])
    except ImportError:
        pass
    return any(m.is_file() for m in markers)


def find_native_library():
    """Locate ``bf_intern_angelo_deformable`` strictly inside install/bundle layouts (no parent-dir walk)."""
    fname = _library_filename()
    here = Path(__file__).resolve().parent
    candidates = [here / fname, here / "native" / fname]

    try:
        import bpy
        for scope in ("SYSTEM_LIBS", "LOCAL", "SYSTEM"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                candidates.extend([
                    p / fname,
                    p / "lib" / fname,
                    p / "blender.shared" / fname,
                    p / "scripts" / "addons_core" / "angelo_agent" / fname,
                    p.parent / "lib" / fname,
                    p.parent / "blender.shared" / fname,
                    p.parent / "Resources" / "lib" / fname,
                ])
        binary_path = getattr(bpy.app, "binary_path", "")
        if binary_path:
            bin_dir = Path(binary_path).resolve().parent
            candidates.extend([
                bin_dir / fname,
                bin_dir / "lib" / fname,
                bin_dir / "blender.shared" / fname,
                bin_dir.parent / "Resources" / "lib" / fname,
            ])
    except ImportError:
        pass

    # Exact executable-relative bundle locations (macOS .app/Contents/{MacOS,Resources/lib}, Windows/Linux bin/lib).
    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / fname,
        exe_dir / "lib" / fname,
        exe_dir / "blender.shared" / fname,
        exe_dir.parent / "Resources" / "lib" / fname,
        exe_dir.parent / "lib" / fname,
        exe_dir.parent / "blender.shared" / fname,
    ])

    # Allow ANGELO_DEFORMABLE_LIB override ONLY in non-release dev/test builds.
    if not _is_release_install():
        env_p = os.environ.get("ANGELO_DEFORMABLE_LIB", "").strip()
        if env_p:
            p = Path(env_p)
            if p.is_file():
                return p

    seen = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        if cand.is_file():
            return cand
    return None


def _load_library():
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH
    if _LIB_TRIED:
        return _LIB_CACHE
    try:
        path = find_native_library()
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED = True
        return None
    if path is None:
        _LIB_TRIED = True
        return None
    try:
        lib = ctypes.CDLL(str(path))
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED = True
        return None
    _LIB_TRIED = True

    _sigs = (
        ("angelo_def_query_backend", [ctypes.POINTER(_BackendInfoC)], ctypes.c_int32),
        ("angelo_def_create", [ctypes.POINTER(_MeshDescC), ctypes.POINTER(_WeightsC), ctypes.c_int32], ctypes.c_void_p),
        ("angelo_def_destroy", [ctypes.c_void_p], None),
        ("angelo_def_set_colliders", [ctypes.c_void_p, _c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32], ctypes.c_int32),
        ("angelo_def_set_pins", [ctypes.c_void_p, _c_u8_p, _c_f32_p], ctypes.c_int32),
        ("angelo_def_set_positions", [ctypes.c_void_p, _c_f32_p, _c_f32_p], ctypes.c_int32),
        ("angelo_def_get_velocities", [ctypes.c_void_p, _c_f32_p], ctypes.c_int32),
        ("angelo_def_update_rest_state", [ctypes.c_void_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_u8_p], ctypes.c_int32),
        ("angelo_def_step_frame", [ctypes.c_void_p, ctypes.POINTER(_ParamsC), _c_f32_p, ctypes.POINTER(_StepResultC)], ctypes.c_int32),
        ("angelo_def_neural_forward_eval", [ctypes.c_void_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_float, ctypes.c_int32, _c_f32_p, _c_f32_p], ctypes.c_int32),
    )
    for fn_name, argtypes, restype in _sigs:
        fn = getattr(lib, fn_name)
        fn.argtypes, fn.restype = argtypes, restype

    _LIB_CACHE = lib
    _LIB_PATH = str(path)
    return lib


def native_backend_info():
    """Return hardware acceleration capabilities reported by the compiled native deformable engine."""
    lib = _load_library()
    if lib is None:
        return {
            "available": False, "has_metal": False, "has_accelerate": False, "unified_memory": False,
            "recommended_backend": "NUMPY", "device_name": "NumPy CPU", "cpu_cores": os.cpu_count() or 1,
            "library_path": "",
        }
    info = _BackendInfoC()
    lib.angelo_def_query_backend(ctypes.byref(info))
    return {
        "available": True, "has_metal": bool(info.has_metal), "has_accelerate": bool(info.has_accelerate),
        "unified_memory": bool(info.unified_memory),
        "recommended_backend": BACKEND_NAMES.get(int(info.recommended_backend), "CPU"),
        "device_name": info.device_name.decode("utf-8", errors="replace"),
        "cpu_cores": int(info.cpu_cores), "gpu_max_threads_per_group": int(info.gpu_max_threads_per_group),
        "library_path": _LIB_PATH,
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
    return out.reshape(shape)


_WEIGHT_FIELD_MAP = (
    ("enc0_w", "input_encoder.0.weight"), ("enc0_b", "input_encoder.0.bias"),
    ("enc2_w", "input_encoder.2.weight"), ("enc2_b", "input_encoder.2.bias"),
    ("norm1_w", "blocks.0.norm1.weight"), ("norm1_b", "blocks.0.norm1.bias"),
    ("proj_w", "blocks.0.projection.weight"), ("proj_b", "blocks.0.projection.bias"),
    ("norm2_w", "blocks.0.norm2.weight"), ("norm2_b", "blocks.0.norm2.bias"),
    ("mlp0_w", "blocks.0.mlp.0.weight"), ("mlp0_b", "blocks.0.mlp.0.bias"),
    ("mlp2_w", "blocks.0.mlp.2.weight"), ("mlp2_b", "blocks.0.mlp.2.bias"),
    ("out_norm_w", "output_norm.weight"), ("out_norm_b", "output_norm.bias"),
    ("dir0_w", "direction_head.0.weight"), ("dir0_b", "direction_head.0.bias"),
    ("dir2_w", "direction_head.2.weight"), ("dir2_b", "direction_head.2.bias"),
    ("scale0_w", "scale_head.0.weight"), ("scale0_b", "scale_head.0.bias"),
    ("scale2_w", "scale_head.2.weight"), ("scale2_b", "scale_head.2.bias"),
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
        self.num_verts = int(len(pos))

        p_arr = np.ascontiguousarray(pos, dtype=np.float32)
        m_arr = np.ascontiguousarray(mass, dtype=np.float32)
        pin_arr = np.ascontiguousarray(pinned, dtype=np.uint8)
        pt_arr = np.ascontiguousarray(pin_targets, dtype=np.float32)
        ss_arr = np.ascontiguousarray(stiff_scale, dtype=np.float32)
        bs_arr = np.ascontiguousarray(bend_scale, dtype=np.float32)
        t_arr = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
        tdm_arr = np.ascontiguousarray(tri_dm_inv, dtype=np.float32).reshape(-1, 4)
        ta_arr = np.ascontiguousarray(tri_area, dtype=np.float32).reshape(-1)
        h_arr = np.ascontiguousarray(hinges, dtype=np.int32).reshape(-1, 4)
        hr_arr = np.ascontiguousarray(hinge_rest, dtype=np.float32).reshape(-1)
        hw_arr = np.ascontiguousarray(hinge_weight, dtype=np.float32).reshape(-1)
        e_arr = np.ascontiguousarray(edges, dtype=np.int32).reshape(-1, 2)
        el_arr = np.ascontiguousarray(edge_rest_len, dtype=np.float32).reshape(-1)
        st_arr = np.ascontiguousarray(stitches, dtype=np.int32).reshape(-1, 2)
        tet_arr = np.ascontiguousarray(tets, dtype=np.int32).reshape(-1, 4)
        tet_dm_arr = np.ascontiguousarray(tet_dm_inv, dtype=np.float32).reshape(-1, 9)
        tet_v_arr = np.ascontiguousarray(tet_vol, dtype=np.float32).reshape(-1)
        row_arr = np.ascontiguousarray(csr_row_ptr, dtype=np.int32).reshape(-1)
        nbr_arr = np.ascontiguousarray(csr_nbrs, dtype=np.int32).reshape(-1)
        self.num_tris, self.num_hinges, self.num_edges = int(len(t_arr)), int(len(h_arr)), int(len(e_arr))

        desc = _MeshDescC(
            num_verts=self.num_verts,
            pos=_f32_ptr(p_arr), mass=_f32_ptr(m_arr),
            pinned=_u8_ptr(pin_arr), pin_targets=_f32_ptr(pt_arr),
            stiff_scale=_f32_ptr(ss_arr), bend_scale=_f32_ptr(bs_arr),
            num_tris=len(t_arr), tris=_i32_ptr(t_arr),
            tri_dm_inv=_f32_ptr(tdm_arr), tri_area=_f32_ptr(ta_arr),
            num_hinges=len(h_arr), hinges=_i32_ptr(h_arr),
            hinge_rest=_f32_ptr(hr_arr), hinge_weight=_f32_ptr(hw_arr),
            num_edges=len(e_arr), edges=_i32_ptr(e_arr), edge_rest_len=_f32_ptr(el_arr),
            num_stitches=len(st_arr), stitches=_i32_ptr(st_arr),
            num_tets=len(tet_arr), tets=_i32_ptr(tet_arr),
            tet_dm_inv=_f32_ptr(tet_dm_arr), tet_vol=_f32_ptr(tet_v_arr),
            csr_row_ptr=_i32_ptr(row_arr), csr_nbrs=_i32_ptr(nbr_arr),
        )

        w_ptr = None
        w_keep = []
        if weights is not None and weights.get("_schema") == "full_24" and int(weights.get("_width", 0)) == 96:
            wc = _WeightsC(width=96)
            for field, key in _WEIGHT_FIELD_MAP:
                arr = np.ascontiguousarray(weights[key], dtype=np.float32)
                w_keep.append(arr)
                setattr(wc, field, _f32_ptr(arr))
            w_ptr = ctypes.byref(wc)

        pref = BACKEND_CODES.get(str(backend or "AUTO").upper(), 0)
        handle = lib.angelo_def_create(ctypes.byref(desc), w_ptr, pref)
        if not handle:
            raise RuntimeError("Failed to create native deformable physics session")
        self._handle = handle
        self._out_buf = np.empty((self.num_verts, 3), dtype=np.float32)

    def close(self):
        if self._handle is not None and self._lib is not None:
            self._lib.angelo_def_destroy(self._handle)
            self._handle = None

    def __del__(self):
        self.close()

    def set_colliders(self, verts, tris):
        import numpy as np
        if verts is None or tris is None or len(verts) == 0 or len(tris) == 0:
            _check_rc(self._lib.angelo_def_set_colliders(self._handle, _c_f32_p(), 0, _c_i32_p(), 0), "set_colliders")
            return
        v_arr = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
        t_arr = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
        _check_rc(self._lib.angelo_def_set_colliders(self._handle, _f32_ptr(v_arr), len(v_arr), _i32_ptr(t_arr), len(t_arr)), "set_colliders")

    def set_pins(self, pinned, pin_targets):
        import numpy as np
        pin_arr = _checked_arr(pinned, (self.num_verts,), np.uint8, "pinned")
        pt_arr = _checked_arr(pin_targets, (self.num_verts, 3), np.float32, "pin_targets")
        _check_rc(self._lib.angelo_def_set_pins(self._handle, _u8_ptr(pin_arr), _f32_ptr(pt_arr)), "set_pins")

    def set_positions(self, pos, vel=None):
        import numpy as np
        p_arr = _checked_arr(pos, (self.num_verts, 3), np.float32, "pos")
        v_arr = _checked_arr(vel, (self.num_verts, 3), np.float32, "vel") if vel is not None else None
        _check_rc(self._lib.angelo_def_set_positions(self._handle, _f32_ptr(p_arr), _f32_ptr(v_arr)), "set_positions")

    def get_velocities(self):
        import numpy as np
        v_buf = np.empty((self.num_verts, 3), dtype=np.float32)
        _check_rc(self._lib.angelo_def_get_velocities(self._handle, _f32_ptr(v_buf)), "get_velocities")
        return v_buf.astype(np.float64, copy=True)

    def update_rest_state(self, *, tri_dm_inv=None, tri_area=None, hinge_rest=None, hinge_weight=None, edge_rest_len=None, torn_faces=None):
        import numpy as np
        dm_a = _checked_arr(tri_dm_inv, (self.num_tris, 4), np.float32, "tri_dm_inv") if tri_dm_inv is not None else None
        ta_a = _checked_arr(tri_area, (self.num_tris,), np.float32, "tri_area") if tri_area is not None else None
        hr_a = _checked_arr(hinge_rest, (self.num_hinges,), np.float32, "hinge_rest") if hinge_rest is not None else None
        hw_a = _checked_arr(hinge_weight, (self.num_hinges,), np.float32, "hinge_weight") if hinge_weight is not None else None
        el_a = _checked_arr(edge_rest_len, (self.num_edges,), np.float32, "edge_rest_len") if edge_rest_len is not None else None
        tf_a = _checked_arr(torn_faces, (self.num_tris,), np.uint8, "torn_faces") if torn_faces is not None else None
        _check_rc(
            self._lib.angelo_def_update_rest_state(
                self._handle, _f32_ptr(dm_a), _f32_ptr(ta_a), _f32_ptr(hr_a), _f32_ptr(hw_a), _f32_ptr(el_a), _u8_ptr(tf_a),
            ),
            "update_rest_state",
        )

    def step_frame(
        self, *, dt=1.0 / 24.0, substeps=4, iterations=5, init_mode="ADAPTIVE",
        use_neural=True, soft_attach=False, self_collision=True, enable_dat=True, has_floor=True,
        joint_body_dat=True, tri_ke=200.0, tri_ka=200.0, bend_k=1e-3, tet_mu=1.5e4, tet_lam=1.0e5,
        stitch_k=400.0, attach_k=800.0, gravity=(0.0, 0.0, -9.81), wind=(0.0, 0.0, 0.0),
        air_damping=0.12, body_thickness=0.003, body_stiffness=1.0e4, body_friction=0.3,
        self_thickness=0.0025, self_stiffness=1.0e4, dat_gamma=0.85, floor_z=0.0, max_log_scale=-5.5,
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
        )
        res = _StepResultC()
        _check_rc(self._lib.angelo_def_step_frame(self._handle, ctypes.byref(pc), _f32_ptr(self._out_buf), ctypes.byref(res)), "step_frame")
        if not np.all(np.isfinite(self._out_buf)):
            raise ValueError("Native deformable step produced non-finite coordinates")
        return self._out_buf.astype(np.float64, copy=True), {
            "backend": BACKEND_NAMES.get(int(res.backend_used), "CPU"),
            "step_ms": round(float(res.step_ms), 3), "physics_ms": round(float(res.physics_ms), 3),
            "nn_ms": round(float(res.nn_ms), 3), "dat_truncations": int(res.dat_truncations),
            "active_vt_pairs": int(res.active_vt_pairs), "active_ee_pairs": int(res.active_ee_pairs),
            "max_stretch_ratio": round(float(res.max_stretch), 4),
            "log_scale": [float(res.log_scale[0]), float(res.log_scale[1]), float(res.log_scale[2])],
        }

    def neural_forward_eval(self, grad_cur, grad_prev, prev_dx, log_scale, max_log_scale=-5.5, backend="METAL"):
        import numpy as np
        gc = np.ascontiguousarray(grad_cur, dtype=np.float32).reshape(-1, 3)
        gp = np.ascontiguousarray(grad_prev, dtype=np.float32).reshape(-1, 3)
        pd = np.ascontiguousarray(prev_dx, dtype=np.float32).reshape(-1, 3)
        ls = np.ascontiguousarray(log_scale, dtype=np.float32).reshape(3)
        out_dx, out_ls = np.empty((self.num_verts, 3), dtype=np.float32), np.empty(3, dtype=np.float32)
        code = BACKEND_CODES.get(str(backend).upper(), 1)
        _check_rc(
            self._lib.angelo_def_neural_forward_eval(
                self._handle, _f32_ptr(gc), _f32_ptr(gp), _f32_ptr(pd), _f32_ptr(ls),
                float(max_log_scale), code, _f32_ptr(out_dx), _f32_ptr(out_ls),
            ),
            "neural_forward_eval",
        )
        return out_dx.astype(np.float64), out_ls.astype(np.float64)
