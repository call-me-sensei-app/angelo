# SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes bridge for Angelo v4.1.0 Sparse 8x8x8-Tiled APIC Liquid & BFECC Steam.

Wraps the stateful C/GPU session API compiled inside ``bf_intern_angelo_gpu_sim`` across:
  - macOS: Apple Metal GPU + multi-threaded C++17 CPU
  - Windows: NVIDIA CUDA / AMD HIP / Intel oneAPI + multi-threaded C++17 CPU
  - Linux: NVIDIA CUDA / AMD HIP / Intel oneAPI + multi-threaded C++17 CPU
"""

import ctypes
import math
import numpy as np

from . import gpu_sim_native_bridge as _base

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)
_c_void_p = ctypes.c_void_p

BACKEND_CODES = dict(_base.BACKEND_CODES)
BACKEND_NAMES = dict(_base.BACKEND_NAMES)

EMITTER_MODES = {
    "BLOCK": 0,
    "POUR_STREAM": 1,
}

ADVECTION_MODES = {
    "SEMI_LAGRANGIAN": 0,
    "BFECC": 1,
}


ERROR_CODES = {
    0: "OK",
    -1: "INVALID_ARG",
    -2: "BUFFER_TOO_SMALL",
    -3: "TILE_CAPACITY_EXCEEDED",
    -4: "DOMAIN_LIMIT_EXCEEDED",
    -5: "BACKEND_UNAVAILABLE",
    -6: "DEVICE_FAILURE",
}

PRESSURE_SOLVER_NAMES = {
    0: "MGPCG",
    1: "PCG_RBGS",
    2: "RBGS",
}


class ApicFluidError(RuntimeError):
    """Typed native APIC / BFECC Steam runtime error."""

    def __init__(self, message, *, code=-1, details=None):
        super().__init__(message)
        self.code = int(code)
        self.details = dict(details or {})


class ApicTileCapacityError(ApicFluidError):
    """Raised when active 8x8x8 sparse tiles exceed configured max_tiles."""


class ApicDomainLimitError(ApicFluidError):
    """Raised when domain grid axis exceeds supported 512 cells per axis."""


class ApicBackendUnavailableError(ApicFluidError):
    """Raised when an explicitly requested GPU backend is unavailable for APIC/Steam."""


class _ApicBackendCapsC(ctypes.Structure):
    _fields_ = [
        ("has_apic_metal", ctypes.c_int32),
        ("has_apic_cuda", ctypes.c_int32),
        ("has_apic_hip", ctypes.c_int32),
        ("has_apic_oneapi", ctypes.c_int32),
        ("has_steam_metal", ctypes.c_int32),
        ("has_steam_cuda", ctypes.c_int32),
        ("has_steam_hip", ctypes.c_int32),
        ("has_steam_oneapi", ctypes.c_int32),
        ("recommended_apic_backend", ctypes.c_int32),
        ("recommended_steam_backend", ctypes.c_int32),
        ("max_particles", ctypes.c_int32),
        ("max_tiles", ctypes.c_int32),
        ("max_grid_axis", ctypes.c_int32),
        ("tile_size", ctypes.c_int32),
        ("device_name", ctypes.c_char * 128),
        ("apic_pressure_solver", ctypes.c_char * 32),
    ]


class _ApicFluidDescC(ctypes.Structure):
    _fields_ = [
        ("max_particles", ctypes.c_int32),
        ("max_tiles", ctypes.c_int32),
        ("particles_per_cell", ctypes.c_int32),
        ("mgpcg_max_iters", ctypes.c_int32),
        ("emitter_mode", ctypes.c_int32),
        ("sort_interval", ctypes.c_int32),
        ("retile_interval", ctypes.c_int32),
        ("seed", ctypes.c_int32),
        ("dx", ctypes.c_float),
        ("rest_density", ctypes.c_float),
        ("surface_tension", ctypes.c_float),
        ("kinematic_viscosity", ctypes.c_float),
        ("foam_viscosity", ctypes.c_float),
        ("foam_drag_linear", ctypes.c_float),
        ("foam_drag_quad", ctypes.c_float),
        ("foam_reach_m", ctypes.c_float),
        ("cfl", ctypes.c_float),
        ("capillary_cfl", ctypes.c_float),
        ("volume_correction", ctypes.c_float),
        ("mist_cull_thresh", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("domain_max", ctypes.c_float * 3),
        ("gravity", ctypes.c_float * 3),
        ("mgpcg_tol", ctypes.c_float),
        ("reserved", ctypes.c_int32 * 3),
    ]


class _ApicFrameParamsC(ctypes.Structure):
    _fields_ = [
        ("frame_dt", ctypes.c_float),
        ("sim_time", ctypes.c_float),
        ("max_substeps", ctypes.c_int32),
        ("emit_active", ctypes.c_int32),
        ("inflow_pos", ctypes.c_float * 3),
        ("inflow_radius_m", ctypes.c_float),
        ("inflow_vel", ctypes.c_float * 3),
        ("flow_rate_m3_s", ctypes.c_float),
        ("flutter_amp", ctypes.c_float),
        ("wander_amp_m", ctypes.c_float),
        ("container_accel", ctypes.c_float * 3),
        ("foam_ramp", ctypes.c_float),
        ("reserved", ctypes.c_int32 * 3),
    ]


class _ApicFrameStatsC(ctypes.Structure):
    _fields_ = [
        ("backend_used", ctypes.c_int32),
        ("particle_count", ctypes.c_int32),
        ("active_tiles", ctypes.c_int32),
        ("tiles_required", ctypes.c_int32),
        ("substeps_run", ctypes.c_int32),
        ("mgpcg_iters_avg", ctypes.c_int32),
        ("grid_dims", ctypes.c_int32 * 3),
        ("pool_valid", ctypes.c_int32),
        ("converged", ctypes.c_int32),
        ("collider_hits", ctypes.c_int32),
        ("pressure_solver", ctypes.c_int32),
        ("pool_level_z", ctypes.c_float),
        ("max_speed_m_s", ctypes.c_float),
        ("max_div", ctypes.c_float),
        ("sim_ms", ctypes.c_float),
    ]


class _ApicLatheRingC(ctypes.Structure):
    _fields_ = [
        ("r_inner_m", ctypes.c_float),
        ("r_outer_m", ctypes.c_float),
        ("z_m", ctypes.c_float),
        ("_pad", ctypes.c_float),
    ]


class _ApicMeshParamsC(ctypes.Structure):
    _fields_ = [
        ("iso_level", ctypes.c_float),
        ("pool_level_z", ctypes.c_float),
        ("stream_slim_radius_m", ctypes.c_float),
        ("stream_axis_xy", ctypes.c_float * 2),
        ("smooth_pool_iters", ctypes.c_int32),
        ("max_verts", ctypes.c_int32),
        ("max_tris", ctypes.c_int32),
    ]


class _SteamSimDescC(ctypes.Structure):
    _fields_ = [
        ("nx", ctypes.c_int32),
        ("ny", ctypes.c_int32),
        ("nz", ctypes.c_int32),
        ("substeps", ctypes.c_int32),
        ("pressure_iters", ctypes.c_int32),
        ("advection_mode", ctypes.c_int32),
        ("is_fire", ctypes.c_int32),
        ("seed", ctypes.c_int32),
        ("dx", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("buoyancy", ctypes.c_float),
        ("vorticity", ctypes.c_float),
        ("curl_strength", ctypes.c_float),
        ("cooling_rate", ctypes.c_float),
        ("density_decay", ctypes.c_float),
        ("fuel_rate", ctypes.c_float),
        ("ambient_drift", ctypes.c_float * 3),
        ("reserved", ctypes.c_int32 * 3),
    ]


class _SteamFrameParamsC(ctypes.Structure):
    _fields_ = [
        ("frame_dt", ctypes.c_float),
        ("sim_time", ctypes.c_float),
        ("emitter_kind", ctypes.c_int32),
        ("stream_active", ctypes.c_int32),
        ("emitter_pos", ctypes.c_float * 3),
        ("emitter_radius_m", ctypes.c_float),
        ("emit_density", ctypes.c_float),
        ("emit_temp", ctypes.c_float),
        ("stream_axis_xy", ctypes.c_float * 2),
        ("stream_radius_m", ctypes.c_float),
        ("stream_drag_vel_z", ctypes.c_float),
        ("liquid_level_z", ctypes.c_float),
        ("reserved", ctypes.c_int32 * 3),
    ]


_APIC_PROTOS_DONE = False


def _ensure_apic_lib():
    global _APIC_PROTOS_DONE
    lib = _base._load_library()
    if lib is None:
        return None
    if not hasattr(lib, "angelo_apic_create") or not hasattr(lib, "angelo_steam_create"):
        return None
    if not _APIC_PROTOS_DONE:
        if hasattr(lib, "angelo_apic_backend_caps"):
            lib.angelo_apic_backend_caps.argtypes = [ctypes.POINTER(_ApicBackendCapsC)]
            lib.angelo_apic_backend_caps.restype = ctypes.c_int32
        lib.angelo_apic_create.argtypes = [ctypes.POINTER(_ApicFluidDescC), ctypes.c_int32]
        lib.angelo_apic_create.restype = _c_void_p
        lib.angelo_apic_destroy.argtypes = [_c_void_p]
        lib.angelo_apic_destroy.restype = None
        lib.angelo_apic_voxelize_colliders.argtypes = [_c_void_p, _c_f32_p, ctypes.c_int32, ctypes.c_float]
        lib.angelo_apic_voxelize_colliders.restype = ctypes.c_int32
        lib.angelo_apic_set_lathe_container.argtypes = [
            _c_void_p, ctypes.c_float * 2, ctypes.POINTER(_ApicLatheRingC), ctypes.c_int32, ctypes.c_float,
        ]
        lib.angelo_apic_set_lathe_container.restype = ctypes.c_int32
        lib.angelo_apic_seed_particles.argtypes = [_c_void_p, _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_int32]
        lib.angelo_apic_seed_particles.restype = ctypes.c_int32
        lib.angelo_apic_step_frame.argtypes = [
            _c_void_p, ctypes.POINTER(_ApicFrameParamsC), ctypes.POINTER(_ApicFrameStatsC),
        ]
        lib.angelo_apic_step_frame.restype = ctypes.c_int32
        lib.angelo_apic_extract_surface_mesh.argtypes = [
            _c_void_p, ctypes.POINTER(_ApicMeshParamsC),
            _c_f32_p, _c_i32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p, _c_i32_p,
        ]
        lib.angelo_apic_extract_surface_mesh.restype = ctypes.c_int32
        lib.angelo_apic_read_particles.argtypes = [
            _c_void_p, ctypes.c_int32, _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p,
        ]
        lib.angelo_apic_read_particles.restype = ctypes.c_int32

        lib.angelo_steam_create.argtypes = [ctypes.POINTER(_SteamSimDescC), ctypes.c_int32]
        lib.angelo_steam_create.restype = _c_void_p
        lib.angelo_steam_destroy.argtypes = [_c_void_p]
        lib.angelo_steam_destroy.restype = None
        lib.angelo_steam_set_solid_mask.argtypes = [_c_void_p, _c_u8_p, ctypes.c_int32]
        lib.angelo_steam_set_solid_mask.restype = ctypes.c_int32
        lib.angelo_steam_step_frame.argtypes = [
            _c_void_p, ctypes.POINTER(_SteamFrameParamsC),
            _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p,
        ]
        lib.angelo_steam_step_frame.restype = ctypes.c_int32
        _APIC_PROTOS_DONE = True
    return lib


def apic_native_available():
    """Return True when compiled Sparse-Tiled APIC & BFECC Steam symbols are loaded."""
    return _ensure_apic_lib() is not None


def _probe_module_available(mod_name):
    try:
        __import__(mod_name)
        return True
    except Exception:
        return False


def apic_backend_summary():
    """Truthful per-solver capability summary for system_readiness and INSPECT_APIC."""
    lib = _ensure_apic_lib()
    avail = lib is not None
    usd_ok = _probe_module_available("pxr")
    vdb_ok = _probe_module_available("openvdb")

    caps = _ApicBackendCapsC()
    has_caps = False
    if avail and hasattr(lib, "angelo_apic_backend_caps"):
        try:
            has_caps = int(lib.angelo_apic_backend_caps(ctypes.byref(caps))) == 0
        except Exception:
            has_caps = False

    if has_caps:
        apic_metal = bool(caps.has_apic_metal)
        apic_cuda = bool(caps.has_apic_cuda)
        apic_hip = bool(caps.has_apic_hip)
        apic_oneapi = bool(caps.has_apic_oneapi)
        steam_metal = bool(caps.has_steam_metal)
        steam_cuda = bool(caps.has_steam_cuda)
        steam_hip = bool(caps.has_steam_hip)
        steam_oneapi = bool(caps.has_steam_oneapi)
        rec_apic = BACKEND_NAMES.get(int(caps.recommended_apic_backend), "CPU")
        rec_steam = BACKEND_NAMES.get(int(caps.recommended_steam_backend), "CPU")
        dev_name = caps.device_name.decode("utf-8", errors="ignore").strip()
        psolver = caps.apic_pressure_solver.decode("utf-8", errors="ignore").strip() or "MGPCG"
        max_p = int(caps.max_particles or 5000000)
        max_t = int(caps.max_tiles or 32768)
        max_axis = int(caps.max_grid_axis or 512)
        tile_sz = int(caps.tile_size or 8)
    else:
        info = _base.gpu_sim_backend_info() or {}
        apic_metal = bool(info.get("has_metal"))
        apic_cuda = bool(info.get("has_cuda"))
        apic_hip = bool(info.get("has_hip"))
        apic_oneapi = False
        steam_metal, steam_cuda, steam_hip, steam_oneapi = apic_metal, apic_cuda, apic_hip, False
        rec_apic = "METAL" if apic_metal else ("CUDA" if apic_cuda else ("HIP" if apic_hip else ("CPU" if avail else "NUMPY")))
        rec_steam = rec_apic
        dev_name = str(info.get("device_name") or "")
        psolver = "PCG_RBGS" if rec_apic in {"METAL", "CUDA", "HIP"} else "MGPCG"
        max_p, max_t, max_axis, tile_sz = 5000000, 32768, 512, 8

    apic_backends = [
        name for name, ok in (
            ("METAL", apic_metal),
            ("CUDA", apic_cuda),
            ("HIP", apic_hip),
            ("ONEAPI", apic_oneapi),
            ("CPU", avail),
        ) if ok
    ]
    steam_backends = [
        name for name, ok in (
            ("METAL", steam_metal),
            ("CUDA", steam_cuda),
            ("HIP", steam_hip),
            ("ONEAPI", steam_oneapi),
            ("CPU", avail),
        ) if ok
    ]
    return {
        "available": avail,
        "recommended_backend": rec_apic,
        "recommended_steam_backend": rec_steam,
        "apic_backends": apic_backends,
        "steam_backends": steam_backends,
        "device_name": dev_name,
        "pressure_solver": psolver,
        "has_metal": apic_metal,
        "has_cuda": apic_cuda,
        "has_hip": apic_hip,
        "has_oneapi": apic_oneapi,
        "has_apic_metal": apic_metal,
        "has_apic_cuda": apic_cuda,
        "has_apic_hip": apic_hip,
        "has_apic_oneapi": apic_oneapi,
        "has_steam_metal": steam_metal,
        "has_steam_cuda": steam_cuda,
        "has_steam_hip": steam_hip,
        "has_steam_oneapi": steam_oneapi,
        "usd_export_available": usd_ok,
        "openvdb_available": vdb_ok,
        "max_particles": max_p,
        "tile_size": tile_sz,
        "max_tiles": max_t,
        "max_grid_axis": max_axis,
        "supports_surface_tension": True,
        "supports_pour_stream": True,
        "supports_bfecc_steam": True,
        "supports_usd_cache": usd_ok,
        "recommended_tiers": {
            "DRAFT": {"particles": 32000, "frames": 24, "note": "Fast layout check"},
            "PREVIEW": {"particles": 120000, "frames": 48, "note": "Lookdev & timing"},
            "FINAL": {"particles": 450000, "frames": 120, "note": "Production shot"},
            "HERO": {"particles": 2400000, "frames": 240, "note": "Close-up macro GPU"},
        },
    }


class ApicFluidSession:
    """Stateful cross-platform Sparse 8x8x8-Tiled APIC GPU/CPU session."""

    def __init__(
        self,
        *,
        domain_min=(-0.05, -0.05, 0.0),
        domain_max=(0.05, 0.05, 0.16),
        dx=0.002,
        max_particles=262144,
        max_tiles=6500,
        particles_per_cell=8,
        mgpcg_max_iters=24,
        emitter_mode="POUR_STREAM",
        rest_density=1000.0,
        surface_tension=0.046,
        kinematic_viscosity=6.0e-6,
        foam_viscosity=5.5e-5,
        foam_drag_linear=25.0,
        foam_drag_quad=300.0,
        foam_reach_m=0.003,
        cfl=1.4,
        capillary_cfl=1.3,
        volume_correction=0.03,
        mist_cull_thresh=0.05,
        gravity=(0.0, 0.0, -9.81),
        sort_interval=18,
        retile_interval=3,
        seed=41,
        backend="AUTO",
    ):
        self._lib = _ensure_apic_lib()
        self._handle = None
        self.max_particles = int(max(16, min(5000000, max_particles)))
        self.max_tiles = int(max(64, min(32768, max_tiles)))
        self.dx = float(dx)
        self.domain_min = tuple(float(v) for v in domain_min)
        self.domain_max = tuple(float(v) for v in domain_max)
        if self._lib is None:
            raise ApicBackendUnavailableError(
                "Native bf_intern_angelo_gpu_sim APIC symbols unavailable",
                code=-5,
            )
        spans = [self.domain_max[i] - self.domain_min[i] for i in range(3)]
        if any((not math.isfinite(s)) or s <= 0.0 for s in spans) or (not math.isfinite(self.dx)) or self.dx <= 0.0:
            raise ApicFluidError(f"Invalid domain_bounds {self.domain_min}..{self.domain_max} or dx={self.dx}", code=-1)
        req_axes = [int(math.ceil(s / self.dx)) for s in spans]
        if max(req_axes) > 512:
            min_dx = max(spans) / 512.0
            raise ApicDomainLimitError(
                f"Domain {req_axes} exceeds 512 cells/axis limit at cell_size_m={self.dx:.5g} m. "
                f"Increase cell_size_m >= {min_dx:.5g} m or shrink domain_bounds.",
                code=-4,
                details={"required_axes": req_axes, "min_cell_size_m": min_dx},
            )
        req_backend = str(backend or "AUTO").upper()
        if req_backend not in BACKEND_CODES:
            raise ApicFluidError(f"Unknown backend '{req_backend}'. Supported: {sorted(BACKEND_CODES.keys())}", code=-1)
        if req_backend not in {"AUTO", "CPU"}:
            caps = apic_backend_summary()
            if req_backend not in caps.get("apic_backends", []):
                raise ApicBackendUnavailableError(
                    f"APIC backend '{req_backend}' is not available on this host. "
                    f"Available APIC backends: {caps.get('apic_backends', ['CPU'])} (use backend='AUTO' or 'CPU').",
                    code=-5,
                    details={"requested_backend": req_backend, "available_backends": caps.get("apic_backends", [])},
                )
        desc = _ApicFluidDescC(
            max_particles=self.max_particles,
            max_tiles=self.max_tiles,
            particles_per_cell=int(max(1, min(16, particles_per_cell))),
            mgpcg_max_iters=int(max(4, min(100, mgpcg_max_iters))),
            emitter_mode=EMITTER_MODES.get(str(emitter_mode).upper(), 0),
            sort_interval=int(max(0, min(64, sort_interval))),
            retile_interval=int(max(1, min(16, retile_interval))),
            seed=int(seed),
            dx=float(dx),
            rest_density=float(rest_density),
            surface_tension=float(max(0.0, surface_tension)),
            kinematic_viscosity=float(max(0.0, kinematic_viscosity)),
            foam_viscosity=float(max(0.0, foam_viscosity)),
            foam_drag_linear=float(max(0.0, foam_drag_linear)),
            foam_drag_quad=float(max(0.0, foam_drag_quad)),
            foam_reach_m=float(max(0.0, foam_reach_m)),
            cfl=float(cfl),
            capillary_cfl=float(capillary_cfl),
            volume_correction=float(volume_correction),
            mist_cull_thresh=float(mist_cull_thresh),
            domain_min=(ctypes.c_float * 3)(*self.domain_min),
            domain_max=(ctypes.c_float * 3)(*self.domain_max),
            gravity=(ctypes.c_float * 3)(*(float(v) for v in gravity)),
            mgpcg_tol=1e-4,
            reserved=(ctypes.c_int32 * 3)(0, 0, 0),
        )
        bcode = BACKEND_CODES.get(req_backend, 0)
        self._handle = self._lib.angelo_apic_create(ctypes.byref(desc), bcode)
        if not self._handle:
            raise ApicFluidError(
                f"angelo_apic_create failed for backend={req_backend}, dx={self.dx}, bounds={self.domain_min}..{self.domain_max}",
                code=-6,
            )

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        if self._handle and self._lib is not None:
            self._lib.angelo_apic_destroy(self._handle)
            self._handle = None

    def voxelize_colliders(self, tris_f32, wall_thickness_m=None):
        arr = np.ascontiguousarray(tris_f32, dtype=np.float32).reshape((-1, 9))
        if arr.shape[0] <= 0:
            return 0
        thick = float(wall_thickness_m) if wall_thickness_m is not None else self.dx * 1.25
        rc = self._lib.angelo_apic_voxelize_colliders(
            self._handle, arr.ctypes.data_as(_c_f32_p), int(arr.shape[0]), thick,
        )
        if rc < 0:
            raise RuntimeError(f"angelo_apic_voxelize_colliders failed (rc={rc})")
        return rc

    def set_lathe_container(self, rings, center_xy=(0.0, 0.0), floor_z_m=None):
        """Upload an analytic revolved vessel profile: rings = [(r_inner_m, r_outer_m, z_m), ...]."""
        if len(rings) < 2:
            raise ValueError("Lathe container requires at least 2 profile rings")
        c_rings = (_ApicLatheRingC * len(rings))()
        for idx, (ri, ro, zm) in enumerate(rings):
            c_rings[idx] = _ApicLatheRingC(float(ri), float(ro), float(zm), 0.0)
        c_xy = (ctypes.c_float * 2)(float(center_xy[0]), float(center_xy[1]))
        fz = float(rings[0][2]) if floor_z_m is None else float(floor_z_m)
        rc = self._lib.angelo_apic_set_lathe_container(self._handle, c_xy, c_rings, len(rings), fz)
        if rc < 0:
            raise RuntimeError(f"angelo_apic_set_lathe_container failed (rc={rc})")
        return rc

    def seed_particles(self, pos_xyz, vel_xyz=None, birth_time=None):
        pos_c = np.ascontiguousarray(pos_xyz, dtype=np.float32).reshape((-1, 3))
        n = int(pos_c.shape[0])
        vel_c = np.ascontiguousarray(vel_xyz, dtype=np.float32).reshape((n, 3)) if vel_xyz is not None else None
        age_c = np.ascontiguousarray(birth_time, dtype=np.float32).reshape((n,)) if birth_time is not None else None
        rc = self._lib.angelo_apic_seed_particles(
            self._handle,
            pos_c.ctypes.data_as(_c_f32_p),
            vel_c.ctypes.data_as(_c_f32_p) if vel_c is not None else _c_f32_p(),
            age_c.ctypes.data_as(_c_f32_p) if age_c is not None else _c_f32_p(),
            n,
        )
        if rc < 0:
            raise RuntimeError(f"angelo_apic_seed_particles failed (rc={rc})")
        return n

    def step_frame(
        self,
        *,
        frame_dt=1.0 / 24.0,
        sim_time=0.0,
        max_substeps=64,
        emit_active=True,
        inflow_pos=(0.0, 0.0, 0.14),
        inflow_radius_m=0.0023,
        inflow_vel=(0.0, 0.0, -0.35),
        flow_rate_m3_s=3.2e-6,
        flutter_amp=0.06,
        wander_amp_m=0.0005,
        container_accel=(0.0, 0.0, 0.0),
        foam_ramp=1.0,
    ):
        fp = _ApicFrameParamsC(
            frame_dt=float(frame_dt),
            sim_time=float(sim_time),
            max_substeps=int(max(1, min(256, max_substeps))),
            emit_active=1 if emit_active else 0,
            inflow_pos=(ctypes.c_float * 3)(*(float(v) for v in inflow_pos)),
            inflow_radius_m=float(inflow_radius_m),
            inflow_vel=(ctypes.c_float * 3)(*(float(v) for v in inflow_vel)),
            flow_rate_m3_s=float(flow_rate_m3_s),
            flutter_amp=float(flutter_amp),
            wander_amp_m=float(wander_amp_m),
            container_accel=(ctypes.c_float * 3)(*(float(v) for v in container_accel)),
            foam_ramp=float(foam_ramp),
            reserved=(ctypes.c_int32 * 3)(0, 0, 0),
        )
        st = _ApicFrameStatsC()
        rc = self._lib.angelo_apic_step_frame(self._handle, ctypes.byref(fp), ctypes.byref(st))
        if rc == -3:
            raise ApicTileCapacityError(
                f"Sparse tile capacity exceeded: fluid requires {int(st.tiles_required)} tiles "
                f"but max_tiles={self.max_tiles}. Increase cell_size_m, raise max_tiles, or shrink domain_bounds.",
                code=-3,
                details={
                    "tiles_required": int(st.tiles_required),
                    "active_tiles": int(st.active_tiles),
                    "max_tiles": self.max_tiles,
                },
            )
        if rc <= 0:
            raise ApicFluidError(
                f"angelo_apic_step_frame failed (rc={rc}, {ERROR_CODES.get(int(rc), 'ERROR')})",
                code=int(rc),
            )
        return {
            "backend": BACKEND_NAMES.get(int(st.backend_used), "CPU"),
            "particle_count": int(st.particle_count),
            "active_tiles": int(st.active_tiles),
            "tiles_required": int(st.tiles_required),
            "substeps_run": int(st.substeps_run),
            "mgpcg_iters_avg": int(st.mgpcg_iters_avg),
            "grid_dims": [int(st.grid_dims[0]), int(st.grid_dims[1]), int(st.grid_dims[2])],
            "pool_valid": bool(st.pool_valid),
            "converged": bool(st.converged),
            "collider_hits": int(st.collider_hits),
            "pressure_solver": PRESSURE_SOLVER_NAMES.get(int(st.pressure_solver), "MGPCG"),
            "pool_level_z": float(st.pool_level_z),
            "max_speed_m_s": float(st.max_speed_m_s),
            "max_div": float(st.max_div),
            "sim_ms": round(float(st.sim_ms), 2),
        }

    def extract_surface_mesh(
        self,
        *,
        iso_level=0.5,
        pool_level_z=-1e6,
        stream_slim_radius_m=0.0,
        stream_axis_xy=(0.0, 0.0),
        smooth_pool_iters=2,
        max_verts=600000,
        max_tris=1200000,
    ):
        mv = int(max(16, max_verts))
        mt = int(max(16, max_tris))
        hard_v_cap, hard_t_cap = 2500000, 5000000
        for attempt in range(2):
            verts = np.empty((mv, 3), dtype=np.float32)
            tris = np.empty((mt, 3), dtype=np.int32)
            vel = np.empty((mv, 3), dtype=np.float32)
            age = np.empty((mv,), dtype=np.float32)
            pool = np.empty((mv,), dtype=np.float32)
            pour = np.empty((mv,), dtype=np.float32)
            nv = ctypes.c_int32(0)
            nt = ctypes.c_int32(0)
            mp = _ApicMeshParamsC(
                iso_level=float(iso_level),
                pool_level_z=float(pool_level_z),
                stream_slim_radius_m=float(stream_slim_radius_m),
                stream_axis_xy=(ctypes.c_float * 2)(float(stream_axis_xy[0]), float(stream_axis_xy[1])),
                smooth_pool_iters=int(max(0, min(4, smooth_pool_iters))),
                max_verts=mv,
                max_tris=mt,
            )
            rc = self._lib.angelo_apic_extract_surface_mesh(
                self._handle, ctypes.byref(mp),
                verts.ctypes.data_as(_c_f32_p), tris.ctypes.data_as(_c_i32_p),
                vel.ctypes.data_as(_c_f32_p), age.ctypes.data_as(_c_f32_p),
                pool.ctypes.data_as(_c_f32_p), pour.ctypes.data_as(_c_f32_p),
                ctypes.byref(nv), ctypes.byref(nt),
            )
            if rc == -2 and attempt == 0:
                req_v = int(nv.value)
                req_t = int(nt.value)
                next_mv = min(hard_v_cap, max(mv * 2, req_v + 4096))
                next_mt = min(hard_t_cap, max(mt * 2, req_t + 8192))
                if next_mv > mv or next_mt > mt:
                    mv, mt = next_mv, next_mt
                    continue
            if rc < 0:
                raise ApicFluidError(
                    f"angelo_apic_extract_surface_mesh failed (rc={rc}, need_verts={int(nv.value)}, need_tris={int(nt.value)})",
                    code=int(rc),
                    details={"required_verts": int(nv.value), "required_tris": int(nt.value)},
                )
            n_v = max(0, min(mv, int(nv.value)))
            n_t = max(0, min(mt, int(nt.value)))
            return {
                "verts": verts[:n_v].copy(),
                "tris": tris[:n_t].copy(),
                "vel": vel[:n_v].copy(),
                "age": age[:n_v].copy(),
                "pool": pool[:n_v].copy(),
                "pour": pour[:n_v].copy(),
            }
        raise ApicFluidError("angelo_apic_extract_surface_mesh exceeded maximum retry cap", code=-2)

    def read_particles(self, max_out=None):
        cap = int(self.max_particles if max_out is None else min(self.max_particles, max_out))
        pos = np.empty((cap, 3), dtype=np.float32)
        vel = np.empty((cap, 3), dtype=np.float32)
        age = np.empty((cap,), dtype=np.float32)
        cnt = ctypes.c_int32(0)
        rc = self._lib.angelo_apic_read_particles(
            self._handle, cap,
            pos.ctypes.data_as(_c_f32_p), vel.ctypes.data_as(_c_f32_p), age.ctypes.data_as(_c_f32_p),
            ctypes.byref(cnt),
        )
        if rc < 0:
            raise RuntimeError(f"angelo_apic_read_particles failed (rc={rc})")
        n = max(0, min(cap, int(cnt.value)))
        return pos[:n].copy(), vel[:n].copy(), age[:n].copy()


class SteamSimSession:
    """Stateful cross-platform BFECC/MacCormack Steam & Smoke GPU/CPU session."""

    def __init__(
        self,
        *,
        grid_dims=(48, 48, 64),
        dx=0.0025,
        domain_min=(-0.06, -0.06, 0.0),
        substeps=3,
        pressure_iters=20,
        advection_mode="BFECC",
        is_fire=False,
        buoyancy=3.2,
        vorticity=2.0,
        curl_strength=0.45,
        cooling_rate=0.35,
        density_decay=0.18,
        fuel_rate=1.5,
        ambient_drift=(0.02, 0.0, 0.01),
        seed=41,
        backend="AUTO",
    ):
        self._lib = _ensure_apic_lib()
        self._handle = None
        self.nx = int(max(8, min(192, grid_dims[0])))
        self.ny = int(max(8, min(192, grid_dims[1])))
        self.nz = int(max(8, min(224, grid_dims[2])))
        if self._lib is None:
            raise ApicBackendUnavailableError(
                "Native bf_intern_angelo_gpu_sim Steam symbols unavailable",
                code=-5,
            )
        req_backend = str(backend or "AUTO").upper()
        if req_backend not in BACKEND_CODES:
            raise ApicFluidError(f"Unknown backend '{req_backend}'. Supported: {sorted(BACKEND_CODES.keys())}", code=-1)
        if req_backend not in {"AUTO", "CPU"}:
            caps = apic_backend_summary()
            if req_backend not in caps.get("steam_backends", []):
                raise ApicBackendUnavailableError(
                    f"Steam backend '{req_backend}' is not available on this host. "
                    f"Available Steam backends: {caps.get('steam_backends', ['CPU'])} (use backend='AUTO' or 'CPU').",
                    code=-5,
                    details={"requested_backend": req_backend, "available_backends": caps.get("steam_backends", [])},
                )
        desc = _SteamSimDescC(
            nx=self.nx, ny=self.ny, nz=self.nz,
            substeps=int(max(1, min(12, substeps))),
            pressure_iters=int(max(4, min(60, pressure_iters))),
            advection_mode=ADVECTION_MODES.get(str(advection_mode).upper(), 1),
            is_fire=1 if is_fire else 0,
            seed=int(seed),
            dx=float(dx),
            domain_min=(ctypes.c_float * 3)(*(float(v) for v in domain_min)),
            buoyancy=float(buoyancy),
            vorticity=float(vorticity),
            curl_strength=float(curl_strength),
            cooling_rate=float(cooling_rate),
            density_decay=float(density_decay),
            fuel_rate=float(fuel_rate),
            ambient_drift=(ctypes.c_float * 3)(*(float(v) for v in ambient_drift)),
            reserved=(ctypes.c_int32 * 3)(0, 0, 0),
        )
        bcode = BACKEND_CODES.get(req_backend, 0)
        self._handle = self._lib.angelo_steam_create(ctypes.byref(desc), bcode)
        if not self._handle:
            raise ApicFluidError(f"angelo_steam_create failed for backend={req_backend}", code=-6)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        if self._handle and self._lib is not None:
            self._lib.angelo_steam_destroy(self._handle)
            self._handle = None

    def set_solid_mask(self, mask_u8):
        arr = np.ascontiguousarray(mask_u8, dtype=np.uint8).reshape((self.nz, self.ny, self.nx))
        rc = self._lib.angelo_steam_set_solid_mask(
            self._handle, arr.ctypes.data_as(_c_u8_p), int(arr.size),
        )
        if rc < 0:
            raise RuntimeError(f"angelo_steam_set_solid_mask failed (rc={rc})")
        return rc

    def step_frame(
        self,
        *,
        frame_dt=1.0 / 24.0,
        sim_time=0.0,
        emitter_kind="SPHERE",
        emitter_pos=(0.0, 0.0, 0.02),
        emitter_radius_m=0.025,
        emit_density=1.4,
        emit_temp=1.2,
        stream_active=False,
        stream_axis_xy=(0.0, 0.0),
        stream_radius_m=0.0045,
        stream_drag_vel_z=-0.45,
        liquid_level_z=0.0,
    ):
        ek = 1 if str(emitter_kind).upper() in {"LIQUID_SURFACE_DISK", "DISK", "SURFACE"} else 0
        fp = _SteamFrameParamsC(
            frame_dt=float(frame_dt),
            sim_time=float(sim_time),
            emitter_kind=ek,
            stream_active=1 if stream_active else 0,
            emitter_pos=(ctypes.c_float * 3)(*(float(v) for v in emitter_pos)),
            emitter_radius_m=float(emitter_radius_m),
            emit_density=float(emit_density),
            emit_temp=float(emit_temp),
            stream_axis_xy=(ctypes.c_float * 2)(float(stream_axis_xy[0]), float(stream_axis_xy[1])),
            stream_radius_m=float(stream_radius_m),
            stream_drag_vel_z=float(stream_drag_vel_z),
            liquid_level_z=float(liquid_level_z),
            reserved=(ctypes.c_int32 * 3)(0, 0, 0),
        )
        dens = np.empty((self.nz, self.ny, self.nx), dtype=np.float32)
        temp = np.empty((self.nz, self.ny, self.nx), dtype=np.float32)
        max_div = ctypes.c_float(0.0)
        b_used = ctypes.c_int32(3)
        rc = self._lib.angelo_steam_step_frame(
            self._handle, ctypes.byref(fp),
            dens.ctypes.data_as(_c_f32_p), temp.ctypes.data_as(_c_f32_p),
            ctypes.byref(max_div), ctypes.byref(b_used),
        )
        if rc <= 0:
            raise RuntimeError(f"angelo_steam_step_frame failed (rc={rc})")
        return dens, temp, float(max_div.value), BACKEND_NAMES.get(int(b_used.value), "CPU")
