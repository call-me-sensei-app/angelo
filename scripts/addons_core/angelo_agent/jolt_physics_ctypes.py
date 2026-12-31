# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes ABI v2 bindings and loader for Angelo's native Jolt 5.6.0 library (NO_NUMPY_OK)."""

import ctypes as C
import os
from pathlib import Path
import sys

ABI_VERSION = 2

MOTION_STATIC = 0
MOTION_KINEMATIC = 1
MOTION_DYNAMIC = 2

CON_FIXED = 0
CON_POINT = 1
CON_HINGE = 2
CON_SLIDER = 3
CON_PISTON = 4
CON_GENERIC = 5
CON_GENERIC_SPRING = 6
CON_MOTOR = 7

LIMIT_FREE = 0
LIMIT_LOCKED = 1
LIMIT_LIMITED = 2

DOF_ALL = 0x3F
DOF_TX = 1 << 0
DOF_TY = 1 << 1
DOF_TZ = 1 << 2
DOF_RX = 1 << 3
DOF_RY = 1 << 4
DOF_RZ = 1 << 5


class JoltPhysicsError(RuntimeError):
    """Raised when the native Jolt rigid-body engine fails, overflows capacity, or is unavailable."""

    def __init__(
        self,
        message,
        *,
        error_code=0,
        failed_frame=-1,
        failed_substep=-1,
        max_body_pairs=0,
        max_contact_constraints=0,
        cancelled=False,
    ):
        super().__init__(message)
        self.error_code = int(error_code)
        self.failed_frame = int(failed_frame)
        self.failed_substep = int(failed_substep)
        self.max_body_pairs = int(max_body_pairs)
        self.max_contact_constraints = int(max_contact_constraints)
        self.cancelled = bool(cancelled)


JoltProgressFn = C.CFUNCTYPE(C.c_int32, C.c_int32, C.c_int32, C.c_void_p)


class JoltBackendInfoC(C.Structure):
    _fields_ = [
        ("available", C.c_int32),
        ("abi_version", C.c_int32),
        ("version_major", C.c_int32),
        ("version_minor", C.c_int32),
        ("version_patch", C.c_int32),
        ("double_precision", C.c_int32),
        ("deterministic", C.c_int32),
        ("cpu_threads", C.c_int32),
        ("max_bodies_supported", C.c_int32),
        ("world_desc_size", C.c_int32),
        ("body_desc_size", C.c_int32),
        ("constraint_desc_size", C.c_int32),
        ("step_stats_size", C.c_int32),
        ("config_string", C.c_char * 256),
    ]


class JoltWorldDescC(C.Structure):
    _fields_ = [
        ("gravity", C.c_float * 3),
        ("max_bodies", C.c_int32),
        ("max_body_pairs", C.c_int32),
        ("max_contact_constraints", C.c_int32),
        ("num_velocity_steps", C.c_int32),
        ("num_position_steps", C.c_int32),
        ("num_threads", C.c_int32),
        ("allow_sleeping", C.c_int32),
        ("baumgarte", C.c_float),
        ("speculative_contact_distance", C.c_float),
        ("min_velocity_for_restitution", C.c_float),
        ("sleep_velocity_threshold", C.c_float),
    ]


class JoltBodyDescC(C.Structure):
    _fields_ = [
        ("shape_id", C.c_int32),
        ("motion_type", C.c_int32),
        ("use_ccd", C.c_int32),
        ("start_asleep", C.c_int32),
        ("allow_sleeping", C.c_int32),
        ("collision_mask", C.c_uint32),
        ("allowed_dofs", C.c_uint32),
        ("pos", C.c_double * 3),
        ("rot_wxyz", C.c_float * 4),
        ("lin_vel", C.c_float * 3),
        ("ang_vel", C.c_float * 3),
        ("mass", C.c_float),
        ("friction", C.c_float),
        ("restitution", C.c_float),
        ("linear_damping", C.c_float),
        ("angular_damping", C.c_float),
        ("gravity_factor", C.c_float),
    ]


