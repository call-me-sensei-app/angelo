# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extended ctypes bridge for Angelo's native Metal/CUDA/C++17 GPU simulation kernels:
MLS-MPM Continuum (Snow/Sand/Mud/Viscous/Elastic), XPBD Strands, RVO2 Crowd, Geodesic Voxel Dijkstra."""

import ctypes

import numpy as np

from .gpu_sim_native_bridge import BACKEND_CODES, BACKEND_NAMES, _f32_ptr, _load_library, _record_fallback

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)

MPM_MATERIAL_CODES = {
    "SNOW": 0,
    "WET_SAND": 1,
    "MUD": 2,
    "VISCOUS": 3,
    "ELASTIC": 4,
}


class _MpmDescC(ctypes.Structure):
    _fields_ = [
        ("particle_count", ctypes.c_int32),
        ("grid_res", ctypes.c_int32),
        ("frames", ctypes.c_int32),
        ("substeps", ctypes.c_int32),
        ("material_id", ctypes.c_int32),
        ("dt", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("domain_size_m", ctypes.c_float),
        ("youngs_modulus", ctypes.c_float),
        ("poissons_ratio", ctypes.c_float),
        ("hardening", ctypes.c_float),
        ("friction_angle_deg", ctypes.c_float),
        ("yield_stress", ctypes.c_float),
        ("gravity", ctypes.c_float * 3),
    ]


class _XpbdStrandsDescC(ctypes.Structure):
    _fields_ = [
        ("num_strands", ctypes.c_int32),
        ("pts_per_strand", ctypes.c_int32),
        ("frames", ctypes.c_int32),
        ("substeps", ctypes.c_int32),
        ("iters", ctypes.c_int32),
        ("dt", ctypes.c_float),
        ("compliance_stretch", ctypes.c_float),
        ("compliance_bend", ctypes.c_float),
        ("damping", ctypes.c_float),
        ("gravity", ctypes.c_float * 3),
        ("wind", ctypes.c_float * 3),
        ("floor_z", ctypes.c_float),
    ]


class _CrowdRvoDescC(ctypes.Structure):
    _fields_ = [
        ("agent_count", ctypes.c_int32),
        ("obstacle_count", ctypes.c_int32),
        ("frames", ctypes.c_int32),
        ("dt", ctypes.c_float),
        ("radius", ctypes.c_float),
        ("max_speed", ctypes.c_float),
        ("neighbor_dist", ctypes.c_float),
        ("time_horizon", ctypes.c_float),
    ]


class _GeodesicVoxelDescC(ctypes.Structure):
    _fields_ = [
        ("grid_res", ctypes.c_int32),
        ("num_bones", ctypes.c_int32),
        ("num_verts", ctypes.c_int32),
        ("num_seeds", ctypes.c_int32),
        ("falloff", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("voxel_size", ctypes.c_float),
    ]


_BOUND = False


def _ensure_ext_bindings():
    global _BOUND
    lib = _load_library()
    if lib is None:
        return None
    if not _BOUND:
        try:
            lib.angelo_gpu_sim_mpm_run.argtypes = [
                ctypes.POINTER(_MpmDescC), _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_mpm_run.restype = ctypes.c_int32
            lib.angelo_gpu_sim_xpbd_strands_run.argtypes = [
                ctypes.POINTER(_XpbdStrandsDescC), _c_f32_p, _c_f32_p, _c_f32_p,
                _c_f32_p, ctypes.c_int32, ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_xpbd_strands_run.restype = ctypes.c_int32
            lib.angelo_gpu_sim_crowd_rvo_run.argtypes = [
                ctypes.POINTER(_CrowdRvoDescC), _c_f32_p, _c_f32_p, _c_f32_p,
                _c_f32_p, _c_f32_p, _c_i32_p, ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_crowd_rvo_run.restype = ctypes.c_int32
            lib.angelo_gpu_sim_geodesic_voxel_run.argtypes = [
                ctypes.POINTER(_GeodesicVoxelDescC), _c_u8_p, _c_i32_p, _c_i32_p,
                _c_f32_p, _c_f32_p, ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_geodesic_voxel_run.restype = ctypes.c_int32
            _BOUND = True
        except AttributeError:
            return None
    return lib


def run_mpm_native(pos_in, vel_in, material="SNOW", grid_res=24, frames=16, substeps=6, dt=1.0 / 24.0,
                   domain_min=(-1.5, -1.5, 0.0), domain_size_m=3.0, youngs_modulus=1.4e5, poissons_ratio=0.22,
                   hardening=10.0, friction_angle_deg=32.0, yield_stress=2000.0, gravity=(0.0, 0.0, -9.81),
                   backend="AUTO"):
    """Dispatch MLS-MPM continuum simulation to Metal/CUDA/C++17."""
    lib = _ensure_ext_bindings()
    if lib is None:
        return None
    pos = np.ascontiguousarray(pos_in, dtype=np.float32).copy()
    vel = np.ascontiguousarray(vel_in, dtype=np.float32).copy()
    if pos.ndim != 2 or pos.shape[1] != 3 or vel.shape != pos.shape:
        raise ValueError(f"MPM expects pos/vel shape (N, 3), got {pos.shape} and {vel.shape}")
    np_cnt = int(pos.shape[0])
    pstrain = np.zeros(np_cnt, dtype=np.float32)
    desc = _MpmDescC(
        particle_count=np_cnt, grid_res=int(grid_res), frames=int(frames), substeps=int(substeps),
        material_id=MPM_MATERIAL_CODES.get(str(material).upper(), 0), dt=float(dt),
        domain_min=(ctypes.c_float * 3)(*[float(x) for x in domain_min]),
        domain_size_m=float(domain_size_m), youngs_modulus=float(youngs_modulus),
        poissons_ratio=float(poissons_ratio), hardening=float(hardening),
        friction_angle_deg=float(friction_angle_deg), yield_stress=float(yield_stress),
        gravity=(ctypes.c_float * 3)(*[float(x) for x in gravity]),
    )
    rc = lib.angelo_gpu_sim_mpm_run(
        ctypes.byref(desc), _f32_ptr(pos), _f32_ptr(vel), _f32_ptr(pstrain),
        BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        return None
    return pos, vel, pstrain, BACKEND_NAMES.get(int(rc), "CPU")


def run_xpbd_strands_native(pos_in, vel_in, rest_lens, frames=12, substeps=4, iters=6, dt=1.0 / 24.0,
                            compliance_stretch=1e-5, compliance_bend=5e-4, damping=0.15,
                            gravity=(0.0, 0.0, -9.81), wind=(0.0, 0.0, 0.0), floor_z=0.0,
                            spheres=None, backend="AUTO"):
    """Dispatch parallel XPBD hair/cable strand simulation to Metal/CUDA/C++17."""
    lib = _ensure_ext_bindings()
    if lib is None:
        return None
    pos = np.ascontiguousarray(pos_in, dtype=np.float32).copy()
    vel = np.ascontiguousarray(vel_in, dtype=np.float32).copy()
    rl = np.ascontiguousarray(rest_lens, dtype=np.float32)
    if pos.ndim != 3 or pos.shape[2] != 3 or vel.shape != pos.shape or rl.shape != (pos.shape[0], pos.shape[1] - 1):
        raise ValueError(f"XPBD strands shape mismatch: pos={pos.shape}, vel={vel.shape}, rest_lens={rl.shape}")
    ns, npts = int(pos.shape[0]), int(pos.shape[1])
    sph = np.ascontiguousarray(spheres, dtype=np.float32) if spheres is not None and len(spheres) else None
    if sph is not None and (sph.ndim != 2 or sph.shape[1] != 4):
        raise ValueError(f"XPBD spheres must have shape (K, 4), got {sph.shape}")
    nsph = int(sph.shape[0]) if sph is not None else 0
    desc = _XpbdStrandsDescC(
        num_strands=ns, pts_per_strand=npts, frames=int(frames), substeps=int(substeps), iters=int(iters),
        dt=float(dt), compliance_stretch=float(compliance_stretch), compliance_bend=float(compliance_bend),
        damping=float(damping),
        gravity=(ctypes.c_float * 3)(*[float(x) for x in gravity]),
        wind=(ctypes.c_float * 3)(*[float(x) for x in wind]),
        floor_z=float(floor_z),
    )
    rc = lib.angelo_gpu_sim_xpbd_strands_run(
        ctypes.byref(desc), _f32_ptr(pos), _f32_ptr(vel), _f32_ptr(rl),
        _f32_ptr(sph) if nsph > 0 else _c_f32_p(), nsph,
        BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        return None
    return pos, vel, BACKEND_NAMES.get(int(rc), "CPU")


def run_crowd_rvo_native(pos_xy, vel_xy, goals_xy, frames=24, dt=1.0 / 12.0, radius=0.35, max_speed=1.6,
                         neighbor_dist=3.5, time_horizon=2.5, obstacles_xyr=None, record_traj=True,
                         backend="AUTO"):
    """Dispatch Reciprocal Velocity Obstacle (RVO2) crowd simulation to Metal/CUDA/C++17."""
    lib = _ensure_ext_bindings()
    if lib is None:
        return None
    pos = np.ascontiguousarray(pos_xy, dtype=np.float32).copy()
    vel = np.ascontiguousarray(vel_xy, dtype=np.float32).copy()
    goals = np.ascontiguousarray(goals_xy, dtype=np.float32)
    if pos.ndim != 2 or pos.shape[1] != 2 or vel.shape != pos.shape or goals.shape != pos.shape:
        raise ValueError(f"RVO2 expects (N, 2) pos/vel/goals, got {pos.shape}/{vel.shape}/{goals.shape}")
    na = int(pos.shape[0])
    obs = np.ascontiguousarray(obstacles_xyr, dtype=np.float32) if obstacles_xyr is not None and len(obstacles_xyr) else None
    if obs is not None and (obs.ndim != 2 or obs.shape[1] != 3):
        raise ValueError(f"RVO2 obstacles must have shape (K, 3), got {obs.shape}")
    no = int(obs.shape[0]) if obs is not None else 0
    traj = np.zeros((int(frames), na, 2), dtype=np.float32) if record_traj else None
    viol = ctypes.c_int32(0)
    desc = _CrowdRvoDescC(
        agent_count=na, obstacle_count=no, frames=int(frames), dt=float(dt), radius=float(radius),
        max_speed=float(max_speed), neighbor_dist=float(neighbor_dist), time_horizon=float(time_horizon),
    )
    rc = lib.angelo_gpu_sim_crowd_rvo_run(
        ctypes.byref(desc), _f32_ptr(pos), _f32_ptr(vel), _f32_ptr(goals),
        _f32_ptr(obs) if no > 0 else _c_f32_p(),
        _f32_ptr(traj) if traj is not None else _c_f32_p(),
        ctypes.byref(viol), BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        return None
    return pos, vel, traj, int(viol.value), BACKEND_NAMES.get(int(rc), "CPU")


def run_geodesic_voxel_native(solid_mask, bone_seed_voxels, bone_seed_offsets, vert_pos,
                              domain_min, voxel_size, falloff=2.5, backend="AUTO"):
    """Dispatch 26-connected multi-source Geodesic Voxel skin binding to Metal/CUDA/HIP/oneAPI/C++."""
    lib = _ensure_ext_bindings()
    if lib is None:
        _record_fallback("geodesic_voxel", backend)
        return None
    mask = np.ascontiguousarray(solid_mask, dtype=np.uint8)
    if mask.ndim != 3 or not (mask.shape[0] == mask.shape[1] == mask.shape[2]):
        raise ValueError(f"Geodesic voxel solid_mask must be cubic (N, N, N), got {mask.shape}")
    n = int(mask.shape[0])
    seeds = np.ascontiguousarray(bone_seed_voxels, dtype=np.int32).ravel()
    offs = np.ascontiguousarray(bone_seed_offsets, dtype=np.int32).ravel()
    vpos = np.ascontiguousarray(vert_pos, dtype=np.float32)
    if vpos.ndim != 2 or vpos.shape[1] != 3 or len(offs) < 2:
        raise ValueError(f"Geodesic voxel bad shapes: vpos={vpos.shape}, offs={offs.shape}")
    nb = int(len(offs) - 1)
    nv = int(vpos.shape[0])
    weights = np.zeros((nv, nb), dtype=np.float32)
    desc = _GeodesicVoxelDescC(
        grid_res=n, num_bones=nb, num_verts=nv, num_seeds=int(len(seeds)), falloff=float(falloff),
        domain_min=(ctypes.c_float * 3)(*[float(x) for x in domain_min]),
        voxel_size=float(voxel_size),
    )
    rc = lib.angelo_gpu_sim_geodesic_voxel_run(
        ctypes.byref(desc), mask.ctypes.data_as(_c_u8_p),
        seeds.ctypes.data_as(_c_i32_p), offs.ctypes.data_as(_c_i32_p),
        _f32_ptr(vpos), _f32_ptr(weights), BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("geodesic_voxel", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("geodesic_voxel", backend, actual=used)
    return weights, used
