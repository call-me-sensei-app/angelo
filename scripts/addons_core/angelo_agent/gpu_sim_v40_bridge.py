# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""ctypes bridge for Angelo v4.0.0 native GPU/CPU kernels (Whitewater & 128x128 Dirty-Tile PBR)."""

import ctypes
import numpy as np

from . import gpu_sim_native_bridge as _base

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)

PBR_MASK_CODES = {
    "NONE": 0,
    "CURVATURE_EDGES": 1,
    "EDGE_WEAR": 1,
    "AO_CAVITY": 2,
    "GRUNGE": 2,
    "THICKNESS": 3,
    "DUST": 4,
    "WORLD_UP": 4,
    "DRIP": 5,
}
PBR_BLEND_CODES = {
    "MIX": 0,
    "MULTIPLY": 1,
    "ADD": 2,
    "SCREEN": 3,
    "OVERLAY": 4,
    "HEIGHT_BLEND": 5,
}


class _WhitewaterDescC(ctypes.Structure):
    _fields_ = [
        ("num_liquid", ctypes.c_int32),
        ("max_whitewater", ctypes.c_int32),
        ("advect_steps", ctypes.c_int32),
        ("h", ctypes.c_float),
        ("dt", ctypes.c_float),
        ("trapped_air_thresh", ctypes.c_float),
        ("wave_crest_thresh", ctypes.c_float),
        ("kinetic_thresh", ctypes.c_float),
        ("foam_buoyancy", ctypes.c_float),
        ("drag", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("domain_max", ctypes.c_float * 3),
    ]


class _PbrLayerDescC(ctypes.Structure):
    _fields_ = [
        ("blend_mode", ctypes.c_int32),
        ("mask_kind", ctypes.c_int32),
        ("mask_invert", ctypes.c_int32),
        ("has_paint_rgba", ctypes.c_int32),
        ("has_paint_rmh", ctypes.c_int32),
        ("paint_slot", ctypes.c_int32),
        ("opacity", ctypes.c_float),
        ("mask_threshold", ctypes.c_float),
        ("mask_contrast", ctypes.c_float),
        ("base_rgb", ctypes.c_float * 3),
        ("roughness", ctypes.c_float),
        ("metallic", ctypes.c_float),
        ("height_val", ctypes.c_float),
        ("height_blend_contrast", ctypes.c_float),
    ]


class _PbrDirtyTilesDescC(ctypes.Structure):
    _fields_ = [
        ("resolution", ctypes.c_int32),
        ("tile_size", ctypes.c_int32),
        ("num_dirty_tiles", ctypes.c_int32),
        ("num_layers", ctypes.c_int32),
        ("num_paint_slots", ctypes.c_int32),
        ("base_rgb", ctypes.c_float * 3),
        ("base_rough", ctypes.c_float),
        ("base_metal", ctypes.c_float),
        ("base_height", ctypes.c_float),
        ("normal_strength", ctypes.c_float),
    ]


_V40_CONFIGURED = False


def _ensure_v40_protos():
    global _V40_CONFIGURED
    lib = _base._load_library()
    if lib is None:
        return None
    if not _V40_CONFIGURED:
        if hasattr(lib, "angelo_gpu_sim_whitewater_run"):
            lib.angelo_gpu_sim_whitewater_run.argtypes = [
                ctypes.POINTER(_WhitewaterDescC),
                _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p, _c_f32_p, _c_i32_p,
                ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_whitewater_run.restype = ctypes.c_int32
        if hasattr(lib, "angelo_gpu_sim_pbr_dirty_tiles"):
            lib.angelo_gpu_sim_pbr_dirty_tiles.argtypes = [
                ctypes.POINTER(_PbrDirtyTilesDescC),
                _c_i32_p, ctypes.POINTER(_PbrLayerDescC),
                _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p,
                _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p,
                ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_pbr_dirty_tiles.restype = ctypes.c_int32
        _V40_CONFIGURED = True
    return lib


def run_whitewater_native(
    liq_pos,
    liq_vel,
    *,
    h=0.24,
    dt=1.0 / 24.0,
    advect_steps=4,
    max_whitewater=8192,
    trapped_air_thresh=0.45,
    wave_crest_thresh=0.25,
    kinetic_thresh=0.35,
    foam_buoyancy=1.2,
    drag=0.25,
    domain_min=(-2.0, -2.0, 0.0),
    domain_max=(2.0, 2.0, 3.0),
    backend="AUTO",
):
    """Run native GPU/CPU secondary whitewater solver (Foam=0, Spray=1, Bubbles=2)."""
    lib = _ensure_v40_protos()
    if lib is None or not hasattr(lib, "angelo_gpu_sim_whitewater_run"):
        return None
    pos_c = np.ascontiguousarray(liq_pos, dtype=np.float32)
    vel_c = np.ascontiguousarray(liq_vel, dtype=np.float32)
    if pos_c.ndim != 2 or pos_c.shape[1] != 3 or pos_c.shape[0] < 1 or vel_c.shape != pos_c.shape:
        return None
    np_liq = int(pos_c.shape[0])
    max_ww = max(16, min(131072, int(max_whitewater)))
    desc = _WhitewaterDescC(
        num_liquid=np_liq,
        max_whitewater=max_ww,
        advect_steps=max(1, min(16, int(advect_steps))),
        h=float(h),
        dt=float(dt),
        trapped_air_thresh=float(trapped_air_thresh),
        wave_crest_thresh=float(wave_crest_thresh),
        kinetic_thresh=float(kinetic_thresh),
        foam_buoyancy=float(foam_buoyancy),
        drag=float(drag),
        domain_min=(ctypes.c_float * 3)(*(float(v) for v in domain_min)),
        domain_max=(ctypes.c_float * 3)(*(float(v) for v in domain_max)),
    )
    out_pos = np.empty((max_ww, 3), dtype=np.float32)
    out_vel = np.empty((max_ww, 3), dtype=np.float32)
    out_type = np.empty(max_ww, dtype=np.int32)
    out_life = np.empty(max_ww, dtype=np.float32)
    out_cnt = ctypes.c_int32(0)
    bcode = _base.BACKEND_CODES.get(str(backend or "AUTO").upper(), 0)
    rc = lib.angelo_gpu_sim_whitewater_run(
        ctypes.byref(desc),
        pos_c.ctypes.data_as(_c_f32_p),
        vel_c.ctypes.data_as(_c_f32_p),
        out_pos.ctypes.data_as(_c_f32_p),
        out_vel.ctypes.data_as(_c_f32_p),
        out_type.ctypes.data_as(_c_i32_p),
        out_life.ctypes.data_as(_c_f32_p),
        ctypes.byref(out_cnt),
        bcode,
    )
    if rc <= 0:
        return None
    cnt = max(0, min(max_ww, int(out_cnt.value)))
    return (
        out_pos[:cnt].copy(),
        out_vel[:cnt].copy(),
        out_type[:cnt].copy(),
        out_life[:cnt].copy(),
        _base.BACKEND_NAMES.get(rc, "CPU"),
    )


def run_pbr_dirty_tiles_native(
    resolution,
    dirty_tiles,
    layer_dicts,
    *,
    tile_size=128,
    base_rgb=(0.55, 0.55, 0.58),
    base_rough=0.5,
    base_metal=0.0,
    base_height=0.5,
    normal_strength=2.4,
    curv_map=None,
    ao_map=None,
    thick_map=None,
    world_up_map=None,
    paint_rgba_stack=None,
    paint_rmh_stack=None,
    inout_color_rgb=None,
    inout_rough=None,
    inout_metal=None,
    inout_height=None,
    inout_normal_rgb=None,
    backend="AUTO",
):
    """Run native 128x128 dirty-tile PBR compositor + RNM normal updater across GPU/CPU."""
    lib = _ensure_v40_protos()
    if lib is None or not hasattr(lib, "angelo_gpu_sim_pbr_dirty_tiles"):
        return None
    res = int(resolution)
    dt_arr = np.ascontiguousarray(dirty_tiles, dtype=np.int32).reshape((-1, 2))
    if dt_arr.shape[0] < 1 or not layer_dicts:
        return None

    n_lay = min(32, len(layer_dicts))
    c_layers = (_PbrLayerDescC * n_lay)()
    for i in range(n_lay):
        ld = layer_dicts[i]
        rgb = ld.get("base_rgb", (0.55, 0.55, 0.58))
        c_layers[i] = _PbrLayerDescC(
            blend_mode=PBR_BLEND_CODES.get(str(ld.get("blend_mode", "MIX")).upper(), 0),
            mask_kind=PBR_MASK_CODES.get(str(ld.get("mask_source", "NONE")).upper(), 0),
            mask_invert=1 if ld.get("mask_invert") else 0,
            has_paint_rgba=1 if ld.get("has_paint_rgba") else 0,
            has_paint_rmh=1 if ld.get("has_paint_rmh") else 0,
            paint_slot=int(ld.get("paint_slot", -1)),
            opacity=float(ld.get("opacity", 1.0)),
            mask_threshold=float(ld.get("mask_threshold", 0.5)),
            mask_contrast=float(ld.get("mask_contrast", 1.0)),
            base_rgb=(ctypes.c_float * 3)(float(rgb[0]), float(rgb[1]), float(rgb[2])),
            roughness=float(ld.get("roughness", 0.5)),
            metallic=float(ld.get("metallic", 0.0)),
            height_val=float(ld.get("height_val", 0.5)),
            height_blend_contrast=float(ld.get("height_blend_contrast", 0.15)),
        )

    n_rgba = int(paint_rgba_stack.shape[0]) if (paint_rgba_stack is not None and np.asarray(paint_rgba_stack).ndim == 4) else 0
    n_rmh = int(paint_rmh_stack.shape[0]) if (paint_rmh_stack is not None and np.asarray(paint_rmh_stack).ndim == 4) else 0
    # Reject mismatched paint_rgba vs paint_rmh slot counts or >16 slots before exposing pointers to native C/GPU!
    if n_rgba > 16 or n_rmh > 16:
        return None
    if n_rgba > 0 and n_rmh > 0 and n_rgba != n_rmh:
        return None
    n_slots = max(n_rgba, n_rmh)
    for i in range(n_lay):
        if (c_layers[i].has_paint_rgba or c_layers[i].has_paint_rmh) and not (0 <= c_layers[i].paint_slot < n_slots):
            return None
    desc = _PbrDirtyTilesDescC(
        resolution=res,
        tile_size=max(16, min(1024, int(tile_size))),
        num_dirty_tiles=int(dt_arr.shape[0]),
        num_layers=n_lay,
        num_paint_slots=n_slots,
        base_rgb=(ctypes.c_float * 3)(float(base_rgb[0]), float(base_rgb[1]), float(base_rgb[2])),
        base_rough=float(base_rough),
        base_metal=float(base_metal),
        base_height=float(base_height),
        normal_strength=float(normal_strength),
    )

    def _ptr(arr):
        if arr is None:
            return _c_f32_p()
        return np.ascontiguousarray(arr, dtype=np.float32).ctypes.data_as(_c_f32_p)

    # Validate support-map & inout buffer shapes strictly before exposing raw pointers to C/GPU kernels!
    if res < 64 or res > 8192:
        return None
    for s_arr in (curv_map, ao_map, thick_map, world_up_map):
        if s_arr is not None and tuple(np.asarray(s_arr).shape) != (res, res):
            return None
    if paint_rgba_stack is not None and (
        np.asarray(paint_rgba_stack).ndim != 4 or tuple(np.asarray(paint_rgba_stack).shape[1:]) != (res, res, 4)
    ):
        return None
    if paint_rmh_stack is not None and (
        np.asarray(paint_rmh_stack).ndim != 4 or tuple(np.asarray(paint_rmh_stack).shape[1:]) != (res, res, 4)
    ):
        return None
    if inout_color_rgb is not None and tuple(np.asarray(inout_color_rgb).shape) != (res, res, 3):
        return None
    if inout_rough is not None and tuple(np.asarray(inout_rough).shape) != (res, res):
        return None
    if inout_metal is not None and tuple(np.asarray(inout_metal).shape) != (res, res):
        return None
    if inout_height is not None and tuple(np.asarray(inout_height).shape) != (res, res):
        return None
    if inout_normal_rgb is not None and tuple(np.asarray(inout_normal_rgb).shape) != (res, res, 3):
        return None

    col = np.ascontiguousarray(inout_color_rgb, dtype=np.float32) if inout_color_rgb is not None else np.zeros((res, res, 3), dtype=np.float32)
    rgh = np.ascontiguousarray(inout_rough, dtype=np.float32) if inout_rough is not None else np.full((res, res), base_rough, dtype=np.float32)
    mtl = np.ascontiguousarray(inout_metal, dtype=np.float32) if inout_metal is not None else np.full((res, res), base_metal, dtype=np.float32)
    hgt = np.ascontiguousarray(inout_height, dtype=np.float32) if inout_height is not None else np.full((res, res), base_height, dtype=np.float32)
    nrm = np.ascontiguousarray(inout_normal_rgb, dtype=np.float32) if inout_normal_rgb is not None else np.zeros((res, res, 3), dtype=np.float32)
    if inout_normal_rgb is None:
        nrm[..., 0], nrm[..., 1], nrm[..., 2] = 0.5, 0.5, 1.0

    # Keep contiguous support arrays alive for the duration of the C call.
    keep = [
        np.ascontiguousarray(a, dtype=np.float32) if a is not None else None
        for a in (curv_map, ao_map, thick_map, world_up_map, paint_rgba_stack, paint_rmh_stack)
    ]
    bcode = _base.BACKEND_CODES.get(str(backend or "AUTO").upper(), 0)
    rc = lib.angelo_gpu_sim_pbr_dirty_tiles(
        ctypes.byref(desc),
        dt_arr.ctypes.data_as(_c_i32_p),
        c_layers,
        keep[0].ctypes.data_as(_c_f32_p) if keep[0] is not None else _c_f32_p(),
        keep[1].ctypes.data_as(_c_f32_p) if keep[1] is not None else _c_f32_p(),
        keep[2].ctypes.data_as(_c_f32_p) if keep[2] is not None else _c_f32_p(),
        keep[3].ctypes.data_as(_c_f32_p) if keep[3] is not None else _c_f32_p(),
        keep[4].ctypes.data_as(_c_f32_p) if keep[4] is not None else _c_f32_p(),
        keep[5].ctypes.data_as(_c_f32_p) if keep[5] is not None else _c_f32_p(),
        col.ctypes.data_as(_c_f32_p),
        rgh.ctypes.data_as(_c_f32_p),
        mtl.ctypes.data_as(_c_f32_p),
        hgt.ctypes.data_as(_c_f32_p),
        nrm.ctypes.data_as(_c_f32_p),
        bcode,
    )
    if rc <= 0:
        return None
    return col, rgh, mtl, hgt, nrm, _base.BACKEND_NAMES.get(rc, "CPU")
