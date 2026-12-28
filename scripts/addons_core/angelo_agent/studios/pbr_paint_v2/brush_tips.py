# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic procedural brush tip generators & bounded LRU uint16 mip pyramids."""

from collections import OrderedDict
from dataclasses import dataclass
import numpy as np

from .engine import evaluate_procedural_pattern_2d, generate_alpha_stencil

_MAX_TIP_MIP_ENTRIES = 64


@dataclass
class TipMipSet:
    tip_id: str
    analytic: bool
    mips: list  # list of contiguous uint16 2D arrays (h, w), mip 0 largest <= 2048
    flat_u16: np.ndarray
    mip_w: list
    mip_h: list
    mip_offsets: list


_TIP_MIP_CACHE = OrderedDict()


def clear_tip_mip_cache():
    _TIP_MIP_CACHE.clear()


def _generate_builtin_tip_f32(tip_id, size=128):
    """Generate clean [0, 1] coverage masks for built-in painterly tips and procedural stencils."""
    tid = str(tip_id or "ROUND_SOFT").upper()
    if tid in ("SQUARE_CHISEL", "GRUNGE_SPATTER", "CRACK_STAMP", "RIVET_BOLT", "STITCH_SEAM", "BARK_GRAIN", "FABRIC_WEAVE"):
        return generate_alpha_stencil(tid, size, size, angle_rad=0.0, hardness=0.55, seed=7)
    lin = np.linspace(-1.0, 1.0, size, dtype=np.float32)
    yy, xx = np.meshgrid(lin, lin, indexing="ij")
    u, v = xx * 0.5 + 0.5, yy * 0.5 + 0.5
    r = np.sqrt(xx * xx + yy * yy)
    circle = np.clip((1.0 - r) / 0.35, 0.0, 1.0)
    circle = circle * circle * (3.0 - 2.0 * circle)
    if tid == "CHALK_BLOCK":
        box = np.clip((1.0 - np.maximum(np.abs(xx) * 1.05, np.abs(yy) * 1.35)) / 0.22, 0.0, 1.0)
        grain = evaluate_procedural_pattern_2d("PERLIN_FBM", u, v, scale=14.0, seed=19)
        fine = evaluate_procedural_pattern_2d("CONCRETE_PORES", u, v, scale=11.0, seed=31)
        return np.clip(box * np.clip((grain * 0.7 + fine * 0.5 - 0.18) * 1.8, 0.0, 1.0), 0.0, 1.0).astype(np.float32)
    if tid == "ROUGH_BRISTLE":
        streaks = evaluate_procedural_pattern_2d("BRUSHED_METAL", v, u, scale=9.0, seed=43)
        n2 = evaluate_procedural_pattern_2d("PERLIN_FBM", u, v, scale=16.0, seed=53)
        bristles = np.clip((streaks * 0.75 + n2 * 0.35 - 0.25) * 2.2, 0.0, 1.0)
        return np.clip(circle * bristles, 0.0, 1.0).astype(np.float32)
    if tid == "CROSSHATCH":
        s1 = np.abs(np.sin((xx * 0.7 + yy * 0.7) * 20.0))
        s2 = np.abs(np.sin((xx * 0.7 - yy * 0.7) * 20.0))
        lines = np.clip((np.maximum(s1, s2) - 0.62) * 3.5, 0.0, 1.0)
        return np.clip(circle * lines, 0.0, 1.0).astype(np.float32)
    if tid == "SOFT_CHARCOAL":
        fbm = evaluate_procedural_pattern_2d("PERLIN_FBM", u, v, scale=10.0, seed=67)
        soft = np.clip(1.0 - r * 1.05, 0.0, 1.0) ** 1.4
        return np.clip(soft * np.clip((fbm - 0.15) * 1.5, 0.0, 1.0), 0.0, 1.0).astype(np.float32)
    if tid == "WATERCOLOR_BLOB":
        warp = evaluate_procedural_pattern_2d("PERLIN_FBM", u, v, scale=4.0, seed=83)
        rw = r + (warp - 0.5) * 0.32
        m = np.clip((0.92 - rw) / 0.25, 0.0, 1.0)
        return (m * m * (3.0 - 2.0 * m)).astype(np.float32)
    if tid == "SKIN_PORE":
        vor = evaluate_procedural_pattern_2d("VORONOI_CELLS", u, v, scale=7.0, seed=97)
        dots = np.clip((vor - 0.62) * 3.8, 0.0, 1.0)
        return np.clip(circle * dots, 0.0, 1.0).astype(np.float32)
    return circle.astype(np.float32)


