# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes bridge for Angelo v4.1.0 Native Two-Way Coupled Airflow Solver.

Wraps ``angelo_airflow_*`` exported by ``bf_intern_angelo_gpu_sim`` across macOS
(Apple Metal + C++17 CPU), Windows (NVIDIA CUDA / AMD HIP / Intel oneAPI + CPU), and Linux
(NVIDIA CUDA / AMD HIP / Intel oneAPI + CPU). Refuses explicit unavailable GPU backend requests
honestly rather than silently falling back.
"""

import ctypes
import numpy as np

from ... import gpu_sim_native_bridge as _base

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)
_c_void_p = ctypes.c_void_p

BACKEND_CODES = dict(_base.BACKEND_CODES)
BACKEND_NAMES = dict(_base.BACKEND_NAMES)
NOZZLE_SHAPE_CODES = {"CONE": 0, "DISK": 1, "SLOT": 2, "MESH": 3}
VEL_SPACE_CODES = {"WORLD": 0, "LOCAL": 1}

AIRFLOW_ABI_VERSION = 1


class AirflowError(RuntimeError):
    """Typed native Coupled Airflow runtime error."""

    def __init__(self, message, *, code=-1):
        super().__init__(message)
        self.code = int(code)


class AirflowBackendUnavailableError(AirflowError):
    """Raised when an explicitly requested GPU backend is unavailable for Coupled Airflow."""


class _AirflowBackendCapsC(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("has_metal", ctypes.c_int32),
        ("has_cuda", ctypes.c_int32),
        ("has_hip", ctypes.c_int32),
        ("has_oneapi", ctypes.c_int32),
        ("recommended_backend", ctypes.c_int32),
        ("max_grid_axis", ctypes.c_int32),
        ("max_total_cells", ctypes.c_int32),
        ("supports_two_way", ctypes.c_int32),
        ("device_name", ctypes.c_char * 128),
    ]


class _AirflowDescC(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("nx", ctypes.c_int32),
        ("ny", ctypes.c_int32),
        ("nz", ctypes.c_int32),
        ("substeps", ctypes.c_int32),
        ("pressure_iters", ctypes.c_int32),
        ("use_bfecc", ctypes.c_int32),
        ("two_way", ctypes.c_int32),
        ("seed", ctypes.c_int32),
        ("dx", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("air_density", ctypes.c_float),
        ("ambient_wind", ctypes.c_float * 3),
        ("vorticity", ctypes.c_float),
        ("viscosity", ctypes.c_float),
        ("cloth_permeability", ctypes.c_float),
        ("cloth_drag_coeff", ctypes.c_float),
        ("hair_drag_coeff", ctypes.c_float),
        ("hair_sheltering", ctypes.c_float),
        ("max_accel_mps2", ctypes.c_float),
        ("cfl_target", ctypes.c_float),
        ("reserved", ctypes.c_int32 * 4),
    ]


class _AirflowNozzleC(ctypes.Structure):
    _fields_ = [
        ("shape", ctypes.c_int32),
        ("mesh_slot", ctypes.c_int32),
        ("velocity_space", ctypes.c_int32),
        ("active", ctypes.c_int32),
        ("xform_row_major", ctypes.c_float * 12),
        ("linear_vel_mps", ctypes.c_float * 3),
        ("velocity_mps", ctypes.c_float * 3),
        ("radius_m", ctypes.c_float),
        ("length_m", ctypes.c_float),
        ("slot_height_m", ctypes.c_float),
        ("spread_rad", ctypes.c_float),
        ("strength", ctypes.c_float),
        ("falloff", ctypes.c_float),
        ("inherit_motion", ctypes.c_int32),
        ("swirl_rad_s", ctypes.c_float),
        ("reserved", ctypes.c_int32),
    ]


class _AirflowStepParamsC(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("frame_dt", ctypes.c_float),
        ("sim_time", ctypes.c_float),
        ("ambient_wind", ctypes.c_float * 3),
        ("use_wind_override", ctypes.c_int32),
        ("air_density_override", ctypes.c_float),
        ("vorticity_override", ctypes.c_float),
        ("two_way_override", ctypes.c_int32),
        ("reserved", ctypes.c_int32 * 4),
    ]


class _AirflowStatsC(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("backend_used", ctypes.c_int32),
        ("active_cells", ctypes.c_int32),
        ("solid_cells", ctypes.c_int32),
        ("nozzle_cells", ctypes.c_int32),
        ("coupled_cloth_cells", ctypes.c_int32),
        ("coupled_strand_cells", ctypes.c_int32),
        ("substeps_run", ctypes.c_int32),
        ("converged", ctypes.c_int32),
        ("max_speed_mps", ctypes.c_float),
        ("mean_speed_mps", ctypes.c_float),
        ("max_div", ctypes.c_float),
        ("pressure_residual", ctypes.c_float),
        ("impulse_balance_rel", ctypes.c_float),
        ("momentum_fluid_delta", ctypes.c_float * 3),
        ("momentum_struct_delta", ctypes.c_float * 3),
        ("sim_ms", ctypes.c_float),
    ]


_BOUND_LIB_ID = None


def _get_lib():
    global _BOUND_LIB_ID
    lib = _base._load_library()
    if lib is None or not hasattr(lib, "angelo_airflow_create"):
        return None
    if _BOUND_LIB_ID == id(lib):
        return lib
    lib.angelo_airflow_backend_caps.argtypes = [ctypes.POINTER(_AirflowBackendCapsC)]
    lib.angelo_airflow_backend_caps.restype = ctypes.c_int32
    lib.angelo_airflow_create.argtypes = [ctypes.POINTER(_AirflowDescC), ctypes.c_int32]
    lib.angelo_airflow_create.restype = _c_void_p
    lib.angelo_airflow_destroy.argtypes = [_c_void_p]
    lib.angelo_airflow_destroy.restype = None
    lib.angelo_airflow_set_solid_mesh.argtypes = [_c_void_p, _c_f32_p, _c_f32_p, ctypes.c_int32, ctypes.c_float]
    lib.angelo_airflow_set_solid_mesh.restype = ctypes.c_int32
    lib.angelo_airflow_set_nozzle_mesh.argtypes = [_c_void_p, ctypes.c_int32, _c_f32_p, ctypes.c_int32]
    lib.angelo_airflow_set_nozzle_mesh.restype = ctypes.c_int32
    lib.angelo_airflow_snapshot.argtypes = [_c_void_p]
    lib.angelo_airflow_snapshot.restype = ctypes.c_int32
    lib.angelo_airflow_restore.argtypes = [_c_void_p]
    lib.angelo_airflow_restore.restype = ctypes.c_int32
    lib.angelo_airflow_step_coupled.argtypes = [
        _c_void_p, ctypes.POINTER(_AirflowStepParamsC), ctypes.POINTER(_AirflowNozzleC), ctypes.c_int32,
        _c_f32_p, _c_f32_p, _c_i32_p, _c_f32_p, ctypes.c_int32, ctypes.c_int32,
        _c_f32_p, _c_f32_p, _c_i32_p, _c_f32_p, _c_f32_p, ctypes.c_int32, ctypes.c_int32,
        _c_f32_p, _c_f32_p, _c_f32_p, ctypes.POINTER(_AirflowStatsC),
    ]
    lib.angelo_airflow_step_coupled.restype = ctypes.c_int32
    lib.angelo_airflow_read_field.argtypes = [_c_void_p, _c_f32_p, _c_f32_p, _c_u8_p]
    lib.angelo_airflow_read_field.restype = ctypes.c_int32
    lib.angelo_airflow_sample_points.argtypes = [_c_void_p, _c_f32_p, ctypes.c_int32, _c_f32_p, _c_f32_p]
    lib.angelo_airflow_sample_points.restype = ctypes.c_int32
    lib.angelo_airflow_trace_streamlines.argtypes = [
        _c_void_p, _c_f32_p, ctypes.c_int32, ctypes.c_int32, ctypes.c_float, _c_f32_p, _c_f32_p, _c_i32_p,
    ]
    lib.angelo_airflow_trace_streamlines.restype = ctypes.c_int32
    lib.angelo_airflow_advect_tracers.argtypes = [_c_void_p, _c_f32_p, _c_f32_p, ctypes.c_int32, ctypes.c_float]
    lib.angelo_airflow_advect_tracers.restype = ctypes.c_int32
    _BOUND_LIB_ID = id(lib)
    return lib


def airflow_backend_summary():
    """Return truthful live availability of Coupled Airflow backends across macOS/Windows/Linux."""
    lib = _get_lib()
    if lib is None:
        return {
            "available": False, "has_metal": False, "has_cuda": False, "has_hip": False, "has_oneapi": False,
            "recommended_backend": "UNAVAILABLE", "max_grid_axis": 0, "max_total_cells": 0,
            "supports_two_way": False, "device_name": "unavailable",
        }
    caps = _AirflowBackendCapsC()
    rc = int(lib.angelo_airflow_backend_caps(ctypes.byref(caps)))
    if rc != 0:
        return {
            "available": False, "has_metal": False, "has_cuda": False, "has_hip": False, "has_oneapi": False,
            "recommended_backend": "UNAVAILABLE", "max_grid_axis": 0, "max_total_cells": 0,
            "supports_two_way": False, "device_name": "error",
        }
    return {
        "available": True,
        "has_metal": bool(caps.has_metal),
        "has_cuda": bool(caps.has_cuda),
        "has_hip": bool(caps.has_hip),
        "has_oneapi": bool(caps.has_oneapi),
        "recommended_backend": BACKEND_NAMES.get(int(caps.recommended_backend), "CPU"),
        "max_grid_axis": int(caps.max_grid_axis),
        "max_total_cells": int(caps.max_total_cells),
        "supports_two_way": bool(caps.supports_two_way),
        "device_name": caps.device_name.decode("utf-8", errors="replace").strip() or "CPU",
    }


def _f32_ptr(arr): return _c_f32_p() if (arr is None or arr.size == 0) else arr.ctypes.data_as(_c_f32_p)
def _i32_ptr(arr): return _c_i32_p() if (arr is None or arr.size == 0) else arr.ctypes.data_as(_c_i32_p)

def _check_f32(arr, name, *, n=None, positive=False):
    if arr is None: return
    if n is not None and len(arr) != n: raise AirflowError(f"{name} length mismatch ({len(arr)} != {n})", code=-1)
    if not np.all(np.isfinite(arr)): raise AirflowError(f"Non-finite values in {name}", code=-1)
    if positive and not np.all(arr > 0.0): raise AirflowError(f"{name} must be strictly positive", code=-1)


class AirflowSession:
    """Stateful native Metal/CUDA/HIP/oneAPI/C++17 Two-Way Coupled Airflow session."""

    def __init__(
        self,
        *,
        nx, ny, nz, dx, domain_min,
        air_density=1.225, ambient_wind=(0.0, 0.0, 0.0), vorticity=0.35, viscosity=1.5e-5,
        cloth_permeability=0.05, cloth_drag_coeff=1.2, hair_drag_coeff=1.1, hair_sheltering=0.45,
        substeps=2, pressure_iters=28, use_bfecc=True, two_way=True, max_accel_mps2=250.0,
        backend="AUTO", seed=42,
    ):
        self._lib = _get_lib()
        self._handle = None
        if self._lib is None:
            raise AirflowBackendUnavailableError(
                "Native bf_intern_angelo_gpu_sim library with Coupled Airflow API is unavailable", code=-4,
            )
        req = str(backend or "AUTO").upper()
        if req not in BACKEND_CODES:
            raise AirflowError(f"Unknown airflow backend {backend!r}", code=-1)
        caps = airflow_backend_summary()
        if req == "METAL" and not caps["has_metal"]:
            raise AirflowBackendUnavailableError("Metal Coupled Airflow backend unavailable on this host", code=-4)
        if req == "CUDA" and not caps["has_cuda"]:
            raise AirflowBackendUnavailableError("CUDA Coupled Airflow backend unavailable on this host", code=-4)
        if req == "HIP" and not caps["has_hip"]:
            raise AirflowBackendUnavailableError("HIP Coupled Airflow backend unavailable on this host", code=-4)
        if req == "ONEAPI" and not caps["has_oneapi"]:
            raise AirflowBackendUnavailableError("Intel oneAPI Coupled Airflow backend unavailable; use AUTO or CPU", code=-4)

        self.nx, self.ny, self.nz = int(nx), int(ny), int(nz)
        self.dx = float(dx)
        self.domain_min = tuple(float(v) for v in domain_min)
        desc = _AirflowDescC()
        desc.struct_size = ctypes.sizeof(_AirflowDescC)
        desc.abi_version = AIRFLOW_ABI_VERSION
        desc.nx, desc.ny, desc.nz = self.nx, self.ny, self.nz
        desc.substeps = int(substeps)
        desc.pressure_iters = int(pressure_iters)
        desc.use_bfecc = 1 if use_bfecc else 0
        desc.two_way = 1 if two_way else 0
        desc.seed = int(seed)
        desc.dx = float(dx)
        for i in range(3):
            desc.domain_min[i] = float(domain_min[i])
            desc.ambient_wind[i] = float(ambient_wind[i])
        desc.air_density = float(air_density)
        desc.vorticity = float(vorticity)
        desc.viscosity = float(viscosity)
        desc.cloth_permeability = float(cloth_permeability)
        desc.cloth_drag_coeff = float(cloth_drag_coeff)
        desc.hair_drag_coeff = float(hair_drag_coeff)
        desc.hair_sheltering = float(hair_sheltering)
        desc.max_accel_mps2 = float(max_accel_mps2)
        desc.cfl_target = 0.75

        h = self._lib.angelo_airflow_create(ctypes.byref(desc), BACKEND_CODES[req])
        if not h:
            raise AirflowError(f"angelo_airflow_create failed for grid {nx}x{ny}x{nz} backend={req}", code=-5)
        self._handle = h

    def close(self):
        if self._handle and self._lib is not None:
            self._lib.angelo_airflow_destroy(self._handle)
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def set_solid_mesh(self, tris_xyz, vel_xyz=None, *, wall_thickness_m=0.0):
        if not self._handle:
            raise AirflowError("AirflowSession closed")
        wt = float(wall_thickness_m)
        if not np.isfinite(wt) or wt < 0.0:
            raise AirflowError(f"wall_thickness_m must be finite and >= 0 (got {wall_thickness_m!r})")
        if tris_xyz is None or len(tris_xyz) == 0:
            rc = self._lib.angelo_airflow_set_solid_mesh(self._handle, _c_f32_p(), _c_f32_p(), 0, wt)
        else:
            t_arr = np.ascontiguousarray(tris_xyz, dtype=np.float32).reshape(-1, 9)
            v_arr = np.ascontiguousarray(vel_xyz, dtype=np.float32).reshape(len(t_arr), 3) if vel_xyz is not None else None
            _check_f32(t_arr, "solid_tris")
            _check_f32(v_arr, "solid_vel", n=len(t_arr))
            rc = self._lib.angelo_airflow_set_solid_mesh(
                self._handle, _f32_ptr(t_arr), _f32_ptr(v_arr), int(len(t_arr)), wt,
            )
        if rc != 0: raise AirflowError(f"set_solid_mesh failed ({rc})", code=rc)

    def set_nozzle_mesh(self, slot, tris_xyz):
        if not self._handle: raise AirflowError("AirflowSession closed")
        t_arr = np.ascontiguousarray(tris_xyz, dtype=np.float32).reshape(-1, 9)
        _check_f32(t_arr, "nozzle_mesh_tris")
        rc = self._lib.angelo_airflow_set_nozzle_mesh(self._handle, int(slot), _f32_ptr(t_arr), int(len(t_arr)))
        if rc != 0: raise AirflowError(f"set_nozzle_mesh(slot={slot}) failed ({rc})", code=rc)

    def snapshot(self):
        rc = int(self._lib.angelo_airflow_snapshot(self._handle))
        if rc != 0:
            raise AirflowError(f"airflow snapshot failed ({rc})", code=rc)

    def restore(self):
        rc = int(self._lib.angelo_airflow_restore(self._handle))
        if rc != 0:
            raise AirflowError(f"airflow restore failed ({rc})", code=rc)

    def step_coupled(
        self,
        *,
        frame_dt,
        sim_time=0.0,
        nozzles=(),
        cloth_pos=None,
        cloth_vel=None,
        cloth_tris=None,
        cloth_vert_mass=None,
        strand_pos=None,
        strand_vel=None,
        strand_segs=None,
        strand_diam_m=None,
        strand_vert_mass=None,
        ambient_wind=None,
        air_density_override=None,
        vorticity_override=None,
        two_way_override=None,
    ):
        if not self._handle:
            raise AirflowError("AirflowSession closed")
        sp = _AirflowStepParamsC()
        sp.struct_size = ctypes.sizeof(_AirflowStepParamsC)
        sp.frame_dt = float(frame_dt)
        sp.sim_time = float(sim_time)
        if ambient_wind is not None:
            sp.use_wind_override = 1
            for i in range(3):
                sp.ambient_wind[i] = float(ambient_wind[i])
        sp.air_density_override = float(air_density_override) if air_density_override is not None else -1.0
        sp.vorticity_override = float(vorticity_override) if vorticity_override is not None else -1.0
        sp.two_way_override = -1 if two_way_override is None else (1 if two_way_override else 0)

        noz_arr = (_AirflowNozzleC * len(nozzles))() if nozzles else None
        for idx, nz in enumerate(nozzles):
            c = noz_arr[idx]
            c.shape = NOZZLE_SHAPE_CODES.get(str(nz.get("shape", "CONE")).upper(), 0)
            c.mesh_slot = int(nz.get("mesh_slot", -1))
            c.velocity_space = VEL_SPACE_CODES.get(str(nz.get("velocity_space", "LOCAL")).upper(), 1)
            c.active = 1 if nz.get("active", True) else 0
            xf = nz.get("xform_row_major") or (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
            for k in range(12):
                c.xform_row_major[k] = float(xf[k])
            lv = nz.get("linear_vel_mps") or (0.0, 0.0, 0.0)
            vm = nz.get("velocity_mps") or (0.0, 0.0, 8.0)
            for k in range(3):
                c.linear_vel_mps[k] = float(lv[k])
                c.velocity_mps[k] = float(vm[k])
            c.radius_m = float(nz.get("radius_m", 0.08))
            c.length_m = float(nz.get("length_m", 0.45))
            c.slot_height_m = float(nz.get("slot_height_m", 0.04))
            c.spread_rad = float(nz.get("spread_rad", 0.2))
            c.strength = float(nz.get("strength", 0.88))
            c.falloff = float(nz.get("falloff", 0.25))
            c.inherit_motion = 1 if nz.get("inherit_motion", False) else 0
            c.swirl_rad_s = float(nz.get("swirl_rad_s", 0.0))

        c_pos = np.ascontiguousarray(cloth_pos, dtype=np.float32).reshape(-1, 3) if cloth_pos is not None and len(cloth_pos) else None
        c_vel = np.ascontiguousarray(cloth_vel, dtype=np.float32).reshape(-1, 3) if cloth_vel is not None and len(cloth_vel) else None
        c_tri = np.ascontiguousarray(cloth_tris, dtype=np.int32).reshape(-1, 3) if cloth_tris is not None and len(cloth_tris) else None
        c_mass = np.ascontiguousarray(cloth_vert_mass, dtype=np.float32).reshape(-1) if cloth_vert_mass is not None and len(cloth_vert_mass) else None
        n_cv, n_ct = (int(len(c_pos)) if c_pos is not None else 0), (int(len(c_tri)) if c_tri is not None else 0)
        _check_f32(c_pos, "cloth_pos"); _check_f32(c_vel, "cloth_vel", n=n_cv); _check_f32(c_mass, "cloth_vert_mass", n=n_cv)
        out_cpull = np.zeros((n_cv, 3), dtype=np.float32) if n_cv > 0 else None

        s_pos = np.ascontiguousarray(strand_pos, dtype=np.float32).reshape(-1, 3) if strand_pos is not None and len(strand_pos) else None
        s_vel = np.ascontiguousarray(strand_vel, dtype=np.float32).reshape(-1, 3) if strand_vel is not None and len(strand_vel) else None
        s_seg = np.ascontiguousarray(strand_segs, dtype=np.int32).reshape(-1, 2) if strand_segs is not None and len(strand_segs) else None
        s_diam = np.ascontiguousarray(strand_diam_m, dtype=np.float32).reshape(-1) if strand_diam_m is not None and len(strand_diam_m) else None
        s_mass = np.ascontiguousarray(strand_vert_mass, dtype=np.float32).reshape(-1) if strand_vert_mass is not None and len(strand_vert_mass) else None
        n_sp, n_ss = (int(len(s_pos)) if s_pos is not None else 0), (int(len(s_seg)) if s_seg is not None else 0)
        _check_f32(s_pos, "strand_pos"); _check_f32(s_vel, "strand_vel", n=n_sp)
        _check_f32(s_diam, "strand_diam_m", n=n_sp, positive=True); _check_f32(s_mass, "strand_vert_mass", n=n_sp)
        out_spull = np.zeros((n_sp, 3), dtype=np.float32) if n_sp > 0 else None
        out_sbreeze = np.zeros((n_sp, 3), dtype=np.float32) if n_sp > 0 else None

        stats = _AirflowStatsC()
        rc = int(self._lib.angelo_airflow_step_coupled(
            self._handle, ctypes.byref(sp), noz_arr, int(len(nozzles)),
            _f32_ptr(c_pos), _f32_ptr(c_vel), _i32_ptr(c_tri), _f32_ptr(c_mass), n_cv, n_ct,
            _f32_ptr(s_pos), _f32_ptr(s_vel), _i32_ptr(s_seg), _f32_ptr(s_diam), _f32_ptr(s_mass), n_sp, n_ss,
            _f32_ptr(out_cpull), _f32_ptr(out_spull), _f32_ptr(out_sbreeze), ctypes.byref(stats),
        ))
        if rc != 0:
            raise AirflowError(f"angelo_airflow_step_coupled failed ({rc})", code=rc)
        return {
            "cloth_pull": out_cpull,
            "strand_pull": out_spull,
            "strand_breeze": out_sbreeze,
            "stats": {
                "backend_used": BACKEND_NAMES.get(int(stats.backend_used), "CPU"),
                "active_cells": int(stats.active_cells),
                "solid_cells": int(stats.solid_cells),
                "nozzle_cells": int(stats.nozzle_cells),
                "coupled_cloth_cells": int(stats.coupled_cloth_cells),
                "coupled_strand_cells": int(stats.coupled_strand_cells),
                "substeps_run": int(stats.substeps_run),
                "converged": bool(stats.converged),
                "max_speed_mps": float(stats.max_speed_mps),
                "mean_speed_mps": float(stats.mean_speed_mps),
                "max_div": float(stats.max_div),
                "pressure_residual": float(stats.pressure_residual),
                "impulse_balance_rel": float(stats.impulse_balance_rel),
                "momentum_fluid_delta": [float(stats.momentum_fluid_delta[i]) for i in range(3)],
                "momentum_struct_delta": [float(stats.momentum_struct_delta[i]) for i in range(3)],
                "sim_ms": float(stats.sim_ms),
            },
        }

    def read_field(self):
        vel = np.empty((self.nz, self.ny, self.nx, 3), dtype=np.float32)
        press = np.empty((self.nz, self.ny, self.nx), dtype=np.float32)
        solid = np.empty((self.nz, self.ny, self.nx), dtype=np.uint8)
        rc = int(self._lib.angelo_airflow_read_field(self._handle, vel.ctypes.data_as(_c_f32_p), press.ctypes.data_as(_c_f32_p), solid.ctypes.data_as(_c_u8_p)))
        if rc != 0: raise AirflowError(f"read_field failed ({rc})", code=rc)
        return vel, press, solid

    def sample_points(self, pts_xyz):
        pts = np.ascontiguousarray(pts_xyz, dtype=np.float32).reshape(-1, 3)
        _check_f32(pts, "sample_points")
        vel = np.empty((len(pts), 3), dtype=np.float32)
        press = np.empty(len(pts), dtype=np.float32)
        rc = int(self._lib.angelo_airflow_sample_points(self._handle, _f32_ptr(pts), int(len(pts)), _f32_ptr(vel), _f32_ptr(press)))
        if rc != 0: raise AirflowError(f"sample_points failed ({rc})", code=rc)
        return vel, press

    def trace_streamlines(self, seeds_xyz, *, max_steps=48, step_m=None):
        seeds = np.ascontiguousarray(seeds_xyz, dtype=np.float32).reshape(-1, 3)
        _check_f32(seeds, "streamline_seeds")
        n_s, ms = int(len(seeds)), max(2, int(max_steps))
        sm = float(step_m if step_m is not None else self.dx * 0.65)
        out_pts, out_spd, out_cnt = np.zeros((n_s, ms, 3), dtype=np.float32), np.zeros((n_s, ms), dtype=np.float32), np.zeros(n_s, dtype=np.int32)
        rc = int(self._lib.angelo_airflow_trace_streamlines(self._handle, _f32_ptr(seeds), n_s, ms, sm, _f32_ptr(out_pts), _f32_ptr(out_spd), _i32_ptr(out_cnt)))
        if rc != 0: raise AirflowError(f"trace_streamlines failed ({rc})", code=rc)
        return [(out_pts[i, :int(out_cnt[i])].copy(), out_spd[i, :int(out_cnt[i])].copy()) for i in range(n_s) if int(out_cnt[i]) >= 2]

    def advect_tracers(self, pts_xyz, *, dt):
        pts = np.ascontiguousarray(pts_xyz, dtype=np.float32).reshape(-1, 3).copy()
        _check_f32(pts, "tracer_pts")
        spd = np.zeros(len(pts), dtype=np.float32)
        rc = int(self._lib.angelo_airflow_advect_tracers(self._handle, _f32_ptr(pts), _f32_ptr(spd), int(len(pts)), float(dt)))
        if rc != 0: raise AirflowError(f"advect_tracers failed ({rc})", code=rc)
        return pts, spd