class JoltConstraintDescC(C.Structure):
    _fields_ = [
        ("type", C.c_int32),
        ("body1_idx", C.c_int32),
        ("body2_idx", C.c_int32),
        ("disable_collisions", C.c_int32),
        ("is_bond", C.c_int32),
        ("auto_detect_point", C.c_int32),
        ("pivot", C.c_double * 3),
        ("axis_x", C.c_float * 3),
        ("axis_y", C.c_float * 3),
        ("axis_z", C.c_float * 3),
        ("limit_mode", C.c_int32 * 6),
        ("limit_min", C.c_float * 6),
        ("limit_max", C.c_float * 6),
        ("spring_enabled", C.c_int32 * 6),
        ("spring_stiffness", C.c_float * 6),
        ("spring_damping", C.c_float * 6),
        ("motor_lin_enabled", C.c_int32),
        ("motor_ang_enabled", C.c_int32),
        ("motor_lin_target_vel", C.c_float),
        ("motor_ang_target_vel", C.c_float),
        ("motor_lin_max_impulse", C.c_float),
        ("motor_ang_max_impulse", C.c_float),
        ("breaking_impulse_ns", C.c_float),
        ("breaking_force_n", C.c_float),
        ("breaking_torque_nm", C.c_float),
    ]


class JoltStepStatsC(C.Structure):
    _fields_ = [
        ("frames_completed", C.c_int32),
        ("total_substeps", C.c_int32),
        ("active_bodies_final", C.c_int32),
        ("sleeping_bodies_final", C.c_int32),
        ("broken_constraints_total", C.c_int32),
        ("broken_bonds_total", C.c_int32),
        ("intact_bonds_final", C.c_int32),
        ("first_break_frame", C.c_int32),
        ("last_break_frame", C.c_int32),
        ("settled_frame", C.c_int32),
        ("contact_events_total", C.c_int32),
        ("max_linear_speed", C.c_float),
        ("max_contact_impulse", C.c_float),
        ("solve_ms", C.c_float),
        ("error_code", C.c_int32),
        ("failed_frame", C.c_int32),
        ("failed_substep", C.c_int32),
        ("max_body_pairs", C.c_int32),
        ("max_contact_constraints", C.c_int32),
        ("cancelled", C.c_int32),
    ]


_c_f32_p = C.POINTER(C.c_float)
_c_f64_p = C.POINTER(C.c_double)
_c_i32_p = C.POINTER(C.c_int32)
_c_i8_p = C.POINTER(C.c_int8)

_SIGS = (
    ("angelo_jolt_query_backend", [C.POINTER(JoltBackendInfoC)], C.c_int32),
    ("angelo_jolt_world_create", [C.POINTER(JoltWorldDescC)], C.c_void_p),
    ("angelo_jolt_world_destroy", [C.c_void_p], None),
    ("angelo_jolt_shape_create_box", [C.c_void_p, C.c_float, C.c_float, C.c_float, C.c_float], C.c_int32),
    ("angelo_jolt_shape_create_sphere", [C.c_void_p, C.c_float], C.c_int32),
    ("angelo_jolt_shape_create_capsule", [C.c_void_p, C.c_float, C.c_float], C.c_int32),
    ("angelo_jolt_shape_create_cylinder", [C.c_void_p, C.c_float, C.c_float, C.c_float], C.c_int32),
    ("angelo_jolt_shape_create_cone", [C.c_void_p, C.c_float, C.c_float, C.c_float], C.c_int32),
    ("angelo_jolt_shape_create_convex_hull", [C.c_void_p, _c_f32_p, C.c_int32, C.c_float], C.c_int32),
    ("angelo_jolt_shape_create_static_mesh", [C.c_void_p, _c_f32_p, C.c_int32, _c_i32_p, C.c_int32], C.c_int32),
    ("angelo_jolt_shape_create_compound", [C.c_void_p, _c_i32_p, _c_f32_p, _c_f32_p, C.c_int32], C.c_int32),
    ("angelo_jolt_shape_was_fallback", [C.c_void_p, C.c_int32], C.c_int32),
    ("angelo_jolt_add_body", [C.c_void_p, C.POINTER(JoltBodyDescC)], C.c_int32),
    ("angelo_jolt_add_constraint", [C.c_void_p, C.POINTER(JoltConstraintDescC)], C.c_int32),
    ("angelo_jolt_optimize_broadphase", [C.c_void_p], C.c_int32),
    ("angelo_jolt_apply_body_impulse", [C.c_void_p, C.c_int32, _c_f32_p, _c_f64_p], C.c_int32),
    ("angelo_jolt_apply_radial_impulse", [C.c_void_p, _c_f64_p, C.c_float, C.c_float, C.c_float], C.c_int32),
    (
        "angelo_jolt_step_frames",
        [
            C.c_void_p, C.c_int32, C.c_float, C.c_int32,
            C.c_int32, C.c_int32,
            _c_i32_p, C.c_int32, _c_f64_p, _c_f32_p, _c_i8_p,
            _c_f64_p, _c_f32_p, _c_i32_p,
            JoltProgressFn, C.c_void_p, C.POINTER(JoltStepStatsC),
        ],
        C.c_int32,
    ),
)

