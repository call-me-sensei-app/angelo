# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sparse 128x128 tile stroke accumulation session & lazy 3D surface geometry tile cache."""

from collections import OrderedDict
import hashlib
import math

import numpy as np

from ...gpu_sim_v40_brush_bridge import run_pbr_brush_dabs, run_pbr_stroke_resolve
from .engine import TILE_SIZE

_MAX_GEO_CACHE_BYTES = 256 * 1024 * 1024  # 256 MiB hard ceiling across all cached geometry tiles


def _get_evaluated_mesh(obj):
    """Return ``(mesh, owner_eval_obj_or_None)`` using evaluated depsgraph mesh when modifiers exist."""
    mods = getattr(obj, "modifiers", None)
    if not mods:
        return obj.data, None
    try:
        import bpy
        deps = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(deps)
        eval_mesh = eval_obj.to_mesh()
        if eval_mesh is not None and len(eval_mesh.polygons) > 0:
            return eval_mesh, eval_obj
        if eval_mesh is not None:
            eval_obj.to_mesh_clear()
    except Exception:
        pass
    return obj.data, None


class SurfaceGeometryTileCache:
    """Lazy per-128x128-tile (position f32, normal snorm8, coverage u8, AABB) cache with RAM LRU cap."""

    def __init__(self, tile_size=TILE_SIZE, max_meshes=4, max_bytes=_MAX_GEO_CACHE_BYTES):
        self.tile_size = int(tile_size)
        self.max_meshes = max(1, int(max_meshes))
        self.max_bytes = max(4 * 1024 * 1024, int(max_bytes))
        self._meshes = OrderedDict()
        self._tile_lru = OrderedDict()  # (sig, key) -> bytes
        self._total_bytes = 0

    def clear(self):
        self._meshes.clear()
        self._tile_lru.clear()
        self._total_bytes = 0

    def _evict_tiles(self, incoming):
        while self._total_bytes + incoming > self.max_bytes and self._tile_lru:
            (sig, key), nb = self._tile_lru.popitem(last=False)
            self._total_bytes = max(0, self._total_bytes - nb)
            m = self._meshes.get(sig)
            if m is not None:
                m["tiles"].pop(key, None)

    def _mesh_signature(self, obj, mesh, res):
        nv, np_f = len(mesh.vertices), len(mesh.polygons)
        h = hashlib.blake2b(digest_size=8)
        if nv > 0:
            co = np.empty(nv * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", co)
            h.update(memoryview(co))
        uv_active = mesh.uv_layers.active
        if uv_active is not None and len(mesh.loops) > 0:
            uvs = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv_active.data.foreach_get("uv", uvs)
            h.update(memoryview(uvs))
        return (getattr(obj, "session_uid", id(obj)), nv, np_f, h.digest(), int(res))

    def _index_triangles(self, verts_p, verts_n, tri_vidx, tri_uvs, res):
        ts = self.tile_size
        n_t = max(1, (int(res) + ts - 1) // ts)
        tris_by_tile = {}
        area_uv = 0.0
        area_3d = 0.0
        for ti in range(len(tri_vidx)):
            i0, i1, i2 = int(tri_vidx[ti][0]), int(tri_vidx[ti][1]), int(tri_vidx[ti][2])
            p0, p1, p2 = tuple(float(v) for v in verts_p[i0]), tuple(float(v) for v in verts_p[i1]), tuple(float(v) for v in verts_p[i2])
            n0, n1, n2 = tuple(float(v) for v in verts_n[i0]), tuple(float(v) for v in verts_n[i1]), tuple(float(v) for v in verts_n[i2])
            (u0, v0), (u1, v1), (u2, v2) = tri_uvs[ti]
            e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
            e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
            area_3d += 0.5 * math.sqrt((e1[1] * e2[2] - e1[2] * e2[1]) ** 2 + (e1[2] * e2[0] - e1[0] * e2[2]) ** 2 + (e1[0] * e2[1] - e1[1] * e2[0]) ** 2)
            area_uv += 0.5 * abs((u1 - u0) * (v2 - v0) - (u2 - u0) * (v1 - v0))
            iu_min = max(0, min(9, int(math.floor(min(u0, u1, u2)))))
            iu_max = max(0, min(9, int(math.floor(max(u0, u1, u2)))))
            iv_min = max(0, min(9, int(math.floor(min(v0, v1, v2)))))
            iv_max = max(0, min(9, int(math.floor(max(v0, v1, v2)))))
            lo = (min(p0[0], p1[0], p2[0]), min(p0[1], p1[1], p2[1]), min(p0[2], p1[2], p2[2]))
            hi = (max(p0[0], p1[0], p2[0]), max(p0[1], p1[1], p2[1]), max(p0[2], p1[2], p2[2]))
            for iv in range(iv_min, iv_max + 1):
                for iu in range(iu_min, iu_max + 1):
                    udim = 1001 + iu + iv * 10
                    lu0, lv0 = (u0 - iu) * res, (v0 - iv) * res
                    lu1, lv1 = (u1 - iu) * res, (v1 - iv) * res
                    lu2, lv2 = (u2 - iu) * res, (v2 - iv) * res
                    tx0 = max(0, min(n_t - 1, int(math.floor(min(lu0, lu1, lu2))) // ts))
                    tx1 = max(0, min(n_t - 1, int(math.ceil(max(lu0, lu1, lu2))) // ts))
                    ty0 = max(0, min(n_t - 1, int(math.floor(min(lv0, lv1, lv2))) // ts))
                    ty1 = max(0, min(n_t - 1, int(math.ceil(max(lv0, lv1, lv2))) // ts))
                    rec = (p0, p1, p2, n0, n1, n2, lu0, lv0, lu1, lv1, lu2, lv2, lo, hi)
                    for ty in range(ty0, ty1 + 1):
                        for tx in range(tx0, tx1 + 1):
                            tris_by_tile.setdefault((udim, tx, ty), []).append(rec)
        tpu = math.sqrt(max(1e-6, area_uv) / max(1e-6, area_3d)) * float(res) if area_uv > 1e-9 else float(res)
        return tris_by_tile, max(1.0, tpu)

    def _build_index_from_mesh(self, mesh, res):
        mesh.calc_loop_triangles()
        uv_active = mesh.uv_layers.active
        if uv_active is None or not mesh.loop_triangles:
            return {}, float(res)
        nv = len(mesh.vertices)
        verts_p = np.empty(nv * 3, dtype=np.float32)
        verts_n = np.empty(nv * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", verts_p)
        mesh.vertices.foreach_get("normal", verts_n)
        verts_p = verts_p.reshape((nv, 3))
        verts_n = verts_n.reshape((nv, 3))
        nl = len(mesh.loops)
        uv_arr = np.empty(nl * 2, dtype=np.float32)
        uv_active.data.foreach_get("uv", uv_arr)
        uv_arr = uv_arr.reshape((nl, 2))
        ntri = len(mesh.loop_triangles)
        tri_vidx = np.empty(ntri * 3, dtype=np.int32)
        tri_lidx = np.empty(ntri * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tri_vidx)
        mesh.loop_triangles.foreach_get("loops", tri_lidx)
        tri_vidx = tri_vidx.reshape((ntri, 3))
        tri_lidx = tri_lidx.reshape((ntri, 3))
        tri_uvs = [(tuple(uv_arr[l0]), tuple(uv_arr[l1]), tuple(uv_arr[l2])) for l0, l1, l2 in tri_lidx]
        return self._index_triangles(verts_p, verts_n, tri_vidx, tri_uvs, res)

    def _finalize_entry(self, sig, tris_by_tile, tpu, res):
        keys = sorted(tris_by_tile.keys())
        tile_aabbs = {}
        lo_arr = np.empty((len(keys), 3), dtype=np.float32)
        hi_arr = np.empty((len(keys), 3), dtype=np.float32)
        for idx, k in enumerate(keys):
            tris = tris_by_tile[k]
            lo = [1e30, 1e30, 1e30]
            hi = [-1e30, -1e30, -1e30]
            for tr in tris:
                for c in range(3):
                    lo[c] = min(lo[c], tr[12][c])
                    hi[c] = max(hi[c], tr[13][c])
            tile_aabbs[k] = (tuple(lo), tuple(hi))
            lo_arr[idx] = lo
            hi_arr[idx] = hi
        return {
            "sig": sig, "res": int(res), "tris_by_tile": tris_by_tile, "tile_aabbs": tile_aabbs,
            "tile_keys": keys, "tile_lo": lo_arr, "tile_hi": hi_arr, "tiles": {}, "texels_per_unit": tpu,
        }

    def _rasterize_tile(self, key, tris, res):
        udim, tx, ty = key
        ts = self.tile_size
        gx0, gy0 = tx * ts, ty * ts
        w_lim = min(ts, res - gx0)
        h_lim = min(ts, res - gy0)
        pos = np.zeros((ts, ts, 3), dtype=np.float32)
        nrm_f = np.zeros((ts, ts, 3), dtype=np.float32)
        cov = np.zeros((ts, ts), dtype=np.uint8)
        lo = [1e30, 1e30, 1e30]
        hi = [-1e30, -1e30, -1e30]
        for (p0, p1, p2, n0, n1, n2, ax, ay, bx, by, cx, cy, tlo, thi) in tris:
            for k in range(3):
                if tlo[k] < lo[k]:
                    lo[k] = tlo[k]
                if thi[k] > hi[k]:
                    hi[k] = thi[k]
            x0 = max(0, int(math.floor(min(ax, bx, cx))) - gx0)
            x1 = min(w_lim - 1, int(math.ceil(max(ax, bx, cx))) - gx0)
            y0 = max(0, int(math.floor(min(ay, by, cy))) - gy0)
            y1 = min(h_lim - 1, int(math.ceil(max(ay, by, cy))) - gy0)
            if x1 < x0 or y1 < y0:
                continue
            denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(denom) < 1e-8:
                continue
            inv_d = 1.0 / denom
            xs = np.arange(x0, x1 + 1, dtype=np.float32) + np.float32(gx0 + 0.5)
            ys = np.arange(y0, y1 + 1, dtype=np.float32) + np.float32(gy0 + 0.5)
            gy, gx = np.meshgrid(ys, xs, indexing="ij")
            w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) * np.float32(inv_d)
            w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) * np.float32(inv_d)
            w2 = np.float32(1.0) - w0 - w1
            inside = (w0 >= -0.015) & (w1 >= -0.015) & (w2 >= -0.015)
            if not np.any(inside):
                continue
            sub_cov = cov[y0:y1 + 1, x0:x1 + 1]
            mask = inside & (sub_cov == 0)
            if not np.any(mask):
                continue
            for ch in range(3):
                pos[y0:y1 + 1, x0:x1 + 1, ch][mask] = (w0 * p0[ch] + w1 * p1[ch] + w2 * p2[ch])[mask]
                nrm_f[y0:y1 + 1, x0:x1 + 1, ch][mask] = (w0 * n0[ch] + w1 * n1[ch] + w2 * n2[ch])[mask]
            sub_cov[mask] = 255
        # 1-texel UV seam dilation so mip filtering never bleeds empty gutter lines along seams
        cov_b = cov != 0
        if np.any(cov_b) and np.any(~cov_b[:h_lim, :w_lim]):
            pc = np.pad(cov_b, 1, mode="constant", constant_values=False)
            pp = np.pad(pos, ((1, 1), (1, 1), (0, 0)), mode="edge")
            pn = np.pad(nrm_f, ((1, 1), (1, 1), (0, 0)), mode="edge")
            for sy, sx in ((0, 1), (2, 1), (1, 0), (1, 2)):
                take = (~cov_b) & pc[sy:sy + ts, sx:sx + ts]
                take[h_lim:, :] = False
                take[:, w_lim:] = False
                if np.any(take):
                    pos[take] = pp[sy:sy + ts, sx:sx + ts][take]
                    nrm_f[take] = pn[sy:sy + ts, sx:sx + ts][take]
                    cov[take] = 255
                    cov_b |= take
        nlen = np.maximum(np.float32(1e-6), np.linalg.norm(nrm_f, axis=-1, keepdims=True))
        nrm_unit = np.where(cov[..., None] != 0, nrm_f / nlen, np.float32(0.0))
        nrm_i8 = np.clip(np.round(nrm_unit * np.float32(127.0)), -127, 127).astype(np.int8)
        if lo[0] > hi[0]:
            lo, hi = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        return {
            "udim": udim, "tx": tx, "ty": ty,
            "position": np.ascontiguousarray(pos, dtype=np.float32),
            "normal": np.ascontiguousarray(nrm_i8, dtype=np.int8),
            "coverage": np.ascontiguousarray(cov, dtype=np.uint8),
            "aabb_lo": tuple(float(v) for v in lo),
            "aabb_hi": tuple(float(v) for v in hi),
        }

    def prepare_for_object(self, obj, res):
        mesh, eval_owner = _get_evaluated_mesh(obj)
        try:
            sig = self._mesh_signature(obj, mesh, res)
            entry = self._meshes.get(sig)
            if entry is not None:
                self._meshes.move_to_end(sig)
                return entry
            while len(self._meshes) >= self.max_meshes:
                old_sig, _old = self._meshes.popitem(last=False)
                for tk in [tk for tk in self._tile_lru if tk[0] == old_sig]:
                    self._total_bytes = max(0, self._total_bytes - self._tile_lru.pop(tk))
            tris_by_tile, tpu = self._build_index_from_mesh(mesh, int(res))
            entry = self._finalize_entry(sig, tris_by_tile, tpu, res)
            self._meshes[sig] = entry
            return entry
        finally:
            if eval_owner is not None:
                try:
                    eval_owner.to_mesh_clear()
                except Exception:
                    pass

    def prepare_from_arrays(self, key, verts_p, verts_n, tri_vidx, tri_uvs, res):
        sig = ("arr", key, int(res))
        tris_by_tile, tpu = self._index_triangles(verts_p, verts_n, tri_vidx, tri_uvs, int(res))
        entry = self._finalize_entry(sig, tris_by_tile, tpu, res)
        self._meshes[sig] = entry
        return entry

    def get_tile(self, entry, key):
        hit = entry["tiles"].get(key)
        if hit is not None:
            tk = (entry["sig"], key)
            if tk in self._tile_lru:
                self._tile_lru.move_to_end(tk)
            return hit
        tris = entry["tris_by_tile"].get(key)
        if not tris:
            return None
        geo = self._rasterize_tile(key, tris, entry["res"])
        nb = int(geo["position"].nbytes + geo["normal"].nbytes + geo["coverage"].nbytes)
        self._evict_tiles(nb)
        entry["tiles"][key] = geo
        self._tile_lru[(entry["sig"], key)] = nb
        self._total_bytes += nb
        return geo


_GLOBAL_GEO_TILE_CACHE = SurfaceGeometryTileCache()


def clear_stroke_geometry_cache():
    _GLOBAL_GEO_TILE_CACHE.clear()


def _neighbor_key_with_udim(ud, tx, ty, dx, dy, n_t):
    nx, ny, iu, iv = tx + dx, ty + dy, (ud - 1001) % 10, (ud - 1001) // 10
    if nx < 0:
        if iu == 0:
            return None
        iu, nx = iu - 1, n_t - 1
    elif nx >= n_t:
        if iu >= 9:
            return None
        iu, nx = iu + 1, 0
    if ny < 0:
        if iv == 0:
            return None
        iv, ny = iv - 1, n_t - 1
    elif ny >= n_t:
        if iv >= 9:
            return None
        iv, ny = iv + 1, 0
    return (1001 + iu + iv * 10, nx, ny)


class PbrStrokeSession:
    """Sparse 128x128 tile stroke pool supporting live preview, instant ESC cancel & atomic commit."""

    def __init__(self, resolution, *, tile_size=TILE_SIZE, footprint="SURFACE", target="CHANNELS",
                 channels=3, has_opacity_plane=False, has_dual_plane=False, dual_mode="MULTIPLY",
                 wet_cfg=None, base_diam_px=32.0, constant_opacity=1.0, mask_value=1.0,
                 noise_amount=0.0, noise_seed=7, geo_entry=None, cos_min=0.05):
        self.resolution = int(resolution)
        self.tile_size = int(tile_size)
        self.footprint = str(footprint).upper()
        self.target = str(target).upper()
        self.channels = int(channels) if int(channels) != 0 else 3
        self.plane_flags = (1 if has_opacity_plane else 0) | (2 if has_dual_plane else 0)
        self.num_planes = 7 + (1 if has_opacity_plane else 0) + (1 if has_dual_plane else 0)
        self.dual_enabled = bool(has_dual_plane)
        self.dual_mode = str(dual_mode or "MULTIPLY").upper()
        self.wet_enabled = (
            self.target != "ERASE"
            and isinstance(wet_cfg, dict)
            and float(wet_cfg.get("strength", 0.0)) > 1e-4
        )
        self.wet_radius = max(3, min(min(32, self.tile_size), int(round(float((wet_cfg or {}).get("width", 0.12)) * float(base_diam_px))))) if self.wet_enabled else 0
        self.wet_strength = float((wet_cfg or {}).get("strength", 0.5)) if self.wet_enabled else 0.0
        self.wet_darken = float((wet_cfg or {}).get("darken", 0.2)) if self.wet_enabled else 0.0
        self.wet_ridge = float((wet_cfg or {}).get("ridge", 0.0)) if self.wet_enabled else 0.0
        self.constant_opacity = max(0.0, min(1.0, float(constant_opacity)))
        self.mask_value = max(0.0, min(1.0, float(mask_value)))
        self.noise_amount = max(0.0, min(1.0, float(noise_amount)))
        self.noise_cell = max(1.0, float(base_diam_px) * 0.08)
        self.noise_seed = int(noise_seed) & 0xFFFFFFFF
        self.cos_min = float(cos_min)
        self.geo_entry = geo_entry
        self._tiles = {}
        self.touched_keys = set()

    def _ensure_tile(self, key):
        hit = self._tiles.get(key)
        if hit is not None:
            return hit
        udim, tx, ty = key
        ts = self.tile_size
        geo = _GLOBAL_GEO_TILE_CACHE.get_tile(self.geo_entry, key) if self.geo_entry is not None else None
        t = {
            "udim": int(udim), "tx": int(tx), "ty": int(ty),
            "planes": np.zeros((self.num_planes, ts, ts), dtype=np.float32),
            "position": geo["position"] if geo is not None else None,
            "normal": geo["normal"] if geo is not None else None,
            "coverage": geo["coverage"] if geo is not None else None,
            "aabb_lo": geo["aabb_lo"] if geo is not None else (0.0, 0.0, 0.0),
            "aabb_hi": geo["aabb_hi"] if geo is not None else (0.0, 0.0, 0.0),
        }
        self._tiles[key] = t
        return t

    def _candidate_keys_for_dabs(self, dabs):
        ts = self.tile_size
        n_t = max(1, (self.resolution + ts - 1) // ts)
        keys = set()
        if self.footprint == "TEXEL":
            for d in dabs:
                ud = int(d.get("udim") or 1001)
                tx0 = max(0, min(n_t - 1, int(math.floor(d["lo"][0])) // ts))
                tx1 = max(0, min(n_t - 1, max(0, int(math.ceil(d["hi"][0])) - 1) // ts))
                ty0 = max(0, min(n_t - 1, int(math.floor(d["lo"][1])) // ts))
                ty1 = max(0, min(n_t - 1, max(0, int(math.ceil(d["hi"][1])) - 1) // ts))
                for ty in range(ty0, ty1 + 1):
                    for tx in range(tx0, tx1 + 1):
                        keys.add((ud, tx, ty))
            return keys
        if self.geo_entry is None or not self.geo_entry["tile_keys"]:
            return keys
        # Vectorized AABB broadphase across all tiles
        t_keys = self.geo_entry["tile_keys"]
        t_lo = self.geo_entry["tile_lo"]
        t_hi = self.geo_entry["tile_hi"]
        d_lo = np.array([d["lo"] for d in dabs], dtype=np.float32)
        d_hi = np.array([d["hi"] for d in dabs], dtype=np.float32)
        g_lo = d_lo.min(axis=0)
        g_hi = d_hi.max(axis=0)
        broad = np.all((g_hi >= t_lo) & (g_lo <= t_hi), axis=1)
        cand_idx = np.nonzero(broad)[0]
        if cand_idx.size == 0:
            return keys
        sub_lo = t_lo[cand_idx][:, None, :]
        sub_hi = t_hi[cand_idx][:, None, :]
        hit_mask = np.any(np.all((d_hi[None, :, :] >= sub_lo) & (d_lo[None, :, :] <= sub_hi), axis=2), axis=1)
        for idx in cand_idx[hit_mask]:
            keys.add(t_keys[int(idx)])
        return keys

    def add_dabs(self, dabs, tips, *, backend="AUTO"):
        if not dabs:
            return set(), "EMPTY"
        cand = sorted(self._candidate_keys_for_dabs(dabs))
        if not cand:
            return set(), "EMPTY"
        tlist = [self._ensure_tile(k) for k in cand]
        ch_mask = self.channels if self.target == "CHANNELS" else 0
        changed, used = run_pbr_brush_dabs(
            tips, dabs, tlist,
            footprint=self.footprint, resolution=self.resolution, tile_size=self.tile_size,
            plane_flags=self.plane_flags, channels=ch_mask,
            noise_amount=self.noise_amount, noise_cell=self.noise_cell, noise_seed=self.noise_seed,
            cos_min=self.cos_min, backend=backend,
        )
        hit = {cand[i] for i in range(len(cand)) if changed[i]}
        self.touched_keys.update(hit)
        return hit, used

    def resolve_into_buffers(self, pre_rgba_by_udim, pre_rmh_by_udim, out_rgba_by_udim, out_rmh_by_udim,
                             *, keys=None, dither_8bit=False, dither_seed=7, backend="AUTO"):
        ts = self.tile_size
        n_t = max(1, (self.resolution + ts - 1) // ts)
        base_keys = set(keys) if keys is not None else set(self.touched_keys)
        if not base_keys:
            return set(), "EMPTY"
        resolve_keys = set(base_keys)
        active_udims = set(pre_rgba_by_udim.keys())
        if self.wet_enabled:
            for (ud, tx, ty) in list(base_keys):
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        nk = _neighbor_key_with_udim(ud, tx, ty, dx, dy, n_t)
                        if nk is not None and nk[0] in active_udims:
                            resolve_keys.add(nk)
        ordered_keys = sorted(resolve_keys)
        key_to_idx = {k: i for i, k in enumerate(ordered_keys)}
        tlist = [self._ensure_tile(k) for k in ordered_keys]
        neighbors = np.full((len(ordered_keys), 8), -1, dtype=np.int32)
        dirs = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1))
        for i, (ud, tx, ty) in enumerate(ordered_keys):
            for di, (dx, dy) in enumerate(dirs):
                nk = _neighbor_key_with_udim(ud, tx, ty, dx, dy, n_t)
                if nk is not None:
                    ni = key_to_idx.get(nk)
                    if ni is not None:
                        neighbors[i, di] = ni

        in_rgba_tiles, out_rgba_tiles = [], []
        in_rmh_tiles, out_rmh_tiles = [], []
        has_rmh = pre_rmh_by_udim is not None and out_rmh_by_udim is not None
        res = self.resolution
        for (ud, tx, ty) in ordered_keys:
            x0, y0 = tx * ts, ty * ts
            x1, y1 = min(res, x0 + ts), min(res, y0 + ts)
            h_s, w_s = y1 - y0, x1 - x0
            buf_ic = np.zeros((ts, ts, 4), dtype=np.float32)
            src_c = pre_rgba_by_udim.get(ud)
            if src_c is not None and h_s > 0 and w_s > 0:
                buf_ic[:h_s, :w_s] = src_c[y0:y1, x0:x1]
            in_rgba_tiles.append(buf_ic)
            out_rgba_tiles.append(buf_ic.copy())
            if has_rmh and ud in pre_rmh_by_udim:
                buf_ir = np.zeros((ts, ts, 4), dtype=np.float32)
                if h_s > 0 and w_s > 0:
                    buf_ir[:h_s, :w_s] = pre_rmh_by_udim[ud][y0:y1, x0:x1]
                in_rmh_tiles.append(buf_ir)
                out_rmh_tiles.append(buf_ir.copy())
            else:
                in_rmh_tiles.append(None)
                out_rmh_tiles.append(None)

        used = run_pbr_stroke_resolve(
            tlist, neighbors, in_rgba_tiles, in_rmh_tiles if has_rmh else None,
            out_rgba_tiles, out_rmh_tiles if has_rmh else None,
            resolution=res, tile_size=ts, plane_flags=self.plane_flags,
            target=self.target, channels=self.channels, dual_enabled=self.dual_enabled,
            dual_mode=self.dual_mode, wet_enabled=self.wet_enabled, wet_radius=self.wet_radius,
            wet_strength=self.wet_strength, wet_darken=self.wet_darken, wet_ridge=self.wet_ridge,
            constant_opacity=self.constant_opacity, mask_value=self.mask_value,
            dither_8bit=dither_8bit, dither_seed=dither_seed, backend=backend,
        )

        for i, (ud, tx, ty) in enumerate(ordered_keys):
            x0, y0 = tx * ts, ty * ts
            x1, y1 = min(res, x0 + ts), min(res, y0 + ts)
            h_s, w_s = y1 - y0, x1 - x0
            if h_s <= 0 or w_s <= 0:
                continue
            dst_c = out_rgba_by_udim.get(ud)
            if dst_c is not None:
                dst_c[y0:y1, x0:x1] = out_rgba_tiles[i][:h_s, :w_s]
            if has_rmh and out_rmh_tiles[i] is not None and ud in out_rmh_by_udim:
                out_rmh_by_udim[ud][y0:y1, x0:x1] = out_rmh_tiles[i][:h_s, :w_s]
        return resolve_keys, used

    def cancel(self):
        self._tiles.clear()
        self.touched_keys.clear()
