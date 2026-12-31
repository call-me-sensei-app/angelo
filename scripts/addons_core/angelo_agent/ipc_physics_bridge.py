# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes bridge to Angelo's native Exact IPC Cloth, Finite-Cell Soft-Body & Cosserat Hair solver.

Exports C symbols compiled directly into ``bf_intern_angelo_deformable`` (Apple Metal, NVIDIA CUDA
via runtime driver loading, and full deterministic multi-threaded C++20 CPU fallback across macOS,
Windows, and Linux). Safe to import without NumPy (``NO_NUMPY_OK`` at module import time).
"""

import atexit
import ctypes as C
import os
from pathlib import Path
import struct
import threading

from .deformable_native_ctypes import library_meta, load_native_library

# Blender 5.3 BKE_pointcache.h constants for native Cloth / Soft Body external .bphys caches.
_PTCACHE_TYPE_SOFTBODY = 0
_PTCACHE_TYPE_CLOTH = 2
_PTCACHE_TYPEFLAG_COMPRESS = 1 << 16
_BPHYS_DATA_LOCATION = 1 << 1
_BPHYS_DATA_VELOCITY = 1 << 2
_BPHYS_DATA_XCONST = 1 << 4


def write_blender_bphys_cache(
    cache_dir,
    cache_name,
    frames_pos_world,
    frames_vel_world=None,
    *,
    kind="CLOTH",
    start_frame=1,
    index=0,
    dt_seconds=None,
    write_info_frame=True,
    clean_stale=False,
):
    """Write native Blender 5.3 ``BPHYSICS`` ``.bphys`` files readable directly by Cloth / Soft Body modifiers.

    Writes Blender's frame-0 info header (``<name>_000000_<idx>.bphys`` with ``data_types=0``) so
    ``BKE_ptcache_load_external`` reads exact ``cache->totpoint`` instead of falling back to legacy
    fixed-element sizing. When ``dt_seconds`` is provided, scales velocities from m/s to m/frame to
    match Blender's Cloth/Soft Body subframe velocity convention (``PTCACHE_VEL_PER_SEC`` unset).
    """
    import numpy as np

    out_dir = Path(cache_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    is_cloth = str(kind or "CLOTH").upper() != "SOFT_BODY"
    ptype = _PTCACHE_TYPE_CLOTH if is_cloth else _PTCACHE_TYPE_SOFTBODY
    data_mask = (_BPHYS_DATA_LOCATION | _BPHYS_DATA_VELOCITY | _BPHYS_DATA_XCONST) if is_cloth else (
        _BPHYS_DATA_LOCATION | _BPHYS_DATA_VELOCITY
    )
    typeflag = ptype | _PTCACHE_TYPEFLAG_COMPRESS
    idx_int = int(index)
    vel_scale = float(dt_seconds) if (dt_seconds is not None and float(dt_seconds) > 0.0) else 1.0

    if clean_stale:
        suffix = f"_{idx_int:02d}.bphys"
        prefix = f"{cache_name}_"
        for old in list(out_dir.glob(f"{prefix}*{suffix}")):
            try:
                old.unlink()
            except OSError:
                pass

    n_pts_info = 0
    written = []
    for fi, pos_w in enumerate(frames_pos_world):
        frame = int(start_frame) + fi
        pos_f32 = np.ascontiguousarray(pos_w, dtype="<f4").reshape(-1, 3)
        n_pts = len(pos_f32)
        if fi == 0:
            n_pts_info = n_pts
        if frames_vel_world and fi < len(frames_vel_world):
            vel_raw = np.asarray(frames_vel_world[fi], dtype=np.float64).reshape(n_pts, 3)
            vel_f32 = np.ascontiguousarray(vel_raw * vel_scale, dtype="<f4")
        else:
            vel_f32 = np.zeros_like(pos_f32)
        cols = [pos_f32.tobytes(), vel_f32.tobytes()]
        if is_cloth:
            cols.append(pos_f32.tobytes())
        header = struct.pack("<8sIII", b"BPHYSICS", typeflag, n_pts, data_mask)
        # Prefix each column with 0x00 (PTCACHE_COMPRESS_NO) per Blender pointcache.cc compressed-column layout.
        payload = header + b"".join(b"\x00" + col for col in cols)
        fpath = out_dir / f"{cache_name}_{frame:06d}_{idx_int:02d}.bphys"
        fpath.write_bytes(payload)
        written.append(str(fpath))

    if write_info_frame and n_pts_info > 0 and int(start_frame) > 0:
        # Frame-0 info header (data_types=0, 0 payload bytes) for BKE_ptcache_load_external.
        info_hdr = struct.pack("<8sIII", b"BPHYSICS", ptype, n_pts_info, 0)
        info_path = out_dir / f"{cache_name}_000000_{idx_int:02d}.bphys"
        info_path.write_bytes(info_hdr)

    return str(out_dir), len(written)

_i, _d, _p, _s = C.c_int, C.c_double, C.c_void_p, C.c_size_t
_GO_ON = C.CFUNCTYPE(_i, _p)


def _struct(name, *fields):
    return type(name, (C.Structure,), {"_fields_": list(fields)})


ClothFabricC = _struct(
    "ClothFabricC",
    *((k, _d) for k in (
        "density warp weft shear linearity load bend_warp bend_weft friction thickness drag damping flat grip"
    ).split()),
)

ClothSolidC = _struct(
    "ClothSolidC",
    *((k, _d) for k in "density young poisson damping friction thickness grip drag size".split()),
)

ClothSceneC = _struct(
    "ClothSceneC",
    ("size", _s),
    *((k, _i) for k in "points triangles fabrics seams struts body_points body_triangles".split()),
    *((k, _p) for k in "rest start triangle grain fabric fabric_of shrink hold seam seam_force".split()),
    *((k, _p) for k in "strut strut_length strut_pull strut_push ghost body body_triangle body_friction".split()),
    ("body_thickness", _d),
    ("blown", _p),
    ("between", _p),
    ("body_number", _i),
    *((k, _p) for k in "seam_break hold_break strut_break solid".split()),
    ("solids", _i),
    *((k, _p) for k in "solid_of body_layer mass drag strut_damping hold_damping times away same".split()),
)

ClothPressC = _struct(
    "ClothPressC",
    ("push", _d * 3), ("pressure", _d), ("gas", _d), ("filling", _d), ("more", _d),
)

ClothOptionsC = _struct(
    "ClothOptionsC",
    ("size", _s), ("device", C.c_char_p), ("threads", _i), ("steps", _i),
    ("count", _i), ("go_on", _GO_ON), ("user", _p),
)

ClothMotionC = _struct(
    "ClothMotionC",
    ("size", _s), ("seconds", _d), ("target", _p), ("body", _p),
    ("gravity", _d * 3), ("wind", _d * 3), ("air", _d),
    ("press", _p), ("presses", _i), ("pull", _p), ("settle", _p),
)

ClothReportC = _struct(
    "ClothReportC",
    ("size", _s),
    *((k, _i) for k in "steps unsolved crossed through".split()),
    ("gap", _d), ("seconds", _d), ("parted", _i),
)

HairFibreC = _struct(
    "HairFibreC",
    *((k, _d) for k in "diameter young density twist damping friction grip cling air".split()),
)

HairSceneC = _struct(
    "HairSceneC",
    ("size", _s), ("hairs", _i), ("points", _i), ("body_points", _i), ("body_triangles", _i),
    ("first", _p), ("point", _p), ("fibre", HairFibreC), ("thick", _p), ("stands_for", _p),
    ("hold", _d), ("gravity", _d * 3), ("stay", _p), ("body", _p), ("body_triangle", _p), ("gap", _d),
)

HairOptionsC = _struct(
    "HairOptionsC",
    ("size", _s), ("device", C.c_char_p), ("threads", _i), ("steps", _i),
    ("tolerance", _d), ("go_on", _GO_ON), ("user", _p),
)

HairMotionC = _struct(
    "HairMotionC",
    ("size", _s), ("seconds", _d), ("root", _p), ("turn", _p), ("body", _p),
    ("gravity", _d * 3), ("wind", _d * 3), ("pull", _p), ("breeze", _p),
)

HairReportC = _struct(
    "HairReportC",
    ("size", _s), ("steps", _i), ("unsolved", _i), ("through", _i), ("rounds", _d), ("seconds", _d),
)


_SCENE_ARRAY_FIELDS = {
    "rest": ("f8", 3, "points"),
    "start": ("f8", 3, "points"),
    "triangle": ("i4", 3, "triangles"),
    "grain": ("f8", 3, "triangles"),
    "fabric_of": ("i4", 1, "triangles"),
    "shrink": ("f8", 1, "triangles"),
    "hold": ("f8", 1, "points"),
    "seam": ("i4", 2, "seams"),
    "seam_force": ("f8", 1, "seams"),
    "seam_break": ("f8", 1, "seams"),
    "hold_break": ("f8", 1, "points"),
    "strut_break": ("f8", 1, "struts"),
    "strut": ("i4", 2, "struts"),
    "strut_length": ("f8", 1, "struts"),
    "strut_pull": ("f8", 1, "struts"),
    "strut_push": ("f8", 1, "struts"),
    "ghost": ("u1", 1, "triangles"),
    "body": ("f8", 3, "body_points"),
    "body_triangle": ("i4", 3, "body_triangles"),
    "body_friction": ("f8", 1, "body_points"),
    "body_layer": ("f8", 1, "body_points"),
    "blown": ("f8", 1, "triangles"),
    "solid_of": ("i4", 1, "triangles"),
    "mass": ("f8", 1, "points"),
    "drag": ("f8", 1, "points"),
    "strut_damping": ("f8", 1, "struts"),
    "hold_damping": ("f8", 1, "points"),
    "times": ("f8", 3, "triangles"),
    "same": ("i4", 1, "points"),
}


class IpcPhysicsError(RuntimeError):
    """Raised when the native Exact IPC cloth/soft-body/hair solver reports an error."""


class IpcPhysicsStopped(Exception):
    """Raised when a caller-provided cancellation callback stops an IPC step cleanly."""


_BOUND_LIB = None
_BOUND_LOCK = threading.RLock()
_ATEXIT_REGISTERED = False


def _bind_ipc_library():
    """Bind ``cloth_*`` and ``hair_*`` symbols on ``bf_intern_angelo_deformable`` once."""
    global _BOUND_LIB, _ATEXIT_REGISTERED
    with _BOUND_LOCK:
        if _BOUND_LIB is not None:
            return _BOUND_LIB
        lib = load_native_library()
        if lib is None or not hasattr(lib, "cloth_new") or not hasattr(lib, "cloth_devices"):
            return None
        cloth_specs = (
            ("cloth_new", _p, [C.POINTER(ClothSceneC), C.POINTER(ClothOptionsC)]),
            ("cloth_step", _i, [_p, C.POINTER(ClothMotionC), C.POINTER(ClothReportC)]),
            ("cloth_read", None, [_p, _p, _p]),
            ("cloth_save", _s, [_p, _p, _s]),
            ("cloth_load", _i, [_p, _p, _s]),
            ("cloth_free", None, [_p]),
            ("cloth_cuts", _i, [C.POINTER(ClothSceneC)]),
            ("cloth_full", _i, [_i, _p, _i, _p, _p, _p]),
            ("cloth_tangled", _i, [_p, _p]),
            ("cloth_volume", _d, [_p, _i]),
            ("cloth_crossed", _i, [_p, _i, _p, _i, _p, _i]),
            ("cloth_error", C.c_char_p, []),
            ("cloth_version", C.c_char_p, []),
            ("cloth_device", C.c_char_p, [_p]),
            ("cloth_devices", C.c_char_p, []),
            ("cloth_trouble", C.c_char_p, []),
            ("cloth_preparing", _i, []),
            ("cloth_leave", None, []),
            ("cloth_going", _i, [_p]),
        )
        mandatory = ("cloth_new", "cloth_step", "cloth_read", "cloth_free", "cloth_devices", "cloth_error")
        if not all(hasattr(lib, m) for m in mandatory):
            return None
        for name, restype, argtypes in cloth_specs:
            fn = getattr(lib, name, None)
            if fn is not None:
                fn.restype = restype
                fn.argtypes = argtypes
        hair_specs = (
            ("hair_new", _p, [C.POINTER(HairSceneC), C.POINTER(HairOptionsC)]),
            ("hair_step", _i, [_p, C.POINTER(HairMotionC), C.POINTER(HairReportC)]),
            ("hair_read", None, [_p, _p, _p]),
            ("hair_save", _s, [_p, _p, _s]),
            ("hair_load", _i, [_p, _p, _s]),
            ("hair_device", C.c_char_p, [_p]),
            ("hair_free", None, [_p]),
        )
        for name, restype, argtypes in hair_specs:
            fn = getattr(lib, name, None)
            if fn is not None:
                fn.restype = restype
                fn.argtypes = argtypes
        if not _ATEXIT_REGISTERED and hasattr(lib, "cloth_leave"):
            atexit.register(lib.cloth_leave)
            _ATEXIT_REGISTERED = True
        _BOUND_LIB = lib
        return lib


def _last_error(lib):
    if lib is None or not hasattr(lib, "cloth_error"):
        return "Exact IPC library not loaded"
    raw = lib.cloth_error()
    return raw.decode("utf-8", errors="replace") if raw else ""


def ipc_abi_sizes():
    """Return byte sizes of all ctypes ABI structs for cross-platform contract verification."""
    return {
        "cloth_fabric": C.sizeof(ClothFabricC),
        "cloth_solid": C.sizeof(ClothSolidC),
        "cloth_scene": C.sizeof(ClothSceneC),
        "cloth_press": C.sizeof(ClothPressC),
        "cloth_options": C.sizeof(ClothOptionsC),
        "cloth_motion": C.sizeof(ClothMotionC),
        "cloth_report": C.sizeof(ClothReportC),
        "hair_fibre": C.sizeof(HairFibreC),
        "hair_scene": C.sizeof(HairSceneC),
        "hair_options": C.sizeof(HairOptionsC),
        "hair_motion": C.sizeof(HairMotionC),
        "hair_report": C.sizeof(HairReportC),
    }


def ipc_is_preparing():
    """Return True while the GPU driver is compiling Metal/PTX shaders for Exact IPC."""
    lib = _bind_ipc_library()
    if lib is None or not hasattr(lib, "cloth_preparing"):
        return False
    return bool(lib.cloth_preparing())


def ipc_backend_info():
    """Return cross-platform availability and hardware devices for the Exact IPC Cloth/Soft-Body/Hair engine."""
    lib = _bind_ipc_library()
    lib_path, load_err = library_meta()
    if lib is None:
        return {
            "available": False,
            "hair_available": False,
            "version": "",
            "devices": {},
            "hair_devices": {},
            "recommended_device": "",
            "recommended_hair_device": "",
            "has_gpu": False,
            "has_metal": False,
            "has_cuda": False,
            "gpu_name": "",
            "preparing": False,
            "cpu_cores": os.cpu_count() or 1,
            "trouble": load_err or "bf_intern_angelo_deformable without Exact IPC symbols",
            "library_path": lib_path,
        }
    raw_devs = lib.cloth_devices()
    devices = {}
    if raw_devs:
        for line in raw_devs.decode("utf-8", errors="replace").splitlines():
            if "\t" in line:
                k, v = line.split("\t", 1)
                devices[k.strip()] = v.strip()
    dev_keys = list(devices.keys())
    has_metal = any(k.startswith("metal") for k in dev_keys)
    has_cuda = any(k.startswith("cuda") for k in dev_keys)
    gpu_keys = [k for k in dev_keys if k != "cpu"]
    rec = dev_keys[0] if dev_keys else "cpu"
    # Cosserat hair GPU kernels are CUDA-only; macOS and non-CUDA hosts run multi-threaded CPU SIMD.
    hair_devices = {k: v for k, v in devices.items() if k == "cpu" or k.startswith("cuda")}
    if not hair_devices and "cpu" in devices:
        hair_devices = {"cpu": devices["cpu"]}
    rec_hair = next((k for k in hair_devices if k.startswith("cuda")), "cpu")
    ver = lib.cloth_version()
    tr = lib.cloth_trouble()
    return {
        "available": True,
        "hair_available": bool(hasattr(lib, "hair_new")),
        "version": ver.decode("utf-8", errors="replace") if ver else "",
        "devices": devices,
        "hair_devices": hair_devices,
        "recommended_device": rec,
        "recommended_hair_device": rec_hair,
        "has_gpu": bool(gpu_keys),
        "has_metal": has_metal,
        "has_cuda": has_cuda,
        "gpu_name": devices[gpu_keys[0]] if gpu_keys else "",
        "preparing": bool(lib.cloth_preparing()) if hasattr(lib, "cloth_preparing") else False,
        "cpu_cores": os.cpu_count() or 1,
        "trouble": tr.decode("utf-8", errors="replace") if tr else "",
        "library_path": lib_path,
    }


def cloth_gpu_unsupported_reason(fabrics=None, scene_kwargs=None, press=None):
    """Return a short reason if the scene uses Physika features not supported on GPU kernels (``device.inc:beyond``)."""
    scene_kwargs = scene_kwargs or {}
    rest = scene_kwargs.get("rest")
    tris = scene_kwargs.get("triangle")
    if rest is not None and len(rest) > (1 << 20):
        return "more than 1,048,576 points"
    if tris is not None and len(tris) > (1 << 24):
        return "more than 16,777,216 triangles"
    fab_list = [fabrics] if isinstance(fabrics, dict) else list(fabrics or ())
    if any(float(f.get("damping", 0.0) or 0.0) > 0.0 for f in fab_list):
        return "fabric internal viscosity (damping > 0)"
    blown = scene_kwargs.get("blown")
    if blown is not None:
        import numpy as np
        arr = np.asarray(blown, dtype=np.float64)
        if arr.size and np.any(arr != 1.0):
            return "partial-cloth pressure mask (blown)"
    if press is not None:
        p_list = [press] if isinstance(press, dict) else list(press)
        if any(abs(float(p.get("filling", 0.0) or 0.0)) > 1e-12 for p in p_list):
            return "weighted fluid filling (filling != 0)"
    return ""


def resolve_ipc_device(
    requested="AUTO",
    *,
    num_points=None,
    has_solid=False,
    metal_small_threshold=2000,
    gpu_unsupported_reason="",
):
    """Map an Angelo compute backend name to a supported IPC device with capability-aware routing.

    In ``AUTO`` mode on Apple Silicon Metal, very small cloth meshes (< ``metal_small_threshold`` points)
    route to multi-threaded CPU where dispatch latency is lower; volumetric Finite-Cell soft bodies
    generate thousands of internal cube nodes so their Metal threshold is much lower (128 surface points).
    When GPU-unsupported features (``beyond()``) are present, ``AUTO`` routes cleanly to CPU with an
    explicit reason while explicit ``METAL`` / ``CUDA`` requests fail fast with ``GPU_FEATURE_UNSUPPORTED``.
    """
    info = ipc_backend_info()
    if not info["available"]:
        raise IpcPhysicsError("Native Exact IPC solver is not available in bf_intern_angelo_deformable")
    devices = info["devices"]
    req = str(requested or "AUTO").strip().upper()
    if req in ("", "AUTO"):
        rec = info["recommended_device"] or "cpu"
        if rec != "cpu" and gpu_unsupported_reason:
            return "cpu", f"GPU_FEATURE_UNSUPPORTED: {gpu_unsupported_reason}; routed AUTO to multi-threaded CPU"
        eff_thresh = min(int(metal_small_threshold), 128) if has_solid else int(metal_small_threshold)
        if (
            rec.startswith("metal")
            and "cpu" in devices
            and num_points is not None
            and 0 < int(num_points) < eff_thresh
        ):
            return "cpu", f"SMALL_MESH_CPU_FASTPATH ({int(num_points)} < {eff_thresh} points)"
        return rec, ""
    if req == "CPU":
        return "cpu", ""
    if req == "METAL":
        for k in devices:
            if k.startswith("metal"):
                if gpu_unsupported_reason:
                    raise IpcPhysicsError(
                        f"GPU_FEATURE_UNSUPPORTED: Metal GPU does not support {gpu_unsupported_reason}; use AUTO or CPU"
                    )
                return k, ""
        return "cpu", "Metal GPU unavailable for Exact IPC; falling back to multi-threaded CPU"
    if req == "CUDA":
        for k in devices:
            if k.startswith("cuda"):
                if gpu_unsupported_reason:
                    raise IpcPhysicsError(
                        f"GPU_FEATURE_UNSUPPORTED: CUDA GPU does not support {gpu_unsupported_reason}; use AUTO or CPU"
                    )
                return k, ""
        return "cpu", info["trouble"] or "CUDA GPU unavailable for Exact IPC; falling back to multi-threaded CPU"
    req_low = req.lower()
    if req_low in devices:
        if req_low != "cpu" and gpu_unsupported_reason:
            raise IpcPhysicsError(
                f"GPU_FEATURE_UNSUPPORTED: {req_low} does not support {gpu_unsupported_reason}; use AUTO or CPU"
            )
        return req_low, ""
    # HIP/oneAPI/Accelerate/NumPy cleanly route to CPU.
    if req in ("HIP", "ONEAPI", "ACCELERATE", "NUMPY"):
        return "cpu", f"{req} backend not directly supported by Exact IPC; using multi-threaded CPU"
    return info["recommended_device"] or "cpu", f"Unknown device {requested!r}; using {info['recommended_device'] or 'cpu'}"


_SCENE_SCALAR_FIELDS = frozenset({"body_thickness", "body_number"})


def _build_scene_c(fabrics, scene_kwargs):
    import numpy as np

    fab_list = [fabrics] if isinstance(fabrics, dict) else list(fabrics or ())
    fab_arr = (ClothFabricC * len(fab_list))(*(ClothFabricC(**f) for f in fab_list))
    sc = ClothSceneC(size=C.sizeof(ClothSceneC), fabric=C.addressof(fab_arr) if fab_list else 0, fabrics=len(fab_list))
    keep = [fab_arr]
    sizes = {}
    solid_val = scene_kwargs.get("solid")
    n_solids = (1 if isinstance(solid_val, dict) else len(solid_val)) if solid_val else 0

    for key, val in scene_kwargs.items():
        if val is None:
            continue
        if key == "solid":
            sol_list = [val] if isinstance(val, dict) else list(val)
            sol_arr = (ClothSolidC * len(sol_list))(*(ClothSolidC(**s) for s in sol_list))
            keep.append(sol_arr)
            sc.solids = len(sol_list)
            sc.solid = C.addressof(sol_arr) if sol_list else 0
            continue
        if key in ("between", "away"):
            n_tot = len(fab_list) + n_solids
            arr = np.ascontiguousarray(val, dtype=np.float64)
            expected = (n_tot, n_tot if key == "between" else 2)
            if arr.shape != expected:
                raise ValueError(f"{key}: expected shape {expected}, got {arr.shape}")
            keep.append(arr)
            setattr(sc, key, arr.ctypes.data)
            continue
        if key not in _SCENE_ARRAY_FIELDS:
            if key not in _SCENE_SCALAR_FIELDS:
                raise ValueError(f"Unknown ClothSceneC field: {key!r}")
            setattr(sc, key, val)
            continue
        dtype_s, cols, count_field = _SCENE_ARRAY_FIELDS[key]
        arr = np.ascontiguousarray(val, dtype=dtype_s)
        if arr.size == 0:
            arr = arr.reshape(0, cols)
        else:
            arr = arr.reshape(-1, cols)
        if sizes.setdefault(count_field, len(arr)) != len(arr):
            raise ValueError(f"{key}: length {len(arr)} mismatches {count_field}={sizes[count_field]}")
        if len(arr):
            keep.append(arr)
            setattr(sc, key, arr.ctypes.data)

    for count_field, n in sizes.items():
        setattr(sc, count_field, int(n))
    return sc, sizes, keep


def ipc_detect_solid_interior(verts, tris):
    """Detect which faces enclose a real volumetric interior (even with open holes) via ``cloth_full``."""
    import numpy as np

    lib = _bind_ipc_library()
    if lib is None:
        raise IpcPhysicsError("Native Exact IPC library not loaded")
    v = np.ascontiguousarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
    if len(v) == 0 or len(t) == 0:
        return np.zeros(len(t), dtype=np.uint8), 0.0, 0
    full = np.zeros(len(t), dtype=np.uint8)
    vol = C.c_double(0.0)
    n_full = int(lib.cloth_full(len(v), v.ctypes.data, len(t), t.ctypes.data, full.ctypes.data, C.byref(vol)))
    if n_full < 0:
        raise IpcPhysicsError(_last_error(lib))
    return full, float(vol.value), n_full


def ipc_count_crossings(verts, tris, other_tris=None):
    """Count exact non-incident triangle-triangle intersections using Shewchuk exact predicates."""
    import numpy as np

    lib = _bind_ipc_library()
    if lib is None:
        raise IpcPhysicsError("Native Exact IPC library not loaded")
    v = np.ascontiguousarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
    if len(v) == 0 or len(t) == 0:
        return 0
    if other_tris is None:
        rc = int(lib.cloth_crossed(v.ctypes.data, len(v), t.ctypes.data, len(t), 0, 0))
    else:
        o = np.ascontiguousarray(other_tris, dtype=np.int32).reshape(-1, 3)
        rc = int(lib.cloth_crossed(v.ctypes.data, len(v), t.ctypes.data, len(t), o.ctypes.data, len(o)))
    if rc < 0:
        raise IpcPhysicsError(_last_error(lib))
    return rc


def ipc_recommended_subdivisions(rest_verts, tris, fabric):
    """Return recommended subdivision levels (0..3) so mesh faces resolve the fabric's real buckling folds."""
    lib = _bind_ipc_library()
    if lib is None:
        raise IpcPhysicsError("Native Exact IPC library not loaded")
    sc, _sizes, _keep = _build_scene_c(fabric, {"rest": rest_verts, "triangle": tris})
    rc = int(lib.cloth_cuts(C.byref(sc)))
    if rc < 0:
        raise IpcPhysicsError(_last_error(lib))
    return rc