_LIB_CACHE = None
_LIB_TRIED = False
_LIB_PATH = ""
_LIB_ERROR = ""
_DLL_HANDLES = []
_DLL_DIRS_ADDED = set()
_DEP_LIB_REF = None


def _library_filename():
    if sys.platform == "darwin":
        return "libbf_intern_angelo_jolt.dylib"
    if sys.platform == "win32":
        return "bf_intern_angelo_jolt.dll"
    return "libbf_intern_angelo_jolt.so"


def _jolt_dep_filenames():
    if sys.platform == "darwin":
        return ("libJolt.dylib",)
    if sys.platform == "win32":
        return ("jolt.dll", "jolt_d.dll")
    return ("libJolt.so",)


def _is_script_confined(err):
    try:
        from . import script_confinement
        return isinstance(err, script_confinement.ScriptConfined)
    except Exception:
        return type(err).__name__ == "ScriptConfined"


def _is_release_install():
    from .deformable_native_ctypes import _is_release_install as _rel
    return _rel()


def _runtime_search_dirs():
    dirs = []
    try:
        import bpy
        for scope in ("SYSTEM_LIBS", "LOCAL", "SYSTEM"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                dirs.extend([
                    p, p / "lib", p / "blender.shared",
                    p.parent / "lib", p.parent / "blender.shared",
                    p.parent / "Resources" / "lib",
                ])
        binary_path = getattr(bpy.app, "binary_path", "")
        if binary_path:
            bin_dir = Path(binary_path).resolve().parent
            dirs.extend([
                bin_dir, bin_dir / "lib", bin_dir / "blender.shared",
                bin_dir.parent / "Resources" / "lib",
            ])
    except ImportError:
        pass
    return dirs


def find_jolt_library():
    """Locate ``bf_intern_angelo_jolt`` across bundle/install layouts (or ``ANGELO_JOLT_LIB`` in dev builds)."""
    fname = _library_filename()
    here = Path(__file__).resolve().parent
    candidates = [here / fname, here / "native" / fname]
    for d in _runtime_search_dirs():
        candidates.append(d / fname)
        candidates.append(d / "scripts" / "addons_core" / "angelo_agent" / fname)

    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / fname, exe_dir / "lib" / fname, exe_dir / "blender.shared" / fname,
        exe_dir.parent / "Resources" / "lib" / fname, exe_dir.parent / "lib" / fname,
        exe_dir.parent / "blender.shared" / fname,
    ])
    if len(exe_dir.parents) >= 3:
        candidates.extend([
            exe_dir.parents[1] / "lib" / fname,
            exe_dir.parents[1] / fname,
            exe_dir.parents[2] / "lib" / fname,
            exe_dir.parents[2] / "blender.shared" / fname,
            exe_dir.parents[2] / fname,
        ])
    if not _is_release_install():
        env_p = os.environ.get("ANGELO_JOLT_LIB", "").strip()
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


def _prepare_jolt_dependency(lib_path):
    """Ensure ``libJolt`` / ``jolt.dll`` is discoverable before ``ctypes.CDLL(lib_path)``."""
    global _DEP_LIB_REF
    dep_names = _jolt_dep_filenames()
    lib_dir = lib_path.parent
    search_dirs = [lib_dir, lib_dir.parent / "blender.shared", lib_dir.parent / "lib"]
    search_dirs.extend(_runtime_search_dirs())
    search_dirs.extend([
        lib_dir.parent / "bin" / "Angelo.app" / "Contents" / "Resources" / "lib",
        lib_dir.parent / "bin" / "lib",
        lib_dir.parent / "bin" / "blender.shared",
    ])
    if not _is_release_install():
        env_dep = os.environ.get("ANGELO_JOLT_DEP_LIB", "").strip()
        if env_dep:
            ep = Path(env_dep)
            search_dirs.insert(0, ep.parent if ep.is_file() else ep)

    if sys.platform == "win32":
        add_dir = getattr(os, "add_dll_directory", None)
        if add_dir is not None:
            for d in search_dirs:
                key = str(d)
                if key in _DLL_DIRS_ADDED or not d.is_dir():
                    continue
                try:
                    _DLL_HANDLES.append(add_dir(key))
                    _DLL_DIRS_ADDED.add(key)
                except OSError:
                    pass
        return

    for dn in dep_names:
        if (lib_dir / dn).is_file():
            return
    if not _is_release_install():
        env_dep = os.environ.get("ANGELO_JOLT_DEP_LIB", "").strip()
        if env_dep and Path(env_dep).is_file():
            try:
                _DEP_LIB_REF = C.CDLL(env_dep, mode=getattr(C, "RTLD_GLOBAL", 0))
                return
            except OSError:
                pass
    for d in search_dirs:
        for dn in dep_names:
            cand = d / dn
            if cand.is_file():
                try:
                    _DEP_LIB_REF = C.CDLL(str(cand), mode=getattr(C, "RTLD_GLOBAL", 0))
                    return
                except OSError:
                    continue


