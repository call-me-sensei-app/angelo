# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validated ctypes ABI v2 bridge for Angelo v4.0.0 Painterly Brush C++17 kernels."""

import ctypes
import logging
import numpy as np

from . import gpu_sim_native_bridge as _base
from .studios.pbr_paint_v2 import brush_numpy_fallback as _np_fb
from .studios.pbr_paint_v2.brush_numpy_fallback import _sample_tip_np  # noqa: F401

_LOG = logging.getLogger("angelo_agent.pbr_brush_bridge")

ANGELO_PBR_BRUSH_ABI_VERSION = 2

DUAL_MODE_CODES = {
    "MULTIPLY": 0,
    "DARKEN": 1,
    "OVERLAY": 2,
    "COLOR_BURN": 3,
    "LINEAR_BURN": 4,
    "HARD_MIX": 5,
}
TARGET_CODES = {"CHANNELS": 0, "MASK": 1, "ERASE": 2}

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_i8_p = ctypes.POINTER(ctypes.c_int8)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)
_c_u16_p = ctypes.POINTER(ctypes.c_uint16)
_c_f32_pp = ctypes.POINTER(_c_f32_p)


class _BrushTipC(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("analytic", ctypes.c_int32),
        ("num_mips", ctypes.c_int32),
        ("_pad", ctypes.c_int32),
        ("mip_w", ctypes.c_int32 * 12),
        ("mip_h", ctypes.c_int32 * 12),
        ("mip_offset", ctypes.c_int64 * 12),
        ("texels_count", ctypes.c_int64),
        ("texels", _c_u16_p),
    ]


