# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""4K/8K UDIM Brush Streaming, LRU Tile Cache w/ Zstd Spill, Stroke BVH Cache & Tablet Curves.

Eliminates per-dab BMesh/BVH rebuilds and per-dab PNG packing in Angelo's PBR Layer Painter,
streams UDIM tiles up to 8192x8192 inside a strict RAM byte budget, and maps stylus pressure &
tilt vectors through customizable cubic response curves to radius, flow, hardness, and brush
elliptical aspect/angle.
"""

from collections import OrderedDict
import math
import os
from pathlib import Path
import tempfile

import numpy as np

_DEFAULT_RAM_BUDGET_BYTES = 512 * 1024 * 1024  # 512 MiB default LRU tile cache cap


def udim_tile_for_uv(u, v):
    """Map UV coordinates to UDIM tile number (1001..1099) and local tile-space (lu, lv) in [0, 1]."""
    iu = max(0, min(9, int(math.floor(float(u)))))
    iv = max(0, min(9, int(math.floor(float(v)))))
    lu = max(0.0, min(1.0, float(u) - float(iu)))
    lv = max(0.0, min(1.0, float(v) - float(iv)))
    return 1001 + iu + iv * 10, lu, lv


def eval_tablet_curve(x, *, gamma=1.0, deadzone=0.0, clamp_max=1.0, control_points=None):
    """Evaluate a normalized [0, 1] stylus pressure or tilt magnitude curve.

    Supports optional piecewise-linear/cubic Hermite control points ``[(x0, y0), ...]`` or
    fast power-gamma shaping with deadzone and clamp.
    """
    t = max(0.0, min(1.0, float(x)))
    dz = max(0.0, min(0.5, float(deadzone)))
    hi = max(dz + 1e-4, min(1.0, float(clamp_max)))
    if t <= dz:
        return 0.0
    t = min(1.0, (t - dz) / (hi - dz))
    if control_points and len(control_points) >= 2:
        pts = sorted((float(px), float(py)) for px, py in control_points)
        if t <= pts[0][0]:
            return max(0.0, min(1.0, pts[0][1]))
        if t >= pts[-1][0]:
            return max(0.0, min(1.0, pts[-1][1]))
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            if x0 <= t <= x1:
                u = (t - x0) / max(1e-6, x1 - x0)
                s = u * u * (3.0 - 2.0 * u)
                return max(0.0, min(1.0, y0 + (y1 - y0) * s))
    g = max(0.15, min(6.0, float(gamma)))
    return max(0.0, min(1.0, t ** g))


def apply_tablet_dynamics(base_radius, base_flow, base_hardness, *,
                          pressure=1.0, tilt=(0.0, 0.0), is_tablet=False,
                          pressure_size=True, pressure_flow=True,
                          pressure_gamma=1.0, tilt_gamma=1.0,
                          tilt_aspect_strength=0.65, tilt_size_boost=0.45,
                          pressure_curve=None, tilt_curve=None):
    """Compute effective elliptical dab parameters from stylus pressure & tilt."""
    if not is_tablet:
        return {
            "radius": float(base_radius),
            "flow": float(base_flow),
            "hardness": float(base_hardness),
            "aspect": 1.0,
            "angle_rad": 0.0,
            "pressure_shaped": 1.0,
            "tilt_shaped": 0.0,
        }
    p_val = eval_tablet_curve(pressure, gamma=pressure_gamma, deadzone=0.02, control_points=pressure_curve)
    tx, ty = float(tilt[0]), float(tilt[1])
    t_mag = min(1.0, math.hypot(tx, ty))
    t_val = eval_tablet_curve(t_mag, gamma=tilt_gamma, deadzone=0.05, control_points=tilt_curve)
    rad = float(base_radius) * (0.2 + 0.8 * p_val if pressure_size else 1.0)
    rad *= 1.0 + float(tilt_size_boost) * t_val
    flow = float(base_flow) * (0.1 + 0.9 * p_val if pressure_flow else 1.0)
    hard = float(base_hardness) * (1.0 - 0.35 * t_val)
    aspect = 1.0 + max(0.0, float(tilt_aspect_strength)) * 2.0 * t_val
    angle = math.atan2(ty, tx) if t_mag > 1e-4 else 0.0
    return {
        "radius": max(0.001, rad),
        "flow": max(0.01, min(1.0, flow)),
        "hardness": max(0.0, min(0.99, hard)),
        "aspect": max(1.0, min(4.0, aspect)),
        "angle_rad": angle,
        "pressure_shaped": p_val,
        "tilt_shaped": t_val,
    }


_ZSTD_COMP = None
_ZSTD_DECOMP = None


def _compress_bytes(raw):
    global _ZSTD_COMP
    try:
        if _ZSTD_COMP is None:
            import zstandard as zstd
            _ZSTD_COMP = zstd.ZstdCompressor(level=1)
        return b"ZSTD" + _ZSTD_COMP.compress(raw)
    except ImportError:
        import zlib
        return b"ZLIB" + zlib.compress(raw, 1)


def _decompress_bytes(blob):
    global _ZSTD_DECOMP
    if blob[:4] == b"ZSTD":
        if _ZSTD_DECOMP is None:
            import zstandard as zstd
            _ZSTD_DECOMP = zstd.ZstdDecompressor()
        return _ZSTD_DECOMP.decompress(blob[4:])
    import zlib
    return zlib.decompress(blob[4:])


class UdimTileStreamCache:
    """Byte-budgeted LRU RAM cache for 4K/8K UDIM float32/uint8 tiles with compressed disk spill.

    Keeps only the actively brushed UDIM tiles in RAM; evicts cold tiles into a compressed
    spill file (zstd level 1) and lazily rehydrates them if revisited.
    """

    def __init__(self, max_bytes=_DEFAULT_RAM_BUDGET_BYTES, spill_dir=None):
        self.max_bytes = max(4 * 1024 * 1024, int(max_bytes))
        self._spill_dir = Path(spill_dir) if spill_dir else None
        self._own_spill = False
        self._ram = OrderedDict()     # key -> (np.ndarray, dirty_bool)
        self._spilled = {}            # key -> (Path, shape, dtype_str)
        self._ram_bytes = 0
        self._spill_seq = 0
        self.dirty_tiles = set()
        self.evictions = 0
        self.rehydrations = 0

    @property
    def ram_bytes(self):
        return self._ram_bytes

    def _ensure_spill_dir(self):
        from . import owned_paths
        if self._spill_dir is None:
            self._spill_dir = Path(tempfile.mkdtemp(prefix="angelo_udim_spill_"))
            owned_paths.own(self._spill_dir)
            self._own_spill = True
        Path(owned_paths.require_writable(self._spill_dir)).mkdir(parents=True, exist_ok=True)
        return self._spill_dir

    def _evict_if_needed(self, incoming_bytes):
        if incoming_bytes > self.max_bytes and not self._ram:
            # Avoid 100% single-tile thrashing (e.g. an 8K float32 RGBA tile = 1024 MiB).
            self.max_bytes = max(self.max_bytes, int(incoming_bytes))
        while self._ram and (self._ram_bytes + incoming_bytes > self.max_bytes):
            key, (arr, dirty) = self._ram.popitem(last=False)
            self._ram_bytes -= int(arr.nbytes)
            if dirty:
                sdir = self._ensure_spill_dir()
                self._spill_seq += 1
                fname = sdir / f"tile_{self._spill_seq}.zst"
                fname.write_bytes(_compress_bytes(memoryview(arr)))
                self._spilled[key] = (fname, tuple(arr.shape), str(arr.dtype))
            self.evictions += 1

    def invalidate(self, img_name):
        """Remove all RAM and spilled cache entries belonging to ``img_name`` (e.g. on undo/cancel)."""
        target = str(img_name)
        for k in [k for k in self._ram if (isinstance(k, tuple) and k and str(k[0]) == target) or str(k) == target]:
            arr, _dirty = self._ram.pop(k)
            self._ram_bytes -= int(arr.nbytes)
            self.dirty_tiles.discard(k)
        for k in [k for k in self._spilled if (isinstance(k, tuple) and k and str(k[0]) == target) or str(k) == target]:
            fpath, _sh, _dt = self._spilled.pop(k)
            try:
                fpath.unlink(missing_ok=True)
            except OSError:
                pass
            self.dirty_tiles.discard(k)

    def get(self, key, factory=None, res=None, *, uid=None):
        """Fetch tile array from LRU RAM cache, disk spill, or create via ``factory()``.

        Accepts either ``get(key, factory=None)`` or ``get(name, tile, res, uid=...)`` convenience form.
        """
        if res is not None and not callable(factory):
            key = (str(key), int(factory), int(res), int(uid)) if uid is not None else (str(key), int(factory), int(res))
            factory = None
        hit = self._ram.get(key)
        if hit is not None:
            self._ram.move_to_end(key)
            return hit[0]
        sp = self._spilled.pop(key, None)
        if sp is not None:
            fpath, shape, dtype_s = sp
            raw = _decompress_bytes(fpath.read_bytes())
            try:
                fpath.unlink(missing_ok=True)
            except OSError:
                pass
            arr = np.frombuffer(raw, dtype=np.dtype(dtype_s)).reshape(shape).copy()
            self._evict_if_needed(arr.nbytes)
            self._ram[key] = (arr, True)
            self._ram_bytes += int(arr.nbytes)
            self.rehydrations += 1
            return arr
        if factory is None:
            return None
        arr = np.ascontiguousarray(factory())
        self._evict_if_needed(arr.nbytes)
        self._ram[key] = (arr, False)
        self._ram_bytes += int(arr.nbytes)
        return arr

    def put(self, name, tile, arr, *, dirty=True, uid=None):
        """Store or update a UDIM tile array in the LRU RAM cache (evicting cold tiles to disk if needed)."""
        buf = np.ascontiguousarray(arr)
        key = (str(name), int(tile), int(buf.shape[0]), int(uid)) if uid is not None else (str(name), int(tile), int(buf.shape[0]))
        prev = self._ram.pop(key, None)
        if prev is not None:
            self._ram_bytes -= int(prev[0].nbytes)
        self._evict_if_needed(buf.nbytes)
        self._ram[key] = (buf, bool(dirty))
        self._ram_bytes += int(buf.nbytes)
        if dirty:
            self.dirty_tiles.add(key)
        return buf

    def mark_dirty(self, key):
        hit = self._ram.get(key)
        if hit is not None:
            self._ram[key] = (hit[0], True)
            self._ram.move_to_end(key)
        self.dirty_tiles.add(key)

    def clear(self):
        self._ram.clear()
        self._ram_bytes = 0
        self.dirty_tiles.clear()
        for fpath, _sh, _dt in self._spilled.values():
            try:
                fpath.unlink(missing_ok=True)
            except OSError:
                pass
        self._spilled.clear()
        if self._own_spill and self._spill_dir is not None:
            try:
                self._spill_dir.rmdir()
            except OSError:
                pass
            self._spill_dir = None
            self._own_spill = False


class StrokeProjectionCache:
    """Per-stroke cached mesh BVH + triangle UV table (eliminates per-MOUSEMOVE BMesh rebuild)."""

    def __init__(self):
        self._key = None
        self._bvh = None
        self._tris_v = None
        self._tris_uv = None
        self._inv_mw = None

    def clear(self):
        self._key = None
        self._bvh = None
        self._tris_v = None
        self._tris_uv = None
        self._inv_mw = None

    def project(self, obj, world_points, mirror_x=False):
        import hashlib
        import bmesh
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree

        mesh = obj.data
        mw = obj.matrix_world
        nv, np_f = len(mesh.vertices), len(mesh.polygons)
        h = hashlib.blake2b(digest_size=8)
        if nv > 0:
            co = np.empty(nv * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", co)
            h.update(memoryview(co))
        uv_active = mesh.uv_layers.active
        if uv_active is not None and len(mesh.loops) > 0:
            uvs_flat = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv_active.data.foreach_get("uv", uvs_flat)
            h.update(memoryview(uvs_flat))
        sig = (obj.as_pointer(), nv, np_f, h.digest(),
               tuple(round(float(mw[r][c]), 5) for r in range(4) for c in range(4)))
        if self._key != sig:
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                bmesh.ops.triangulate(bm, faces=list(bm.faces))
                bm.faces.ensure_lookup_table()
                uv_lay = bm.loops.layers.uv.active
                if uv_lay is None:
                    self.clear()
                    return []
                self._bvh = BVHTree.FromBMesh(bm)
                self._tris_v = [tuple(lp.vert.co.copy() for lp in f.loops[:3]) for f in bm.faces]
                self._tris_uv = [tuple((float(lp[uv_lay].uv.x), float(lp[uv_lay].uv.y)) for lp in f.loops[:3]) for f in bm.faces]
                self._inv_mw = mw.inverted()
                self._key = sig
            finally:
                bm.free()

        from mathutils.geometry import barycentric_transform
        inv_mw = self._inv_mw
        out = []
        for pt in world_points:
            v_loc = inv_mw @ Vector((float(pt[0]), float(pt[1]), float(pt[2])))
            queries = [v_loc, Vector((-v_loc.x, v_loc.y, v_loc.z))] if mirror_x else [v_loc]
            for ql in queries:
                loc, _nrm, fi, _d = self._bvh.find_nearest(ql)
                if loc is None or fi is None or fi >= len(self._tris_v):
                    continue
                v0, v1, v2 = self._tris_v[fi]
                u0, u1, u2 = self._tris_uv[fi]
                uv_p = barycentric_transform(
                    loc, v0, v1, v2,
                    Vector((u0[0], u0[1], 0.0)), Vector((u1[0], u1[1], 0.0)), Vector((u2[0], u2[1], 0.0)),
                )
                # Preserve full UDIM coordinates [0..10] instead of clamping to [0, 1]!
                out.append((max(0.0, min(9.9999, float(uv_p.x))), max(0.0, min(9.9999, float(uv_p.y)))))
        return out


def dab_elliptical_tile(buf_rgba, u_local, v_local, color_rgba, *,
                        radius=0.05, hardness=0.55, flow=0.85, aspect=1.0, angle_rad=0.0, stencil="ROUND_SOFT"):
    """Stamp an elliptical tilt-aligned dab (optionally alpha-stenciled) into ``buf_rgba`` (H, W, 4).

    Uses Blender's exact ``(i + 0.5)`` texel-center convention and unclipped brush-local coordinates so
    stencils never squash or distort near image edges. Returns ``(x0, y0, x1, y1)`` dirty rect or ``None``.
    """
    h, w = buf_rgba.shape[:2]
    cx = float(u_local) * float(w)
    cy = float(v_local) * float(h)
    r_px = max(1.0, float(radius) * float(max(w, h)))
    asp = max(1.0, min(4.0, float(aspect)))
    r_major = r_px * asp
    x0 = max(0, int(math.floor(cx - r_major)))
    x1 = min(w - 1, int(math.ceil(cx + r_major)) - 1)
    y0 = max(0, int(math.floor(cy - r_major)))
    y1 = min(h - 1, int(math.ceil(cy + r_major)) - 1)
    if x1 < x0 or y1 < y0:
        return None
    xs = (np.arange(x0, x1 + 1, dtype=np.float32) + np.float32(0.5)) - np.float32(cx)
    ys = (np.arange(y0, y1 + 1, dtype=np.float32) + np.float32(0.5)) - np.float32(cy)
    yy, xx = np.meshgrid(ys, xs, indexing="ij")
    ca, sa = math.cos(float(angle_rad)), math.sin(float(angle_rad))
    rx = (xx * np.float32(ca) + yy * np.float32(sa)) / np.float32(r_px * asp)
    ry = (-xx * np.float32(sa) + yy * np.float32(ca)) / np.float32(r_px)
    st_name = str(stencil or "ROUND_SOFT").upper()
    if st_name != "ROUND_SOFT":
        from .studios.pbr_paint_v2.brush_dynamics import build_tip_mips_u16
        from .studios.pbr_paint_v2.brush_numpy_fallback import _sample_tip_np
        tip = build_tip_mips_u16(st_name)
        valid = (rx >= -1.0) & (rx <= 1.0) & (ry >= -1.0) & (ry <= 1.0)
        st_mask = np.where(valid, _sample_tip_np(tip, 0, rx, ry, hardness), np.float32(0.0))
        alpha = st_mask * np.float32(max(0.01, min(1.0, float(flow))))
    else:
        dist = np.sqrt(rx * rx + ry * ry)
        inner = max(0.0, min(0.99, float(hardness)))
        fall = np.clip((np.float32(1.0) - dist) / np.float32(max(1e-4, 1.0 - inner)), np.float32(0.0), np.float32(1.0))
        alpha = (fall * fall * (np.float32(3.0) - np.float32(2.0) * fall)) * np.float32(max(0.01, min(1.0, float(flow))))
    roi = buf_rgba[y0 : y1 + 1, x0 : x1 + 1]
    a3 = alpha[..., None]
    col = np.asarray(color_rgba, dtype=np.float32)
    roi[..., :3] = roi[..., :3] * (np.float32(1.0) - a3) + col[:3] * a3
    roi[..., 3] = np.clip(roi[..., 3] + alpha * (np.float32(1.0) - roi[..., 3]), np.float32(0.0), np.float32(1.0))
    return (x0, y0, x1 + 1, y1 + 1)


_GLOBAL_UDIM_CACHE = UdimTileStreamCache()
_GLOBAL_STROKE_PROJ = StrokeProjectionCache()


def clear_pbr_stream_caches(*_args, keep_geometry=False):
    """Invalidate PBR layer/UDIM/dirty-tile caches (optionally preserving surface geometry cache across Undo)."""
    _GLOBAL_UDIM_CACHE.clear()
    try:
        from .studios.pbr_paint_v2.engine import _GLOBAL_DIRTY_TRACKER
        _GLOBAL_DIRTY_TRACKER.invalidate()
    except Exception:
        pass
    if not keep_geometry:
        _GLOBAL_STROKE_PROJ.clear()
        try:
            from .studios.pbr_paint_v2.stroke_session import clear_stroke_geometry_cache
            clear_stroke_geometry_cache()
        except Exception:
            pass
        try:
            from .studios.pbr_paint_v2.brush_dynamics import clear_tip_mip_cache
            clear_tip_mip_cache()
        except Exception:
            pass
        try:
            from .studios.pbr_paint_v2.brush_library import clear_imported_tip_cache
            clear_imported_tip_cache()
        except Exception:
            pass
        try:
            from . import pbr_bake_maps
            pbr_bake_maps._TRIPLANAR_CACHE.clear()
        except Exception:
            pass