def _verify_abi(lib):
    """Verify native ABI version and ctypes struct sizes match the compiled shared library."""
    info = JoltBackendInfoC()
    rc = int(lib.angelo_jolt_query_backend(C.byref(info)))
    if rc != 0 or not info.available:
        return f"query_failed:{rc}"
    if int(info.abi_version) != ABI_VERSION:
        return f"abi_mismatch:expected={ABI_VERSION},actual={int(info.abi_version)}"
    checks = (
        ("world_desc", int(info.world_desc_size), C.sizeof(JoltWorldDescC)),
        ("body_desc", int(info.body_desc_size), C.sizeof(JoltBodyDescC)),
        ("constraint_desc", int(info.constraint_desc_size), C.sizeof(JoltConstraintDescC)),
        ("step_stats", int(info.step_stats_size), C.sizeof(JoltStepStatsC)),
    )
    for label, actual, expected in checks:
        if actual != expected:
            return f"struct_size_mismatch:{label}:expected={expected},actual={actual}"
    return ""


def load_jolt_library(*, retry=False):
    """Load, bind, and ABI-verify ``bf_intern_angelo_jolt`` safely across macOS, Windows, and Linux."""
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_ERROR
    if _LIB_TRIED and not retry:
        return _LIB_CACHE
    if retry:
        _LIB_CACHE, _LIB_PATH, _LIB_ERROR = None, "", ""
    try:
        path = find_jolt_library()
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_CACHE, _LIB_ERROR = True, None, str(err)
        return None
    if path is None:
        _LIB_TRIED, _LIB_CACHE, _LIB_ERROR = True, None, "library_not_found"
        return None
    try:
        _prepare_jolt_dependency(path)
        lib = C.CDLL(str(path))
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_CACHE, _LIB_ERROR = True, None, str(err)
        return None
    try:
        for fn_name, argtypes, restype in _SIGS:
            fn = getattr(lib, fn_name)
            fn.argtypes, fn.restype = argtypes, restype
    except AttributeError as err:
        _LIB_TRIED, _LIB_CACHE, _LIB_ERROR = True, None, f"stale_library: {err}"
        return None
    abi_err = _verify_abi(lib)
    if abi_err:
        _LIB_TRIED, _LIB_CACHE, _LIB_PATH, _LIB_ERROR = True, None, str(path), abi_err
        return None
    _LIB_TRIED, _LIB_CACHE, _LIB_PATH, _LIB_ERROR = True, lib, str(path), ""
    return lib


def jolt_backend_info():
    """Return full diagnostic backend metadata (including ``library_path`` for local diagnostics)."""
    lib = load_jolt_library()
    if lib is None:
        return {
            "available": False, "abi_version": 0, "version": "", "double_precision": False,
            "deterministic": False, "cpu_threads": 0, "max_bodies_supported": 0,
            "config_string": "", "library_path": _LIB_PATH,
            "error": _LIB_ERROR or "library_not_found",
        }
    info = JoltBackendInfoC()
    rc = lib.angelo_jolt_query_backend(C.byref(info))
    if rc != 0 or not info.available:
        return {
            "available": False, "abi_version": 0, "version": "", "double_precision": False,
            "deterministic": False, "cpu_threads": 0, "max_bodies_supported": 0,
            "config_string": "", "library_path": _LIB_PATH, "error": f"query_failed:{rc}",
        }
    return {
        "available": True,
        "abi_version": int(info.abi_version),
        "version": f"{info.version_major}.{info.version_minor}.{info.version_patch}",
        "double_precision": bool(info.double_precision),
        "deterministic": bool(info.deterministic),
        "cpu_threads": int(info.cpu_threads),
        "max_bodies_supported": int(info.max_bodies_supported),
        "config_string": info.config_string.decode("utf-8", "replace").strip(),
        "library_path": _LIB_PATH,
        "error": "",
    }


def jolt_backend_public_info():
    """Return agent/API-safe backend metadata without leaking host absolute library paths."""
    info = dict(jolt_backend_info())
    info.pop("library_path", None)
    return info