def build_tip_mips_u16(tip_id, cov_u16_or_f32=None, *, analytic=False):
    """Build box-filtered uint16 mip pyramid (max dim 2048) with bounded LRU caching."""
    tid = str(tip_id or "ROUND_SOFT")
    if analytic or (cov_u16_or_f32 is None and tid.upper() == "ROUND_SOFT"):
        return TipMipSet("ROUND_SOFT", True, [], np.zeros(1, dtype=np.uint16), [0], [0], [0])
    cache_key = tid if (cov_u16_or_f32 is None or tid.startswith("tip:")) else None
    if cache_key and cache_key in _TIP_MIP_CACHE:
        _TIP_MIP_CACHE.move_to_end(cache_key)
        return _TIP_MIP_CACHE[cache_key]
    if cov_u16_or_f32 is None:
        arr = np.round(np.clip(_generate_builtin_tip_f32(tid, 128), 0.0, 1.0) * 65535.0).astype(np.uint16)
    else:
        a = np.asarray(cov_u16_or_f32)
        if a.dtype == np.uint16:
            arr = np.ascontiguousarray(a)
        else:
            arr = np.round(np.clip(a.astype(np.float32), 0.0, 1.0) * 65535.0).astype(np.uint16)
    while max(arr.shape[:2]) > 2048:
        h, w = arr.shape[:2]
        nh, nw = max(1, h // 2), max(1, w // 2)
        crop = arr[:nh * 2, :nw * 2].astype(np.uint32)
        arr = ((crop[0::2, 0::2] + crop[0::2, 1::2] + crop[1::2, 0::2] + crop[1::2, 1::2] + 2) // 4).astype(np.uint16)
    mips = [np.ascontiguousarray(arr, dtype=np.uint16)]
    cur = mips[0]
    while len(mips) < 12 and (cur.shape[0] > 4 or cur.shape[1] > 4):
        h, w = cur.shape[:2]
        nh, nw = max(1, h // 2), max(1, w // 2)
        y1 = np.minimum(np.arange(nh) * 2 + 1, h - 1)
        x1 = np.minimum(np.arange(nw) * 2 + 1, w - 1)
        y0 = np.arange(nh) * 2
        x0 = np.arange(nw) * 2
        c32 = cur.astype(np.uint32)
        nxt = ((c32[np.ix_(y0, x0)] + c32[np.ix_(y0, x1)] + c32[np.ix_(y1, x0)] + c32[np.ix_(y1, x1)] + 2) // 4).astype(np.uint16)
        mips.append(np.ascontiguousarray(nxt, dtype=np.uint16))
        cur = nxt
    offsets, mw, mh = [], [], []
    off = 0
    for m in mips:
        mh.append(int(m.shape[0]))
        mw.append(int(m.shape[1]))
        offsets.append(off)
        off += int(m.size)
    flat = np.concatenate([m.ravel() for m in mips]).astype(np.uint16)
    out = TipMipSet(tid, False, mips, flat, mw, mh, offsets)
    if cache_key:
        _TIP_MIP_CACHE[cache_key] = out
        while len(_TIP_MIP_CACHE) > _MAX_TIP_MIP_ENTRIES:
            _TIP_MIP_CACHE.popitem(last=False)
    return out


def choose_mip(tip_set, diameter_px):
    if tip_set.analytic or not tip_set.mips:
        return 0
    d = max(1.0, float(diameter_px))
    best = 0
    for idx, (w, h) in enumerate(zip(tip_set.mip_w, tip_set.mip_h)):
        if max(w, h) >= d:
            best = idx
        else:
            break
    return best