class _BrushDabC(ctypes.Structure):
    _fields_ = [
        ("center", ctypes.c_float * 3),
        ("inv_u", ctypes.c_float * 3),
        ("inv_v", ctypes.c_float * 3),
        ("normal", ctypes.c_float * 3),
        ("inv_depth", ctypes.c_float),
        ("flow", ctypes.c_float),
        ("opacity", ctypes.c_float),
        ("hardness", ctypes.c_float),
        ("color", ctypes.c_float * 3),
        ("rmh", ctypes.c_float * 3),
        ("lo", ctypes.c_float * 3),
        ("hi", ctypes.c_float * 3),
        ("tip", ctypes.c_int16),
        ("mip", ctypes.c_int16),
        ("udim", ctypes.c_int32),
        ("seq", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("struct_size", ctypes.c_uint32),
    ]


class _StrokeTileC(ctypes.Structure):
    _fields_ = [
        ("udim", ctypes.c_int32),
        ("tx", ctypes.c_int32),
        ("ty", ctypes.c_int32),
        ("struct_size", ctypes.c_uint32),
        ("planes", _c_f32_p),
        ("position", _c_f32_p),
        ("normal", _c_i8_p),
        ("coverage", _c_u8_p),
        ("aabb_lo", ctypes.c_float * 3),
        ("aabb_hi", ctypes.c_float * 3),
    ]


class _BrushBatchDescC(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("footprint", ctypes.c_int32),
        ("resolution", ctypes.c_int32),
        ("tile_size", ctypes.c_int32),
        ("num_tiles", ctypes.c_int32),
        ("num_dabs", ctypes.c_int32),
        ("num_tips", ctypes.c_int32),
        ("plane_flags", ctypes.c_int32),
        ("channels", ctypes.c_int32),
        ("noise_amount", ctypes.c_float),
        ("noise_cell", ctypes.c_float),
        ("noise_seed", ctypes.c_uint32),
        ("cos_min", ctypes.c_float),
        ("reserved", ctypes.c_int32 * 6),
    ]


class _StrokeResolveDescC(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("resolution", ctypes.c_int32),
        ("tile_size", ctypes.c_int32),
        ("num_tiles", ctypes.c_int32),
        ("plane_flags", ctypes.c_int32),
        ("target", ctypes.c_int32),
        ("dual_enabled", ctypes.c_int32),
        ("dual_mode", ctypes.c_int32),
        ("wet_enabled", ctypes.c_int32),
        ("wet_radius", ctypes.c_int32),
        ("wet_strength", ctypes.c_float),
        ("wet_darken", ctypes.c_float),
        ("wet_ridge", ctypes.c_float),
        ("constant_opacity", ctypes.c_float),
        ("mask_value", ctypes.c_float),
        ("dither_8bit", ctypes.c_int32),
        ("dither_seed", ctypes.c_uint32),
        ("channels", ctypes.c_int32),
        ("reserved", ctypes.c_int32 * 3),
    ]


_DAB_NP_DTYPE = np.dtype(
    [
        ("center", np.float32, 3),
        ("inv_u", np.float32, 3),
        ("inv_v", np.float32, 3),
        ("normal", np.float32, 3),
        ("inv_depth", np.float32),
        ("flow", np.float32),
        ("opacity", np.float32),
        ("hardness", np.float32),
        ("color", np.float32, 3),
        ("rmh", np.float32, 3),
        ("lo", np.float32, 3),
        ("hi", np.float32, 3),
        ("tip", np.int16),
        ("mip", np.int16),
        ("udim", np.int32),
        ("seq", np.uint32),
        ("flags", np.uint32),
        ("struct_size", np.uint32),
    ],
    align=True,
)
assert _DAB_NP_DTYPE.itemsize == ctypes.sizeof(_BrushDabC)

_BRUSH_PROTOS_READY = False


def _ensure_brush_protos():
    global _BRUSH_PROTOS_READY
    lib = _base._load_library()
    if lib is None:
        return None
    if not _BRUSH_PROTOS_READY:
        if hasattr(lib, "angelo_gpu_sim_pbr_brush_dabs"):
            lib.angelo_gpu_sim_pbr_brush_dabs.argtypes = [
                ctypes.POINTER(_BrushBatchDescC),
                ctypes.POINTER(_BrushTipC),
                ctypes.POINTER(_BrushDabC),
                ctypes.POINTER(_StrokeTileC),
                _c_u8_p,
                ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_pbr_brush_dabs.restype = ctypes.c_int32
        if hasattr(lib, "angelo_gpu_sim_pbr_stroke_resolve"):
            lib.angelo_gpu_sim_pbr_stroke_resolve.argtypes = [
                ctypes.POINTER(_StrokeResolveDescC),
                ctypes.POINTER(_StrokeTileC),
                _c_i32_p,
                _c_f32_pp,
                _c_f32_pp,
                _c_f32_pp,
                _c_f32_pp,
                ctypes.c_int32,
            ]
            lib.angelo_gpu_sim_pbr_stroke_resolve.restype = ctypes.c_int32
        _BRUSH_PROTOS_READY = True
    return lib


def _expected_planes(plane_flags):
    return 7 + (1 if (plane_flags & 1) else 0) + (1 if (plane_flags & 2) else 0)


def _validate_and_build_c_tiles(tiles, ts, plane_flags, is_surface, keep):
    min_planes = _expected_planes(plane_flags)
    c_tiles = (_StrokeTileC * len(tiles))()
    for i, t in enumerate(tiles):
        planes = np.ascontiguousarray(t["planes"], dtype=np.float32)
        if planes.ndim != 3 or planes.shape[0] < min_planes or planes.shape[1] != ts or planes.shape[2] != ts:
            raise ValueError(f"Tile {i} planes shape {planes.shape} does not match (>={min_planes}, {ts}, {ts})")
        keep.append(planes)
        pos_p = _c_f32_p()
        nrm_p = _c_i8_p()
        cov_p = _c_u8_p()
        if t.get("position") is not None:
            pos = np.ascontiguousarray(t["position"], dtype=np.float32)
            if pos.shape != (ts, ts, 3):
                raise ValueError(f"Tile {i} position shape {pos.shape} != ({ts}, {ts}, 3)")
            keep.append(pos)
            pos_p = pos.ctypes.data_as(_c_f32_p)
        elif is_surface:
            raise ValueError(f"SURFACE tile {i} missing position buffer")
        if t.get("normal") is not None:
            nrm = np.ascontiguousarray(t["normal"], dtype=np.int8)
            if nrm.shape != (ts, ts, 3):
                raise ValueError(f"Tile {i} normal shape {nrm.shape} != ({ts}, {ts}, 3)")
            keep.append(nrm)
            nrm_p = nrm.ctypes.data_as(_c_i8_p)
        elif is_surface:
            raise ValueError(f"SURFACE tile {i} missing normal buffer")
        if t.get("coverage") is not None:
            cov = np.ascontiguousarray(t["coverage"], dtype=np.uint8)
            if cov.shape != (ts, ts):
                raise ValueError(f"Tile {i} coverage shape {cov.shape} != ({ts}, {ts})")
            keep.append(cov)
            cov_p = cov.ctypes.data_as(_c_u8_p)
        lo = t.get("aabb_lo") or (0.0, 0.0, 0.0)
        hi = t.get("aabb_hi") or (0.0, 0.0, 0.0)
        c_tiles[i] = _StrokeTileC(
            udim=int(t["udim"]), tx=int(t["tx"]), ty=int(t["ty"]),
            struct_size=ctypes.sizeof(_StrokeTileC),
            planes=planes.ctypes.data_as(_c_f32_p),
            position=pos_p, normal=nrm_p, coverage=cov_p,
            aabb_lo=(ctypes.c_float * 3)(float(lo[0]), float(lo[1]), float(lo[2])),
            aabb_hi=(ctypes.c_float * 3)(float(hi[0]), float(hi[1]), float(hi[2])),
        )
    return c_tiles


def _pack_dabs_array(dabs):
    arr = np.empty(len(dabs), dtype=_DAB_NP_DTYPE)
    ssz = ctypes.sizeof(_BrushDabC)
    arr["struct_size"] = ssz
    for i, d in enumerate(dabs):
        arr["center"][i] = d["center"]
        arr["inv_u"][i] = d["inv_u"]
        arr["inv_v"][i] = d["inv_v"]
        arr["normal"][i] = d["normal"]
        arr["inv_depth"][i] = d["inv_depth"]
        arr["flow"][i] = d["flow"]
        arr["opacity"][i] = d["opacity"]
        arr["hardness"][i] = d["hardness"]
        arr["color"][i] = d["color"]
        arr["rmh"][i] = d["rmh"]
        arr["lo"][i] = d["lo"]
        arr["hi"][i] = d["hi"]
        arr["tip"][i] = d["tip"]
        arr["mip"][i] = d["mip"]
        arr["udim"][i] = d["udim"]
        arr["seq"][i] = d["seq"]
        arr["flags"][i] = d["flags"]
    return np.ascontiguousarray(arr)


def run_pbr_brush_dabs(tips, dabs, tiles, *, footprint="SURFACE", resolution=512, tile_size=128,
                       plane_flags=0, channels=3, noise_amount=0.0, noise_cell=1.0,
                       noise_seed=7, cos_min=0.05, backend="AUTO"):
    """Rasterize brush dabs into sparse stroke tiles via C++17 (with exact NumPy fallback)."""
    if not dabs or not tiles:
        return np.zeros(len(tiles), dtype=np.uint8), "EMPTY"
    ts = int(tile_size)
    is_surface = str(footprint).upper() == "SURFACE"
    req = str(backend or "AUTO").upper()
    lib = None if (req == "NUMPY" or int(resolution) < 64) else _ensure_brush_protos()
    if lib is not None and hasattr(lib, "angelo_gpu_sim_pbr_brush_dabs"):
        keep = []
        c_tips = (_BrushTipC * len(tips))()
        for i, ts_obj in enumerate(tips):
            flat = np.ascontiguousarray(ts_obj.flat_u16, dtype=np.uint16).ravel()
            keep.append(flat)
            nm = max(1, min(12, len(ts_obj.mip_w)))
            if not ts_obj.analytic:
                for m in range(nm):
                    w, h, off = int(ts_obj.mip_w[m]), int(ts_obj.mip_h[m]), int(ts_obj.mip_offsets[m])
                    if w <= 0 or h <= 0 or off < 0 or off + w * h > flat.size:
                        raise ValueError(f"Tip {i} mip {m} out of bounds: {w}x{h}@{off} > {flat.size}")
            mw = (ctypes.c_int32 * 12)(*(list(ts_obj.mip_w) + [0] * (12 - len(ts_obj.mip_w)))[:12])
            mh = (ctypes.c_int32 * 12)(*(list(ts_obj.mip_h) + [0] * (12 - len(ts_obj.mip_h)))[:12])
            mo = (ctypes.c_int64 * 12)(*(list(ts_obj.mip_offsets) + [0] * (12 - len(ts_obj.mip_offsets)))[:12])
            c_tips[i] = _BrushTipC(
                struct_size=ctypes.sizeof(_BrushTipC),
                analytic=1 if ts_obj.analytic else 0,
                num_mips=nm, _pad=0, mip_w=mw, mip_h=mh, mip_offset=mo,
                texels_count=int(flat.size),
                texels=flat.ctypes.data_as(_c_u16_p),
            )
        dab_arr = _pack_dabs_array(dabs)
        keep.append(dab_arr)
        c_tiles = _validate_and_build_c_tiles(tiles, ts, int(plane_flags), is_surface, keep)
        desc = _BrushBatchDescC(
            struct_size=ctypes.sizeof(_BrushBatchDescC),
            abi_version=ANGELO_PBR_BRUSH_ABI_VERSION,
            footprint=1 if is_surface else 0,
            resolution=int(resolution), tile_size=ts,
            num_tiles=len(tiles), num_dabs=len(dabs), num_tips=len(tips),
            plane_flags=int(plane_flags), channels=int(channels),
            noise_amount=float(noise_amount), noise_cell=float(noise_cell),
            noise_seed=int(noise_seed) & 0xFFFFFFFF, cos_min=float(cos_min),
        )
        changed = np.zeros(len(tiles), dtype=np.uint8)
        bcode = _base.BACKEND_CODES.get(req, 0)
        rc = lib.angelo_gpu_sim_pbr_brush_dabs(
            ctypes.byref(desc), c_tips,
            dab_arr.ctypes.data_as(ctypes.POINTER(_BrushDabC)),
            c_tiles, changed.ctypes.data_as(_c_u8_p), bcode,
        )
        if rc > 0:
            return changed, _base.BACKEND_NAMES.get(rc, "CPU")
        _LOG.warning("angelo_gpu_sim_pbr_brush_dabs returned rc=%d (req=%s); falling back to NumPy", rc, req)

    return _np_fb.run_pbr_brush_dabs_numpy(
        tips, dabs, tiles, footprint=footprint, resolution=resolution, tile_size=ts,
        plane_flags=plane_flags, channels=channels, noise_amount=noise_amount,
        noise_cell=noise_cell, noise_seed=noise_seed, cos_min=cos_min,
    )


def run_pbr_stroke_resolve(tiles, neighbors, layer_rgba_in, layer_rmh_in, layer_rgba_out, layer_rmh_out, *,
                           resolution=512, tile_size=128, plane_flags=0, target="CHANNELS",
                           channels=3, dual_enabled=False, dual_mode="MULTIPLY", wet_enabled=False,
                           wet_radius=8, wet_strength=0.5, wet_darken=0.2, wet_ridge=0.0,
                           constant_opacity=1.0, mask_value=1.0, dither_8bit=False, dither_seed=7,
                           backend="AUTO"):
    """Resolve stroke tile pool onto pre-stroke layer tiles via C++17 (with exact NumPy fallback)."""
    if not tiles:
        return "EMPTY"
    ts = int(tile_size)
    nt = len(tiles)
    if len(layer_rgba_in) != nt or len(layer_rgba_out) != nt:
        raise ValueError(f"RGBA tile list length mismatch: in={len(layer_rgba_in)}, out={len(layer_rgba_out)}, tiles={nt}")
    req = str(backend or "AUTO").upper()
    d_code = DUAL_MODE_CODES.get(str(dual_mode or "MULTIPLY").upper(), 0)
    t_code = TARGET_CODES.get(str(target or "CHANNELS").upper(), 0)
    ch_mask = int(channels) if int(channels) != 0 else 3
    lib = None if (req == "NUMPY" or int(resolution) < 64) else _ensure_brush_protos()
    if lib is not None and hasattr(lib, "angelo_gpu_sim_pbr_stroke_resolve"):
        keep = []
        c_tiles = _validate_and_build_c_tiles(tiles, ts, int(plane_flags), False, keep)
        nb_arr = None
        if neighbors is not None:
            nb_arr = np.ascontiguousarray(neighbors, dtype=np.int32).reshape((-1,))
            if nb_arr.size < nt * 8:
                raise ValueError(f"neighbors array too small: {nb_arr.size} < {nt * 8}")
            keep.append(nb_arr)
        in_c = (_c_f32_p * nt)()
        in_r = (_c_f32_p * nt)()
        out_c = (_c_f32_p * nt)()
        out_r = (_c_f32_p * nt)()
        for i in range(nt):
            a_ic = np.ascontiguousarray(layer_rgba_in[i], dtype=np.float32)
            a_oc = np.ascontiguousarray(layer_rgba_out[i], dtype=np.float32)
            if a_ic.shape != (ts, ts, 4) or a_oc.shape != (ts, ts, 4):
                raise ValueError(f"RGBA tile {i} shape mismatch: in={a_ic.shape}, out={a_oc.shape}, expected ({ts},{ts},4)")
            layer_rgba_out[i] = a_oc
            keep.extend((a_ic, a_oc))
            in_c[i] = a_ic.ctypes.data_as(_c_f32_p)
            out_c[i] = a_oc.ctypes.data_as(_c_f32_p)
            has_rmh_pair = (
                layer_rmh_in is not None and layer_rmh_out is not None
                and i < len(layer_rmh_in) and i < len(layer_rmh_out)
                and layer_rmh_in[i] is not None and layer_rmh_out[i] is not None
            )
            if has_rmh_pair:
                a_ir = np.ascontiguousarray(layer_rmh_in[i], dtype=np.float32)
                a_or = np.ascontiguousarray(layer_rmh_out[i], dtype=np.float32)
                if a_ir.shape != (ts, ts, 4) or a_or.shape != (ts, ts, 4):
                    raise ValueError(f"RMH tile {i} shape mismatch: in={a_ir.shape}, out={a_or.shape}")
                layer_rmh_out[i] = a_or
                keep.extend((a_ir, a_or))
                in_r[i] = a_ir.ctypes.data_as(_c_f32_p)
                out_r[i] = a_or.ctypes.data_as(_c_f32_p)
            else:
                in_r[i] = _c_f32_p()
                out_r[i] = _c_f32_p()
        desc = _StrokeResolveDescC(
            struct_size=ctypes.sizeof(_StrokeResolveDescC),
            abi_version=ANGELO_PBR_BRUSH_ABI_VERSION,
            resolution=int(resolution), tile_size=ts, num_tiles=nt,
            plane_flags=int(plane_flags), target=t_code,
            dual_enabled=1 if dual_enabled else 0, dual_mode=d_code,
            wet_enabled=1 if (wet_enabled and t_code != 2) else 0,
            wet_radius=max(1, min(min(32, ts), int(wet_radius))),
            wet_strength=float(wet_strength), wet_darken=float(wet_darken), wet_ridge=float(wet_ridge),
            constant_opacity=float(constant_opacity), mask_value=float(mask_value),
            dither_8bit=1 if dither_8bit else 0, dither_seed=int(dither_seed) & 0xFFFFFFFF,
            channels=ch_mask,
        )
        bcode = _base.BACKEND_CODES.get(req, 0)
        rc = lib.angelo_gpu_sim_pbr_stroke_resolve(
            ctypes.byref(desc), c_tiles,
            nb_arr.ctypes.data_as(_c_i32_p) if nb_arr is not None else _c_i32_p(),
            in_c, in_r, out_c, out_r, bcode,
        )
        if rc > 0:
            return _base.BACKEND_NAMES.get(rc, "CPU")
        _LOG.warning("angelo_gpu_sim_pbr_stroke_resolve returned rc=%d (req=%s); falling back to NumPy", rc, req)

    return _np_fb.run_pbr_stroke_resolve_numpy(
        tiles, neighbors, layer_rgba_in, layer_rmh_in, layer_rgba_out, layer_rmh_out,
        resolution=resolution, tile_size=ts, plane_flags=plane_flags, target=target,
        channels=ch_mask, dual_enabled=dual_enabled, dual_mode=dual_mode,
        wet_enabled=wet_enabled, wet_radius=wet_radius, wet_strength=wet_strength,
        wet_darken=wet_darken, wet_ridge=wet_ridge, constant_opacity=constant_opacity,
        mask_value=mask_value, dither_8bit=dither_8bit, dither_seed=dither_seed,
    )
