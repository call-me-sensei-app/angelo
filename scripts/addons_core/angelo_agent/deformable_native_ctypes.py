# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""ctypes ABI structs, library lookup & version-tolerant loader for ``bf_intern_angelo_deformable`` (NO_NUMPY_OK)."""

import ctypes
import os
from pathlib import Path
import sys

BACKEND_CODES = {"AUTO": 0, "METAL": 1, "ACCELERATE": 2, "CPU": 3, "CUDA": 4, "HIP": 5, "ONEAPI": 6}
BACKEND_NAMES = {0: "AUTO", 1: "METAL", 2: "ACCELERATE", 3: "CPU", 4: "CUDA", 5: "HIP", 6: "ONEAPI"}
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
        ("has_cuda", ctypes.c_int32),
    ]


class _BackendInfoV2C(ctypes.Structure):
    _fields_ = [
        ("has_metal", ctypes.c_int32), ("has_cuda", ctypes.c_int32),
        ("has_hip", ctypes.c_int32), ("has_oneapi", ctypes.c_int32),
        ("has_accelerate", ctypes.c_int32), ("unified_memory", ctypes.c_int32),
        ("recommended_backend", ctypes.c_int32), ("cpu_cores", ctypes.c_int32),
        ("gpu_max_threads_per_group", ctypes.c_int32), ("device_name", ctypes.c_char * 128),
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
        ("self_friction", ctypes.c_float), ("attach_max_force", ctypes.c_float),
        ("chebyshev_rho", ctypes.c_float), ("strain_limit", ctypes.c_float),
        ("enable_crossing_repair", ctypes.c_int32), ("report_crossings", ctypes.c_int32),
        ("settle_damping", ctypes.c_float), ("vel_sleep_eps", ctypes.c_float),
    ]


class _StepResultC(ctypes.Structure):
    _fields_ = [
        ("backend_used", ctypes.c_int32), ("step_ms", ctypes.c_float), ("physics_ms", ctypes.c_float),
        ("nn_ms", ctypes.c_float), ("dat_truncations", ctypes.c_int32), ("active_vt_pairs", ctypes.c_int32),
        ("active_ee_pairs", ctypes.c_int32), ("max_stretch", ctypes.c_float), ("log_scale", ctypes.c_float * 3),
        ("p95_stretch", ctypes.c_float), ("grab_force_n", ctypes.c_float), ("grab_point", ctypes.c_float * 3),
        ("grab_saturated", ctypes.c_int32), ("crossing_edges", ctypes.c_int32),
    ]


_LIB_CACHE = None
_LIB_TRIED = False
_LIB_PATH = ""
_LIB_LOAD_ERROR = ""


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
                markers.extend([p / "agent-runtime-release.json", p.parent / "agent-runtime-release.json"])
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
                    p / fname, p / "lib" / fname, p / "blender.shared" / fname,
                    p / "scripts" / "addons_core" / "angelo_agent" / fname,
                    p.parent / "lib" / fname, p.parent / "blender.shared" / fname,
                    p.parent / "Resources" / "lib" / fname,
                ])
        binary_path = getattr(bpy.app, "binary_path", "")
        if binary_path:
            bin_dir = Path(binary_path).resolve().parent
            candidates.extend([
                bin_dir / fname, bin_dir / "lib" / fname, bin_dir / "blender.shared" / fname,
                bin_dir.parent / "Resources" / "lib" / fname,
            ])
    except ImportError:
        pass

    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / fname, exe_dir / "lib" / fname, exe_dir / "blender.shared" / fname,
        exe_dir.parent / "Resources" / "lib" / fname, exe_dir.parent / "lib" / fname,
        exe_dir.parent / "blender.shared" / fname,
    ])
    if len(exe_dir.parents) >= 3:
        # Bundled Python lives at <Resources>/5.3/python/bin/python3.x (macOS/Linux) or <root>/5.3/python/python.exe (Windows).
        candidates.extend([
            exe_dir.parents[1] / "lib" / fname,
            exe_dir.parents[1] / fname,
            exe_dir.parents[2] / "lib" / fname,
            exe_dir.parents[2] / "blender.shared" / fname,
            exe_dir.parents[2] / fname,
        ])
    if not _is_release_install():
        env_p = os.environ.get("ANGELO_DEFORMABLE_LIB", "").strip()
        if env_p and Path(env_p).is_file():
            return Path(env_p)
    seen = set()
    for cand in candidates:
        key = str(cand)
        if key not in seen:
            seen.add(key)
            if cand.is_file():
                return cand
    return None


_REQUIRED_SIGS = (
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
    ("angelo_def_detect_pairs_debug", [ctypes.c_void_p, ctypes.c_float, ctypes.c_int32, _c_i32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32, _c_i32_p], ctypes.c_int32),
)
_OPTIONAL_SIGS = (
    ("angelo_def_set_cloth_aniso", [ctypes.c_void_p, _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_float], ctypes.c_int32),
    ("angelo_def_set_vertex_mass", [ctypes.c_void_p, _c_f32_p], ctypes.c_int32),
    ("angelo_def_set_grab", [ctypes.c_void_p, ctypes.c_int32, _c_i32_p, _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_float, ctypes.c_float], ctypes.c_int32),
    ("angelo_def_count_crossings", [ctypes.c_void_p, _c_i32_p, _c_i32_p, ctypes.c_int32], ctypes.c_int32),
    ("angelo_def_repair_crossings", [ctypes.c_void_p, ctypes.c_int32, ctypes.c_float, _c_f32_p, _c_i32_p], ctypes.c_int32),
    ("angelo_def_set_local_sleep", [ctypes.c_void_p, ctypes.c_int32], ctypes.c_int32),
    ("angelo_def_is_sleeping", [ctypes.c_void_p], ctypes.c_int32),
    ("angelo_def_set_anchor_weights", [ctypes.c_void_p, _c_f32_p, _c_f32_p], ctypes.c_int32),
    ("angelo_def_last_fallback_reason", [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32], ctypes.c_int32),
)


def load_native_library():
    """Load and bind ``bf_intern_angelo_deformable`` safely, tolerating stale builds without crashing."""
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_LOAD_ERROR
    if _LIB_TRIED:
        return _LIB_CACHE
    try:
        path = find_native_library()
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_LOAD_ERROR = True, str(err)
        return None
    if path is None:
        _LIB_TRIED, _LIB_LOAD_ERROR = True, "library_not_found"
        return None
    try:
        lib = ctypes.CDLL(str(path))
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_LOAD_ERROR = True, str(err)
        return None
    try:
        for fn_name, argtypes, restype in _REQUIRED_SIGS:
            fn = getattr(lib, fn_name)
            fn.argtypes, fn.restype = argtypes, restype
    except AttributeError as err:
        _LIB_TRIED, _LIB_LOAD_ERROR = True, "stale_library: %s" % err
        return None
    for fn_name, argtypes, restype in _OPTIONAL_SIGS:
        fn = getattr(lib, fn_name, None)
        if fn is not None:
            fn.argtypes, fn.restype = argtypes, restype
    _LIB_TRIED, _LIB_CACHE, _LIB_PATH, _LIB_LOAD_ERROR = True, lib, str(path), ""
    return lib


def library_meta():
    return _LIB_PATH, _LIB_LOAD_ERROR