class IpcClothSession:
    """Stateful Exact IPC Cloth, Volumetric Finite-Cell Soft-Body & Inflatable session."""

    def __init__(
        self,
        *,
        rest,
        triangle,
        fabric=None,
        solid=None,
        solid_of=None,
        device="AUTO",
        threads=0,
        steps=0,
        count_crossings=True,
        go_on=None,
        go_on_flag=None,
        **scene_kwargs,
    ):
        self._lib = None
        self._handle = None
        self._lock = threading.RLock()
        self._in_native = False
        lib = _bind_ipc_library()
        if lib is None:
            raise IpcPhysicsError("Native Exact IPC library not loaded")
        self._lib = lib
        self.device_requested = str(device or "AUTO")
        self._threads = int(threads)
        self._steps = int(steps)
        self._count_crossings = bool(count_crossings)
        self._fabric_arg = fabric

        kwargs = dict(scene_kwargs)
        kwargs["rest"] = rest
        kwargs["triangle"] = triangle
        if solid is not None:
            kwargs["solid"] = solid
            if solid_of is None and fabric is None and triangle is not None:
                import numpy as np
                solid_of = np.zeros(len(triangle), dtype=np.int32)
        if solid_of is not None:
            kwargs["solid_of"] = solid_of
        self._scene_kwargs = kwargs

        n_pts_hint = len(rest) if rest is not None else None
        unsup = cloth_gpu_unsupported_reason(fabric, kwargs)
        dev_name, self.fallback_reason = resolve_ipc_device(
            self.device_requested,
            num_points=n_pts_hint,
            has_solid=(solid is not None),
            gpu_unsupported_reason=unsup,
        )

        sc, sizes, _keep = _build_scene_c(fabric, kwargs)
        self.num_points = int(sizes.get("points", 0))
        self.num_triangles = int(sizes.get("triangles", 0))
        self.num_body_points = int(sizes.get("body_points", 0))
        self.num_fabrics = int(sc.fabrics)
        self.num_solids = int(sc.solids)

        self._go_on_flag = go_on_flag
        if go_on_flag is not None and hasattr(lib, "cloth_going"):
            # GIL-free C flag callback: cloth_going reads *(const int*)user == 1.
            self._go_on_cb = C.cast(lib.cloth_going, _GO_ON)
            go_user = C.addressof(go_on_flag)
        elif go_on is not None:
            self._go_on_cb = _GO_ON(lambda _u: 1 if bool(go_on()) else 0)
            go_user = None
        else:
            self._go_on_cb = _GO_ON()
            go_user = None
        self._go_user = go_user

        opts = ClothOptionsC(
            size=C.sizeof(ClothOptionsC),
            device=dev_name.encode("utf-8"),
            threads=self._threads,
            steps=self._steps,
            count=1 if self._count_crossings else 0,
            go_on=self._go_on_cb,
            user=go_user,
        )
        handle = lib.cloth_new(C.byref(sc), C.byref(opts))
        if not handle:
            msg = _last_error(lib)
            if msg == "stopped":
                raise IpcPhysicsStopped("Exact IPC initialization stopped")
            if dev_name != "cpu" and self.device_requested.strip().upper() in ("", "AUTO"):
                # Safe AUTO fallback to CPU when card initialization/capability fails.
                self.fallback_reason = f"GPU_INIT_FALLBACK ({dev_name}): {msg}; fell back to CPU"
                dev_name = "cpu"
                opts.device = b"cpu"
                handle = lib.cloth_new(C.byref(sc), C.byref(opts))
                if not handle:
                    msg2 = _last_error(lib)
                    if msg2 == "stopped":
                        raise IpcPhysicsStopped("Exact IPC initialization stopped")
                    raise IpcPhysicsError(msg2 or "cloth_new failed")
            else:
                raise IpcPhysicsError(msg or "cloth_new failed")
        self._handle = handle
        raw_dev = lib.cloth_device(handle)
        self.active_device = raw_dev.decode("utf-8", errors="replace") if raw_dev else dev_name

    def _fallback_to_cpu_mid_session(self, reason):
        """Re-create this session on CPU, preserving simulation state via ``cloth_save``/``cloth_load``."""
        blob = self.save_state()
        self.close()
        sc, _sizes, _keep = _build_scene_c(self._fabric_arg, self._scene_kwargs)
        opts = ClothOptionsC(
            size=C.sizeof(ClothOptionsC),
            device=b"cpu",
            threads=self._threads,
            steps=self._steps,
            count=1 if self._count_crossings else 0,
            go_on=self._go_on_cb,
            user=self._go_user,
        )
        handle = self._lib.cloth_new(C.byref(sc), C.byref(opts))
        if not handle:
            raise IpcPhysicsError(_last_error(self._lib) or "CPU fallback cloth_new failed")
        self._handle = handle
        self.load_state(blob)
        self.active_device = "cpu"
        self.fallback_reason = f"GPU_FEATURE_UNSUPPORTED: {reason}; switched to CPU"

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def __del__(self):
        self.close()

    def close(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:
            if getattr(self, "_in_native", False):
                return
            if self._handle and self._lib is not None:
                try:
                    self._lib.cloth_free(self._handle)
                finally:
                    self._handle = None

    def _require(self):
        if getattr(self, "_in_native", False):
            raise IpcPhysicsError("Reentrant IpcClothSession call from inside native callback is forbidden")
        if not self._handle:
            raise IpcPhysicsError("IpcClothSession has been closed")

    def step(
        self,
        *,
        seconds,
        target=None,
        body=None,
        gravity=(0.0, 0.0, -9.80665),
        wind=(0.0, 0.0, 0.0),
        air=1.225,
        press=None,
        pull=None,
        settle=None,
    ):
        import numpy as np

        with self._lock:
            self._require()
            mot = ClothMotionC(
                size=C.sizeof(ClothMotionC),
                seconds=float(seconds),
                gravity=(_d * 3)(float(gravity[0]), float(gravity[1]), float(gravity[2])),
                wind=(_d * 3)(float(wind[0]), float(wind[1]), float(wind[2])),
                air=float(air),
            )
            keep = []
            if target is not None:
                arr = np.ascontiguousarray(target, dtype=np.float64).reshape(self.num_points, 3)
                keep.append(arr)
                mot.target = arr.ctypes.data
            if body is not None and self.num_body_points > 0:
                arr = np.ascontiguousarray(body, dtype=np.float64).reshape(self.num_body_points, 3)
                keep.append(arr)
                mot.body = arr.ctypes.data
            if pull is not None:
                arr = np.ascontiguousarray(pull, dtype=np.float64).reshape(self.num_points, 3)
                keep.append(arr)
                mot.pull = arr.ctypes.data
            if settle is not None:
                arr = np.ascontiguousarray(settle, dtype=np.uint8).reshape(self.num_points)
                keep.append(arr)
                mot.settle = arr.ctypes.data
            if press is not None:
                p_list = [press] if isinstance(press, dict) else list(press)
                if p_list:
                    c_items = []
                    for item in p_list:
                        push_v = item.get("push", (0.0, 0.0, 0.0))
                        c_items.append(ClothPressC(
                            push=(_d * 3)(float(push_v[0]), float(push_v[1]), float(push_v[2])),
                            pressure=float(item.get("pressure", 0.0)),
                            gas=float(item.get("gas", 0.0)),
                            filling=float(item.get("filling", 0.0)),
                            more=float(item.get("more", 0.0)),
                        ))
                    p_arr = (ClothPressC * len(c_items))(*c_items)
                    keep.append(p_arr)
                    mot.press = C.addressof(p_arr)
                    mot.presses = len(c_items)

            if (
                self.active_device != "cpu"
                and self.device_requested.strip().upper() in ("", "AUTO")
                and press is not None
            ):
                unsup_p = cloth_gpu_unsupported_reason(press=press)
                if unsup_p:
                    self._fallback_to_cpu_mid_session(unsup_p)

            rep = ClothReportC(size=C.sizeof(ClothReportC))
            self._in_native = True
            try:
                rc = int(self._lib.cloth_step(self._handle, C.byref(mot), C.byref(rep)))
            finally:
                self._in_native = False
            if rc == 2:
                raise IpcPhysicsStopped("Exact IPC step cancelled")
            if rc != 0:
                err_msg = _last_error(self._lib) or f"cloth_step failed (rc={rc})"
                if (
                    self.active_device != "cpu"
                    and self.device_requested.strip().upper() in ("", "AUTO")
                    and "the card can't do this yet" in err_msg.lower()
                ):
                    self._fallback_to_cpu_mid_session(err_msg)
                    rep = ClothReportC(size=C.sizeof(ClothReportC))
                    self._in_native = True
                    try:
                        rc = int(self._lib.cloth_step(self._handle, C.byref(mot), C.byref(rep)))
                    finally:
                        self._in_native = False
                    if rc == 2:
                        raise IpcPhysicsStopped("Exact IPC step cancelled")
                    if rc != 0:
                        raise IpcPhysicsError(_last_error(self._lib) or f"cloth_step failed on CPU fallback (rc={rc})")
                else:
                    raise IpcPhysicsError(err_msg)
            return {
                "steps": int(rep.steps),
                "unsolved": int(rep.unsolved),
                "crossed": int(rep.crossed),
                "through": int(rep.through),
                "gap": float(rep.gap),
                "seconds": float(rep.seconds),
                "parted": int(rep.parted),
            }

    def read(self):
        import numpy as np

        with self._lock:
            self._require()
            pos = np.empty((self.num_points, 3), dtype=np.float64)
            vel = np.empty((self.num_points, 3), dtype=np.float64)
            self._lib.cloth_read(self._handle, pos.ctypes.data, vel.ctypes.data)
            return pos, vel

    def volume_ratio(self, solid_index=0):
        with self._lock:
            self._require()
            return float(self._lib.cloth_volume(self._handle, int(solid_index)))

    def tangled_triangles(self):
        """Return ``(count, mask)`` where ``mask`` marks cloth triangles tangled with the starting body."""
        import numpy as np

        with self._lock:
            self._require()
            mask = np.zeros(self.num_triangles, dtype=np.uint8)
            rc = int(self._lib.cloth_tangled(self._handle, mask.ctypes.data if len(mask) else None))
            if rc < 0:
                raise IpcPhysicsError(_last_error(self._lib))
            return rc, mask

    def tangled_count(self):
        """Return count of cloth triangles tangled with the starting body (convenience wrapper)."""
        return self.tangled_triangles()[0]

    def save_state(self):
        with self._lock:
            self._require()
            n = int(self._lib.cloth_save(self._handle, None, 0))
            if n <= 0:
                raise IpcPhysicsError(_last_error(self._lib) or "cloth_save returned 0")
            buf = C.create_string_buffer(n)
            got = int(self._lib.cloth_save(self._handle, buf, n))
            if got != n:
                raise IpcPhysicsError(_last_error(self._lib) or "cloth_save short write")
            return bytes(buf.raw)

    def load_state(self, state_bytes):
        with self._lock:
            self._require()
            raw = bytes(state_bytes)
            buf = C.create_string_buffer(raw, len(raw))
            rc = int(self._lib.cloth_load(self._handle, buf, len(raw)))
            if rc != 0:
                raise IpcPhysicsError(_last_error(self._lib) or f"cloth_load failed (rc={rc})")


class IpcHairSession:
    """Stateful direct banded O(N) Cosserat-rod hair & fur session backed by ``physika_hair.h``."""

    def __init__(
        self,
        *,
        first,
        point,
        fibre,
        body=None,
        body_triangle=None,
        thick=None,
        stands_for=None,
        stay=None,
        hold=0.65,
        gravity=(0.0, 0.0, -9.80665),
        gap=0.001,
        device="AUTO",
        threads=0,
        steps=0,
        tolerance=0.0,
        go_on=None,
    ):
        import numpy as np

        self._lib = None
        self._handle = None
        self._lock = threading.RLock()
        self._in_native = False
        lib = _bind_ipc_library()
        if lib is None or not hasattr(lib, "hair_new"):
            raise IpcPhysicsError("Native Exact IPC hair solver is not available")
        self._lib = lib
        dev_name, self.fallback_reason = resolve_ipc_device(device)
        # On Apple Silicon, hair_new currently runs on CPU SIMD (GPU kernels are CUDA-only); fall back cleanly.
        if dev_name.startswith("metal"):
            dev_name = "cpu"
            self.fallback_reason = "Cosserat hair solver runs on multi-threaded SIMD CPU on macOS"

        first_a = np.ascontiguousarray(first, dtype=np.int32).reshape(-1)
        point_a = np.ascontiguousarray(point, dtype=np.float64).reshape(-1, 3)
        self.num_hairs = int(len(first_a) - 1)
        self.num_points = int(len(point_a))
        self.num_body_points = 0
        keep = [first_a, point_a]

        sc = HairSceneC(
            size=C.sizeof(HairSceneC),
            hairs=self.num_hairs,
            points=self.num_points,
            first=first_a.ctypes.data,
            point=point_a.ctypes.data,
            fibre=HairFibreC(**fibre),
            hold=float(hold),
            gravity=(_d * 3)(float(gravity[0]), float(gravity[1]), float(gravity[2])),
            gap=float(gap),
        )
        if thick is not None:
            a = np.ascontiguousarray(thick, dtype=np.float64).reshape(self.num_points)
            keep.append(a)
            sc.thick = a.ctypes.data
        if stands_for is not None:
            a = np.ascontiguousarray(stands_for, dtype=np.float64).reshape(self.num_hairs)
            keep.append(a)
            sc.stands_for = a.ctypes.data
        if stay is not None:
            a = np.ascontiguousarray(stay, dtype=np.float64).reshape(self.num_points)
            keep.append(a)
            sc.stay = a.ctypes.data
        if body is not None and body_triangle is not None:
            bv = np.ascontiguousarray(body, dtype=np.float64).reshape(-1, 3)
            bt = np.ascontiguousarray(body_triangle, dtype=np.int32).reshape(-1, 3)
            if len(bv) > 0 and len(bt) > 0:
                keep.extend((bv, bt))
                self.num_body_points = len(bv)
                sc.body_points = len(bv)
                sc.body_triangles = len(bt)
                sc.body = bv.ctypes.data
                sc.body_triangle = bt.ctypes.data

        self._go_on_cb = _GO_ON(lambda _u: 1 if bool(go_on()) else 0) if go_on is not None else _GO_ON()
        opts = HairOptionsC(
            size=C.sizeof(HairOptionsC),
            device=dev_name.encode("utf-8"),
            threads=int(threads),
            steps=int(steps),
            tolerance=float(tolerance),
            go_on=self._go_on_cb,
            user=None,
        )
        handle = lib.hair_new(C.byref(sc), C.byref(opts))
        if not handle:
            msg = _last_error(lib)
            if msg == "stopped":
                raise IpcPhysicsStopped("Cosserat hair initialization stopped")
            raise IpcPhysicsError(msg or "hair_new failed")
        self._handle = handle
        raw_dev = lib.hair_device(handle)
        self.active_device = raw_dev.decode("utf-8", errors="replace") if raw_dev else dev_name

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def __del__(self):
        self.close()

    def close(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:
            if getattr(self, "_in_native", False):
                return
            if self._handle and self._lib is not None:
                try:
                    self._lib.hair_free(self._handle)
                finally:
                    self._handle = None

    def save_state(self):
        with self._lock:
            if not self._handle:
                raise IpcPhysicsError("IpcHairSession has been closed")
            n = int(self._lib.hair_save(self._handle, None, 0))
            if n <= 0:
                raise IpcPhysicsError(_last_error(self._lib) or "hair_save returned 0")
            buf = C.create_string_buffer(n)
            got = int(self._lib.hair_save(self._handle, buf, n))
            if got != n:
                raise IpcPhysicsError(_last_error(self._lib) or "hair_save short write")
            return bytes(buf.raw)

    def load_state(self, state_bytes):
        with self._lock:
            if not self._handle:
                raise IpcPhysicsError("IpcHairSession has been closed")
            raw = bytes(state_bytes)
            buf = C.create_string_buffer(raw, len(raw))
            rc = int(self._lib.hair_load(self._handle, buf, len(raw)))
            if rc != 0:
                raise IpcPhysicsError(_last_error(self._lib) or f"hair_load failed (rc={rc})")

    def step(
        self,
        *,
        seconds,
        root=None,
        turn=None,
        body=None,
        gravity=(0.0, 0.0, -9.80665),
        wind=(0.0, 0.0, 0.0),
        pull=None,
        breeze=None,
    ):
        import numpy as np

        with self._lock:
            if not self._handle:
                raise IpcPhysicsError("IpcHairSession has been closed")
            mot = HairMotionC(
                size=C.sizeof(HairMotionC),
                seconds=float(seconds),
                gravity=(_d * 3)(float(gravity[0]), float(gravity[1]), float(gravity[2])),
                wind=(_d * 3)(float(wind[0]), float(wind[1]), float(wind[2])),
            )
            keep = []
            for key, val, shape in (
                ("root", root, (self.num_hairs, 3)),
                ("turn", turn, (self.num_hairs, 4)),
                ("body", body, (self.num_body_points, 3)),
                ("pull", pull, (self.num_points, 3)),
                ("breeze", breeze, (self.num_points, 3)),
            ):
                if val is not None and shape[0] > 0:
                    arr = np.ascontiguousarray(val, dtype=np.float64).reshape(shape)
                    keep.append(arr)
                    setattr(mot, key, arr.ctypes.data)
            rep = HairReportC(size=C.sizeof(HairReportC))
            rc = int(self._lib.hair_step(self._handle, C.byref(mot), C.byref(rep)))
            if rc == 2:
                raise IpcPhysicsStopped("Cosserat hair step cancelled")
            if rc != 0:
                raise IpcPhysicsError(_last_error(self._lib) or f"hair_step failed (rc={rc})")
            return {
                "steps": int(rep.steps),
                "unsolved": int(rep.unsolved),
                "through": int(rep.through),
                "rounds": float(rep.rounds),
                "seconds": float(rep.seconds),
            }

    def read(self):
        import numpy as np

        with self._lock:
            if not self._handle:
                raise IpcPhysicsError("IpcHairSession has been closed")
            pos = np.empty((self.num_points, 3), dtype=np.float64)
            vel = np.empty((self.num_points, 3), dtype=np.float64)
            self._lib.hair_read(self._handle, pos.ctypes.data, vel.ctypes.data)
            return pos, vel
