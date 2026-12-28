# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 3D PBR Painter v2 Engine: 128x128 Dirty-Tile GPU/C++ Compositor, Smart Masks, Triplanar & Stencils."""

from collections import OrderedDict
import math
import time

import numpy as np

from ... import gpu_sim_v40_bridge

TILE_SIZE = 128


class DirtyTileTracker:
    """Tracks dirty 128x128 tile coordinates + warm float32 composite buffers per (object, UDIM tile)."""

    def __init__(self, tile_size=TILE_SIZE, max_cached_canvases=4):
        self.tile_size = int(tile_size)
        self.max_cached_canvases = max(1, int(max_cached_canvases))
        self._dirty = {}       # key -> set[(tx, ty)]
        self._buffers = OrderedDict()  # key -> {"res": int, "color": ..., "rough": ..., "metal": ..., "height": ..., "normal": ...}

    def tiles_for_bbox(self, x0, y0, x1, y1, res):
        ts = self.tile_size
        n_tiles = max(1, (int(res) + ts - 1) // ts)
        tx0 = max(0, min(n_tiles - 1, int(x0) // ts))
        tx1 = max(0, min(n_tiles - 1, max(0, int(x1) - 1) // ts))
        ty0 = max(0, min(n_tiles - 1, int(y0) // ts))
        ty1 = max(0, min(n_tiles - 1, max(0, int(y1) - 1) // ts))
        return [(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]

    def mark_bbox(self, key, x0, y0, x1, y1, res):
        tiles = self.tiles_for_bbox(x0, y0, x1, y1, res)
        self._dirty.setdefault(key, set()).update(tiles)
        return tiles

    def mark_tiles(self, key, tiles):
        self._dirty.setdefault(key, set()).update((int(tx), int(ty)) for tx, ty in tiles)

    def mark_all(self, key, res):
        ts = self.tile_size
        n_tiles = max(1, (int(res) + ts - 1) // ts)
        self._dirty[key] = {(tx, ty) for ty in range(n_tiles) for tx in range(n_tiles)}

    def consume(self, key, res):
        tiles = self._dirty.pop(key, None)
        if not tiles:
            ts = self.tile_size
            n_tiles = max(1, (int(res) + ts - 1) // ts)
            return [(tx, ty) for ty in range(n_tiles) for tx in range(n_tiles)]
        return sorted(tiles)

    def get_or_alloc_buffers(self, key, res):
        hit = self._buffers.get(key)
        if hit is not None and hit["res"] == int(res):
            self._buffers.move_to_end(key)
            return hit, False
        while len(self._buffers) >= self.max_cached_canvases:
            self._buffers.popitem(last=False)
        r = int(res)
        nrm = np.zeros((r, r, 3), dtype=np.float32)
        nrm[..., 0], nrm[..., 1], nrm[..., 2] = 0.5, 0.5, 1.0
        bufs = {
            "res": r,
            "color": np.full((r, r, 3), (0.55, 0.55, 0.58), dtype=np.float32),
            "rough": np.full((r, r), 0.50, dtype=np.float32),
            "metal": np.zeros((r, r), dtype=np.float32),
            "height": np.full((r, r), 0.50, dtype=np.float32),
            "normal": nrm,
        }
        self._buffers[key] = bufs
        return bufs, True

    def invalidate(self, key_prefix=None):
        if key_prefix is None:
            self._dirty.clear()
            self._buffers.clear()
            return
        for k in [k for k in self._dirty if str(k).startswith(str(key_prefix))]:
            self._dirty.pop(k, None)
        for k in [k for k in self._buffers if str(k).startswith(str(key_prefix))]:
            self._buffers.pop(k, None)


_GLOBAL_DIRTY_TRACKER = DirtyTileTracker()


def _value_noise_2d(u, v, freq, seed=0):
    """Fast vectorized deterministic 2D gradient/value noise in [0, 1]."""
    x = u * float(freq) + float(seed) * 13.7
    y = v * float(freq) + float(seed) * 29.3
    ix = np.floor(x).astype(np.int64)
    iy = np.floor(y).astype(np.int64)
    fx = (x - ix).astype(np.float32)
    fy = (y - iy).astype(np.float32)
    sx = fx * fx * (3.0 - 2.0 * fx)
    sy = fy * fy * (3.0 - 2.0 * fy)

    s_u = np.uint64(int(seed) & 0xFFFFFFFF)

    def _h(a, b):
        au = a.astype(np.uint64)
        bu = b.astype(np.uint64)
        n = (au * np.uint64(374761393) + bu * np.uint64(668265263) + s_u * np.uint64(1442695041)) & np.uint64(0x7FFFFFFF)
        n = ((n ^ (n >> np.uint64(13))) * np.uint64(1274126177)) & np.uint64(0x7FFFFFFF)
        return ((n ^ (n >> np.uint64(16))) & np.uint64(0xFFFF)).astype(np.float32) / 65535.0

    n00 = _h(ix, iy)
    n10 = _h(ix + 1, iy)
    n01 = _h(ix, iy + 1)
    n11 = _h(ix + 1, iy + 1)
    nx0 = n00 + (n10 - n00) * sx
    nx1 = n01 + (n11 - n01) * sx
    return nx0 + (nx1 - nx0) * sy


def evaluate_procedural_pattern_2d(pattern, u, v, *, scale=6.0, seed=7):
    """Evaluate 8 real procedural PBR patterns over 2D coordinates ``u, v`` -> float32 in [0, 1]."""
    pat = str(pattern or "PERLIN_FBM").upper()
    sc = max(0.5, float(scale))
    if pat == "PERLIN_FBM":
        acc = (
            0.52 * _value_noise_2d(u, v, sc, seed)
            + 0.28 * _value_noise_2d(u, v, sc * 2.03, seed + 11)
            + 0.14 * _value_noise_2d(u, v, sc * 4.07, seed + 23)
            + 0.06 * _value_noise_2d(u, v, sc * 8.11, seed + 37)
        )
        return np.clip(acc, 0.0, 1.0).astype(np.float32)
    if pat == "VORONOI_CELLS":
        gx = u * sc
        gy = v * sc
        ix = np.floor(gx)
        iy = np.floor(gy)
        best = np.full_like(gx, 9.0, dtype=np.float32)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                cx = ix + dx
                cy = iy + dy
                h1 = np.mod(np.sin(cx * 127.1 + cy * 311.7 + seed) * 43758.5453, 1.0)
                h2 = np.mod(np.sin(cx * 269.5 + cy * 183.3 + seed * 1.7) * 43758.5453, 1.0)
                d2 = (gx - (cx + h1)) ** 2 + (gy - (cy + h2)) ** 2
                best = np.minimum(best, d2)
        return np.clip(1.0 - np.sqrt(best), 0.0, 1.0).astype(np.float32)
    if pat == "BRUSHED_METAL":
        streak = _value_noise_2d(u * 0.22, v * 6.5, sc, seed)
        fine = _value_noise_2d(u * 0.5, v * 14.0, sc * 2.0, seed + 5)
        return np.clip(0.65 * streak + 0.35 * fine, 0.0, 1.0).astype(np.float32)
    if pat == "WOOD_GRAIN":
        warp = _value_noise_2d(u, v, sc * 0.7, seed) * 0.35
        rings = np.sin((u * sc * 3.2 + warp * 8.0) * math.pi)
        fiber = _value_noise_2d(u * 3.0, v * 0.35, sc * 2.0, seed + 13)
        return np.clip(0.5 + 0.35 * rings + 0.15 * (fiber - 0.5), 0.0, 1.0).astype(np.float32)
    if pat == "FABRIC_WEAVE":
        fu = np.floor(u * sc * 4.0).astype(np.int32)
        fv = np.floor(v * sc * 4.0).astype(np.int32)
        su = np.sin(u * sc * 4.0 * math.pi) ** 2
        sv = np.sin(v * sc * 4.0 * math.pi) ** 2
        parity = ((fu + fv) & 1) == 0
        weave = np.where(parity, 0.35 + 0.65 * su, 0.35 + 0.65 * sv)
        return np.clip(weave, 0.0, 1.0).astype(np.float32)
    if pat == "CONCRETE_PORES":
        fbm = 0.6 * _value_noise_2d(u, v, sc, seed) + 0.4 * _value_noise_2d(u, v, sc * 3.1, seed + 9)
        pores = _value_noise_2d(u, v, sc * 9.0, seed + 41)
        pits = np.where(pores < 0.14, pores * 2.0, 1.0)
        return np.clip(fbm * pits, 0.0, 1.0).astype(np.float32)
    if pat == "SCRATCHES":
        a1 = _value_noise_2d((u * 0.8 + v * 0.6) * 0.3, (-u * 0.6 + v * 0.8) * 9.0, sc, seed)
        a2 = _value_noise_2d((u * 0.5 - v * 0.86) * 0.35, (u * 0.86 + v * 0.5) * 8.0, sc * 1.2, seed + 19)
        s = np.maximum(np.clip((a1 - 0.72) * 3.5, 0.0, 1.0), np.clip((a2 - 0.74) * 3.8, 0.0, 1.0))
        return np.clip(s, 0.0, 1.0).astype(np.float32)
    if pat == "HEX_TILES":
        x = u * sc * 2.0
        y = v * sc * 2.0 * 1.1547
        row = np.floor(y)
        col = np.floor(x + 0.5 * np.mod(row, 2.0))
        fx = np.abs(np.mod(x + 0.5 * np.mod(row, 2.0), 1.0) - 0.5)
        fy = np.abs(np.mod(y, 1.0) - 0.5)
        edge = np.maximum(fx * 1.732 + fy, fy * 2.0)
        return np.clip(1.0 - np.clip((edge - 0.78) * 6.0, 0.0, 1.0) + 0.04 * np.mod(col + row, 2.0), 0.0, 1.0).astype(np.float32)
    return _value_noise_2d(u, v, sc, seed).astype(np.float32)


def evaluate_procedural_layer(pattern, res, *, scale=6.0, seed=7, world_pos=None, world_nrm=None, triplanar=False):
    """Evaluate a procedural PBR texture, using seam-free 3D Triplanar projection when world maps are present."""
    r = int(res)
    if triplanar and world_pos is not None and world_nrm is not None:
        # World-normal weighted triplanar blend (eliminates UV seams on curved & organic meshes!)
        nw = np.abs(world_nrm.astype(np.float32)) ** 4.0
        wsum = np.maximum(1e-5, nw[..., 0] + nw[..., 1] + nw[..., 2])
        wx, wy, wz = nw[..., 0] / wsum, nw[..., 1] / wsum, nw[..., 2] / wsum
        px, py, pz = world_pos[..., 0], world_pos[..., 1], world_pos[..., 2]
        tx = evaluate_procedural_pattern_2d(pattern, py, pz, scale=scale, seed=seed)
        ty = evaluate_procedural_pattern_2d(pattern, px, pz, scale=scale, seed=seed + 3)
        tz = evaluate_procedural_pattern_2d(pattern, px, py, scale=scale, seed=seed + 7)
        return np.clip(tx * wx + ty * wy + tz * wz, 0.0, 1.0).astype(np.float32)
    lin = np.linspace(0.0, 1.0, r, dtype=np.float32)
    v, u = np.meshgrid(lin, lin, indexing="ij")
    return evaluate_procedural_pattern_2d(pattern, u, v, scale=scale, seed=seed)


def generate_alpha_stencil(stencil_name, h, w, *, angle_rad=0.0, hardness=0.55, seed=7):
    """Generate a deterministic [0, 1] alpha brush stencil mask of shape ``(h, w)``."""
    st = str(stencil_name or "ROUND_SOFT").upper()
    ys = np.linspace(-1.0, 1.0, max(1, int(h)), dtype=np.float32)
    xs = np.linspace(-1.0, 1.0, max(1, int(w)), dtype=np.float32)
    yy, xx = np.meshgrid(ys, xs, indexing="ij")
    ca, sa = math.cos(float(angle_rad)), math.sin(float(angle_rad))
    rx = xx * ca + yy * sa
    ry = -xx * sa + yy * ca
    rad = np.sqrt(rx * rx + ry * ry)
    inner = max(0.0, min(0.99, float(hardness)))
    soft_circle = np.clip((1.0 - rad) / max(1e-4, 1.0 - inner), 0.0, 1.0)
    soft_circle = soft_circle * soft_circle * (3.0 - 2.0 * soft_circle)

    if st == "ROUND_SOFT":
        return soft_circle.astype(np.float32)
    if st == "SQUARE_CHISEL":
        box = np.maximum(np.abs(rx), np.abs(ry))
        m = np.clip((1.0 - box) / max(1e-4, 1.0 - inner), 0.0, 1.0)
        return (m * m * (3.0 - 2.0 * m)).astype(np.float32)
    if st == "GRUNGE_SPATTER":
        n = evaluate_procedural_pattern_2d("PERLIN_FBM", rx * 0.5 + 0.5, ry * 0.5 + 0.5, scale=7.0, seed=seed)
        return np.clip(soft_circle * np.clip((n - 0.32) * 2.2, 0.0, 1.0), 0.0, 1.0).astype(np.float32)
    if st == "CRACK_STAMP":
        v = evaluate_procedural_pattern_2d("VORONOI_CELLS", rx * 0.5 + 0.5, ry * 0.5 + 0.5, scale=4.5, seed=seed)
        cracks = np.clip((0.36 - v) * 4.5, 0.0, 1.0)
        return np.clip(soft_circle * cracks, 0.0, 1.0).astype(np.float32)
    if st == "RIVET_BOLT":
        cap = np.clip(1.0 - np.abs(rad - 0.65) * 6.0, 0.0, 1.0)
        dome = np.clip((0.55 - rad) * 3.5, 0.0, 1.0)
        slot = np.where((np.abs(ry) < 0.09) & (np.abs(rx) < 0.42), 0.25, 1.0)
        return np.clip(np.maximum(cap * 0.7, dome * slot), 0.0, 1.0).astype(np.float32)
    if st == "STITCH_SEAM":
        dashes = (np.sin(rx * 18.0) > 0.15).astype(np.float32)
        band = np.clip(1.0 - np.abs(ry) * 7.0, 0.0, 1.0)
        return np.clip(soft_circle * dashes * band, 0.0, 1.0).astype(np.float32)
    if st == "BARK_GRAIN":
        wg = evaluate_procedural_pattern_2d("WOOD_GRAIN", rx * 0.5 + 0.5, ry * 0.5 + 0.5, scale=5.0, seed=seed)
        return np.clip(soft_circle * wg, 0.0, 1.0).astype(np.float32)
    if st == "FABRIC_WEAVE":
        fw = evaluate_procedural_pattern_2d("FABRIC_WEAVE", rx * 0.5 + 0.5, ry * 0.5 + 0.5, scale=6.0, seed=seed)
        return np.clip(soft_circle * fw, 0.0, 1.0).astype(np.float32)
    return soft_circle.astype(np.float32)


def _numpy_height_blend_factor(dst_h, src_h, raw_alpha, contrast=0.15):
    """Exact height-lerp blend factor matching our C++/Metal/CUDA HEIGHT_BLEND kernel."""
    c = max(0.01, float(contrast))
    ma = np.maximum(src_h + raw_alpha, dst_h + (1.0 - raw_alpha)) - c
    b1 = np.maximum(src_h + raw_alpha - ma, 0.0)
    b2 = np.maximum(dst_h + (1.0 - raw_alpha) - ma, 0.0)
    return np.clip(b1 / np.maximum(1e-5, b1 + b2), 0.0, 1.0)


def composite_dirty_tiles_v2(
    resolution,
    layers,
    *,
    dirty_tiles=None,
    curv=None,
    ao=None,
    thick=None,
    world_up=None,
    world_pos=None,
    world_nrm=None,
    mat_id_rgb=None,
    paint_loader=None,
    buffers=None,
    normal_strength=2.5,
    backend="AUTO",
):
    """Composite PBR layers on only the specified 128x128 ``dirty_tiles`` using native GPU/C++ or NumPy fallback.

    Returns ``(color_rgb, rough, metal, height, normal_rgb, stats_dict)``.
    """
    t0 = time.perf_counter()
    res = int(resolution)
    ts = TILE_SIZE
    n_tiles = max(1, (res + ts - 1) // ts)
    if dirty_tiles is None:
        tile_list = [(tx, ty) for ty in range(n_tiles) for tx in range(n_tiles)]
    else:
        tile_list = sorted({(max(0, min(n_tiles - 1, int(tx))), max(0, min(n_tiles - 1, int(ty)))) for tx, ty in dirty_tiles})
    if not tile_list:
        tile_list = [(0, 0)]

    if buffers is not None and buffers.get("res") == res:
        col, rgh, mtl, hgt, nrm = buffers["color"], buffers["rough"], buffers["metal"], buffers["height"], buffers["normal"]
    else:
        col = np.full((res, res, 3), (0.55, 0.55, 0.58), dtype=np.float32)
        rgh = np.full((res, res), 0.50, dtype=np.float32)
        mtl = np.zeros((res, res), dtype=np.float32)
        hgt = np.full((res, res), 0.50, dtype=np.float32)
        nrm = np.zeros((res, res, 3), dtype=np.float32)
        nrm[..., 0], nrm[..., 1], nrm[..., 2] = 0.5, 0.5, 1.0

    visible_layers = [lay for lay in (layers or ()) if lay.get("visible", True)]
    if not visible_layers:
        # Reset dirty regions cleanly to default base values so hiding all layers never leaves stale paint!
        for tx, ty in tile_list:
            x0, y0 = tx * ts, ty * ts
            x1, y1 = min(res, x0 + ts), min(res, y0 + ts)
            col[y0:y1, x0:x1] = (0.55, 0.55, 0.58)
            rgh[y0:y1, x0:x1] = 0.50
            mtl[y0:y1, x0:x1] = 0.0
            hgt[y0:y1, x0:x1] = 0.50
            nrm[y0:y1, x0:x1] = (0.5, 0.5, 1.0)
        return col, rgh, mtl, hgt, nrm, {
            "backend": "RESET_DEFAULT", "dirty_tiles": len(tile_list), "total_tiles": n_tiles * n_tiles,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    # Check whether every visible layer can run directly inside our native C++17 / Metal / CUDA / HIP / oneAPI kernel.
    # For interactive partial-tile updates containing PROCEDURAL layers, route directly to our tile-cropped NumPy
    # path so we evaluate procedural noise ONLY on dirty tiles (O(dirty_tiles) instead of full 4K allocation!).
    has_procedural = any(str(lay.get("layer_type") or "FILL").upper() == "PROCEDURAL" for lay in visible_layers)
    is_partial_roi = len(tile_list) * 4 < (n_tiles * n_tiles)
    can_native = not (has_procedural and is_partial_roi)
    native_layers = []
    paint_rgba_slots = []
    paint_rmh_slots = []

    if can_native:
        for lay in visible_layers:
            ltype = str(lay.get("layer_type") or "FILL").upper()
            msrc = str(lay.get("mask_source") or "NONE").upper()
            if ltype == "ADJUSTMENT" or msrc == "MATERIAL_ID":
                can_native = False
                break
            slot_idx = -1
            has_rgba = False
            has_rmh = False
            bc = lay.get("base_color", [0.55, 0.55, 0.58, 1.0])
            r_val = float(lay.get("roughness", 0.5))
            m_val = float(lay.get("metallic", 0.0))
            h_val = 0.5 + 0.5 * float(lay.get("height_offset", 0.0))

            painted_mask = None
            if lay.get("mask_image") and paint_loader is not None:
                pm = paint_loader(lay["mask_image"], res)
                if pm is not None:
                    painted_mask = pm[..., 0]

            if ltype == "PAINT" and lay.get("paint_image") and paint_loader is not None:
                p_arr = paint_loader(lay["paint_image"], res)
                if p_arr is not None:
                    p_copy = p_arr.copy()
                    if painted_mask is not None:
                        p_copy[..., 3] *= painted_mask
                    slot_idx = len(paint_rgba_slots)
                    paint_rgba_slots.append(p_copy)
                    has_rgba = True
                    rmh_arr = paint_loader(lay["paint_rmh_image"], res) if lay.get("paint_rmh_image") else None
                    if rmh_arr is not None:
                        paint_rmh_slots.append(rmh_arr.copy())
                        has_rmh = True
                    else:
                        dummy_rmh = np.empty((res, res, 4), dtype=np.float32)
                        dummy_rmh[..., 0], dummy_rmh[..., 1], dummy_rmh[..., 2], dummy_rmh[..., 3] = r_val, m_val, h_val, 1.0
                        paint_rmh_slots.append(dummy_rmh)
            elif ltype == "PROCEDURAL":
                pat = evaluate_procedural_layer(
                    lay.get("procedural_pattern") or "PERLIN_FBM",
                    res,
                    scale=float(lay.get("procedural_scale", 6.0)),
                    seed=int(lay.get("seed", 7)),
                    world_pos=world_pos,
                    world_nrm=world_nrm,
                    triplanar=bool(lay.get("triplanar", False)),
                )
                p_rgba = np.ones((res, res, 4), dtype=np.float32)
                p_rgba[..., 0] = float(bc[0]) * (0.65 + 0.35 * pat)
                p_rgba[..., 1] = float(bc[1]) * (0.65 + 0.35 * pat)
                p_rgba[..., 2] = float(bc[2]) * (0.65 + 0.35 * pat)
                p_rgba[..., 3] = painted_mask if painted_mask is not None else 1.0
                p_rmh = np.ones((res, res, 4), dtype=np.float32)
                p_rmh[..., 0] = np.clip(r_val + (pat - 0.5) * 0.18, 0.02, 1.0)
                p_rmh[..., 1] = m_val
                p_rmh[..., 2] = np.clip(h_val + (pat - 0.5) * 0.25, 0.0, 1.0)
                slot_idx = len(paint_rgba_slots)
                paint_rgba_slots.append(p_rgba)
                paint_rmh_slots.append(p_rmh)
                has_rgba = True
                has_rmh = True
            elif painted_mask is not None:
                p_rgba = np.empty((res, res, 4), dtype=np.float32)
                p_rgba[..., 0], p_rgba[..., 1], p_rgba[..., 2] = float(bc[0]), float(bc[1]), float(bc[2])
                p_rgba[..., 3] = painted_mask
                dummy_rmh = np.empty((res, res, 4), dtype=np.float32)
                dummy_rmh[..., 0], dummy_rmh[..., 1], dummy_rmh[..., 2], dummy_rmh[..., 3] = r_val, m_val, h_val, 1.0
                slot_idx = len(paint_rgba_slots)
                paint_rgba_slots.append(p_rgba)
                paint_rmh_slots.append(dummy_rmh)
                has_rgba = True

            if len(paint_rgba_slots) > 16:
                can_native = False
                break

            native_layers.append({
                "blend_mode": str(lay.get("blend_mode") or "MIX").upper(),
                "mask_source": msrc,
                "mask_invert": bool(lay.get("mask_invert", False)),
                "has_paint_rgba": has_rgba,
                "has_paint_rmh": has_rmh,
                "paint_slot": slot_idx,
                "opacity": float(lay.get("opacity", 1.0)),
                "mask_threshold": float(lay.get("mask_threshold", 0.52)),
                "mask_contrast": float(lay.get("mask_contrast", 1.5)),
                "base_rgb": (float(bc[0]), float(bc[1]), float(bc[2])),
                "roughness": r_val,
                "metallic": m_val,
                "height_val": h_val,
                "height_blend_contrast": float(lay.get("height_blend_contrast", 0.15)),
            })

    if can_native and native_layers and len(native_layers) <= 32 and len(paint_rgba_slots) <= 16:
        p_stack = np.stack(paint_rgba_slots, axis=0) if paint_rgba_slots else None
        r_stack = np.stack(paint_rmh_slots, axis=0) if paint_rmh_slots else None
        nat = gpu_sim_v40_bridge.run_pbr_dirty_tiles_native(
            res,
            np.array(tile_list, dtype=np.int32),
            native_layers,
            tile_size=ts,
            normal_strength=float(normal_strength),
            curv_map=curv,
            ao_map=ao,
            thick_map=thick,
            world_up_map=world_up,
            paint_rgba_stack=p_stack,
            paint_rmh_stack=r_stack,
            inout_color_rgb=col,
            inout_rough=rgh,
            inout_metal=mtl,
            inout_height=hgt,
            inout_normal_rgb=nrm,
            backend=backend,
        )
        if nat is not None:
            col, rgh, mtl, hgt, nrm, bname = nat
            return col, rgh, mtl, hgt, nrm, {
                "backend": bname,
                "dirty_tiles": len(tile_list),
                "total_tiles": n_tiles * n_tiles,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            }

    # Vectorized NumPy tile-cropped fallback (also handles MATERIAL_ID & ADJUSTMENT layers cleanly).
    for tx, ty in tile_list:
        x0, y0 = tx * ts, ty * ts
        x1, y1 = min(res, x0 + ts), min(res, y0 + ts)
        tw, th = x1 - x0, y1 - y0
        c_sub = np.full((th, tw, 3), (0.55, 0.55, 0.58), dtype=np.float32)
        r_sub = np.full((th, tw), 0.50, dtype=np.float32)
        m_sub = np.zeros((th, tw), dtype=np.float32)
        h_sub = np.full((th, tw), 0.50, dtype=np.float32)

        for li, lay in enumerate(visible_layers):
            msrc = str(lay.get("mask_source") or "NONE").upper()
            thresh = float(np.clip(float(lay.get("mask_threshold", 0.52)), 0.0, 1.0))
            contrast = max(0.05, float(lay.get("mask_contrast", 1.5)))
            if msrc in {"CURVATURE_EDGES", "EDGE_WEAR"} and curv is not None:
                mask = np.clip((curv[y0:y1, x0:x1] - thresh) * contrast / max(0.05, 1.0 - thresh), 0.0, 1.0)
            elif msrc in {"AO_CAVITY", "GRUNGE"} and ao is not None:
                mask = np.clip((thresh - ao[y0:y1, x0:x1]) * contrast / max(0.05, thresh), 0.0, 1.0)
            elif msrc == "THICKNESS" and thick is not None:
                mask = np.clip(thick[y0:y1, x0:x1] * contrast, 0.0, 1.0)
            elif msrc in {"DUST", "WORLD_UP"} and world_up is not None:
                mask = np.clip((world_up[y0:y1, x0:x1] - thresh) * contrast / max(0.05, 1.0 - thresh), 0.0, 1.0)
            elif msrc == "DRIP" and curv is not None:
                xs_t = np.arange(x0, x1, dtype=np.float32)[None, :]
                ys_t = (np.arange(y0, y1, dtype=np.float32) / float(max(1, res - 1)))[:, None]
                streak = 0.5 + 0.5 * np.sin(xs_t * 0.23 + float(li) * 1.7)
                mask = np.clip(
                    ((curv[y0:y1, x0:x1] - thresh * 0.85) * (1.0 - 0.35 * ys_t) * (0.65 + 0.35 * streak)) * contrast,
                    0.0, 1.0,
                )
            elif msrc == "MATERIAL_ID" and mat_id_rgb is not None:
                tgt_c = np.array(lay.get("material_id_color", [0.88, 0.28, 0.24, 1.0])[:3], dtype=np.float32)
                dist = np.linalg.norm(mat_id_rgb[y0:y1, x0:x1] - tgt_c[None, None, :], axis=-1)
                mask = np.clip(1.0 - dist / max(0.05, 1.0 - thresh), 0.0, 1.0)
            else:
                mask = np.ones((th, tw), dtype=np.float32)

            if lay.get("mask_image") and paint_loader is not None:
                pm = paint_loader(lay["mask_image"], res)
                if pm is not None:
                    mask = mask * pm[y0:y1, x0:x1, 0]
            if lay.get("mask_invert"):
                mask = 1.0 - mask

            ltype = str(lay.get("layer_type") or "FILL").upper()
            opac = float(lay.get("opacity", 1.0))
            bmode = str(lay.get("blend_mode") or "MIX").upper()
            bc = np.array(lay.get("base_color", [0.55, 0.55, 0.58])[:3], dtype=np.float32)
            src_r = float(lay.get("roughness", 0.5))
            src_m = float(lay.get("metallic", 0.0))
            src_h = 0.5 + 0.5 * float(lay.get("height_offset", 0.0))

            if ltype == "PAINT" and lay.get("paint_image") and paint_loader is not None:
                pa_full = paint_loader(lay["paint_image"], res)
                if pa_full is not None:
                    pa = pa_full[y0:y1, x0:x1]
                    mask = mask * pa[..., 3]
                    src_c = pa[..., :3]
                    if lay.get("paint_rmh_image"):
                        rm_full = paint_loader(lay["paint_rmh_image"], res)
                        if rm_full is not None:
                            rm = rm_full[y0:y1, x0:x1]
                            src_r, src_m, src_h = rm[..., 0], rm[..., 1], rm[..., 2]
                else:
                    src_c = np.broadcast_to(bc[None, None, :], (th, tw, 3))
            elif ltype == "PROCEDURAL":
                wp_s = world_pos[y0:y1, x0:x1] if world_pos is not None else None
                wn_s = world_nrm[y0:y1, x0:x1] if world_nrm is not None else None
                if bool(lay.get("triplanar")) and wp_s is not None and wn_s is not None:
                    pat = evaluate_procedural_layer(
                        lay.get("procedural_pattern") or "PERLIN_FBM",
                        max(tw, th), scale=float(lay.get("procedural_scale", 6.0)),
                        seed=int(lay.get("seed", 7)), world_pos=wp_s, world_nrm=wn_s, triplanar=True,
                    )
                else:
                    u_s = np.linspace(x0 / max(1, res - 1), (x1 - 1) / max(1, res - 1), tw, dtype=np.float32)
                    v_s = np.linspace(y0 / max(1, res - 1), (y1 - 1) / max(1, res - 1), th, dtype=np.float32)
                    vg, ug = np.meshgrid(v_s, u_s, indexing="ij")
                    pat = evaluate_procedural_pattern_2d(
                        lay.get("procedural_pattern") or "PERLIN_FBM", ug, vg,
                        scale=float(lay.get("procedural_scale", 6.0)), seed=int(lay.get("seed", 7)),
                    )
                src_c = bc[None, None, :] * (0.65 + 0.35 * pat[..., None])
                src_r = np.clip(src_r + (pat - 0.5) * 0.18, 0.02, 1.0)
                src_h = np.clip(src_h + (pat - 0.5) * 0.25, 0.0, 1.0)
            elif ltype == "ADJUSTMENT":
                src_c = np.clip(c_sub * bc[None, None, :], 0.0, 1.0)
            else:
                src_c = np.broadcast_to(bc[None, None, :], (th, tw, 3))

            raw_a = np.clip(mask * opac, 0.0, 1.0)
            if bmode == "HEIGHT_BLEND":
                a = _numpy_height_blend_factor(h_sub, src_h, raw_a, contrast=float(lay.get("height_blend_contrast", 0.15)))
                bl_c, bl_r, bl_m, bl_h = src_c, src_r, src_m, src_h
            else:
                a = raw_a
                if bmode == "MULTIPLY":
                    bl_c, bl_r, bl_m, bl_h = c_sub * src_c, r_sub * src_r, m_sub * src_m, h_sub * src_h
                elif bmode == "ADD":
                    bl_c = np.clip(c_sub + src_c, 0.0, 1.0)
                    bl_r = np.clip(r_sub + src_r, 0.0, 1.0)
                    bl_m = np.clip(m_sub + src_m, 0.0, 1.0)
                    bl_h = np.clip(h_sub + src_h, 0.0, 1.0)
                elif bmode == "SCREEN":
                    bl_c = 1.0 - (1.0 - c_sub) * (1.0 - src_c)
                    bl_r = 1.0 - (1.0 - r_sub) * (1.0 - src_r)
                    bl_m = 1.0 - (1.0 - m_sub) * (1.0 - src_m)
                    bl_h = 1.0 - (1.0 - h_sub) * (1.0 - src_h)
                elif bmode == "OVERLAY":
                    bl_c = np.where(c_sub < 0.5, 2.0 * c_sub * src_c, 1.0 - 2.0 * (1.0 - c_sub) * (1.0 - src_c))
                    bl_r = np.where(r_sub < 0.5, 2.0 * r_sub * src_r, 1.0 - 2.0 * (1.0 - r_sub) * (1.0 - src_r))
                    bl_m = np.where(m_sub < 0.5, 2.0 * m_sub * src_m, 1.0 - 2.0 * (1.0 - m_sub) * (1.0 - src_m))
                    bl_h = np.where(h_sub < 0.5, 2.0 * h_sub * src_h, 1.0 - 2.0 * (1.0 - h_sub) * (1.0 - src_h))
                else:
                    bl_c, bl_r, bl_m, bl_h = src_c, src_r, src_m, src_h
            a3 = a[..., None]
            c_sub = np.clip(c_sub * (1.0 - a3) + bl_c * a3, 0.0, 1.0)
            r_sub = np.clip(r_sub * (1.0 - a) + bl_r * a, 0.0, 1.0)
            m_sub = np.clip(m_sub * (1.0 - a) + bl_m * a, 0.0, 1.0)
            h_sub = np.clip(h_sub * (1.0 - a) + bl_h * a, 0.0, 1.0)

        col[y0:y1, x0:x1] = c_sub
        rgh[y0:y1, x0:x1] = r_sub
        mtl[y0:y1, x0:x1] = m_sub
        hgt[y0:y1, x0:x1] = h_sub

    # Disjoint 1-ring Sobel normal map update matching C++/Metal/CUDA/HIP/oneAPI seam-free halo.
    ns = float(normal_strength) if float(normal_strength) > 0.0 else 2.4
    norm_tiles = sorted({
        (tx + ox, ty + oy)
        for tx, ty in tile_list
        for oy in (-1, 0, 1)
        for ox in (-1, 0, 1)
        if 0 <= (tx + ox) < n_tiles and 0 <= (ty + oy) < n_tiles
    })
    for tx, ty in norm_tiles:
        x0, y0 = tx * ts, ty * ts
        x1, y1 = min(res, x0 + ts), min(res, y0 + ts)
        xs = np.arange(x0, x1)
        ys = np.arange(y0, y1)
        xm, xp = np.maximum(0, xs - 1), np.minimum(res - 1, xs + 1)
        ym, yp = np.maximum(0, ys - 1), np.minimum(res - 1, ys + 1)
        dx = (hgt[np.ix_(ys, xp)] - hgt[np.ix_(ys, xm)]) * ns
        dy = (hgt[np.ix_(yp, xs)] - hgt[np.ix_(ym, xs)]) * ns
        inv_l = 1.0 / np.sqrt(dx * dx + dy * dy + 1.0)
        nrm[y0:y1, x0:x1, 0] = np.clip(-dx * inv_l * 0.5 + 0.5, 0.0, 1.0)
        nrm[y0:y1, x0:x1, 1] = np.clip(-dy * inv_l * 0.5 + 0.5, 0.0, 1.0)
        nrm[y0:y1, x0:x1, 2] = np.clip(inv_l * 0.5 + 0.5, 0.0, 1.0)

    return col, rgh, mtl, hgt, nrm, {
        "backend": "NUMPY",
        "dirty_tiles": len(tile_list),
        "total_tiles": n_tiles * n_tiles,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }
