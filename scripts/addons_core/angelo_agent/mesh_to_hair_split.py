# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy spatial hash grid, color/despill math, mesh welding, and chroma-key splitting (zero bpy)."""

from collections import deque
import math

import numpy as np


# ---------------------------------------------------------------------------
# Fast pure-NumPy 3D spatial index (avoids scipy dependency)
# ---------------------------------------------------------------------------

class SpatialGrid3D:
    """Uniform 3D hash grid with exact radius-expanding k-NN queries in pure NumPy."""

    def __init__(self, points, cell_size=None):
        pts = np.asarray(points, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
            self.pts = np.zeros((0, 3), dtype=np.float64)
            self.cell_size = 1.0
            self.origin = np.zeros(3, dtype=np.float64)
            self.buckets = {}
            return
        self.pts = pts
        pmin = pts.min(axis=0)
        pmax = pts.max(axis=0)
        span = np.maximum(pmax - pmin, 1e-6)
        diag = float(np.linalg.norm(span))
        if cell_size is None or cell_size <= 0.0:
            target_cells = max(4.0, math.sqrt(max(1.0, len(pts) / 10.0)))
            cell_size = max(diag / target_cells, 1e-4)
        self.cell_size = float(cell_size)
        self.origin = pmin
        coords = np.floor((pts - self.origin) / self.cell_size).astype(np.int64)
        buckets = {}
        for idx, (cx, cy, cz) in enumerate(coords):
            key = (int(cx), int(cy), int(cz))
            buckets.setdefault(key, []).append(idx)
        self.buckets = {k: np.asarray(v, dtype=np.int32) for k, v in buckets.items()}

    def query_k(self, query_pt, k=1, max_ring=4):
        """Return ``(indices, distances)`` for up to ``k`` nearest points to ``query_pt``."""
        if len(self.pts) == 0:
            return np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.float64)
        k = max(1, min(int(k), len(self.pts)))
        q = np.asarray(query_pt, dtype=np.float64)
        cx, cy, cz = np.floor((q - self.origin) / self.cell_size).astype(np.int64)
        cx, cy, cz = int(cx), int(cy), int(cz)

        found = []
        done_ring = None
        for r in range(0, max_ring + 1):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    for dz in range(-r, r + 1):
                        if r > 0 and max(abs(dx), abs(dy), abs(dz)) != r:
                            continue
                        arr = self.buckets.get((cx + dx, cy + dy, cz + dz))
                        if arr is not None:
                            found.append(arr)
            total = sum(len(a) for a in found)
            if total >= k:
                if done_ring is None:
                    done_ring = r + 1
                elif r >= done_ring:
                    break

        if found:
            cand = np.concatenate(found)
            diff = self.pts[cand] - q
            d2 = np.einsum("ij,ij->i", diff, diff)
            if len(cand) > k:
                part = np.argpartition(d2, k - 1)[:k]
                order = part[np.argsort(d2[part])]
            else:
                order = np.argsort(d2)
            sel = cand[order]
            return sel, np.sqrt(np.maximum(d2[order], 0.0))

        diff = self.pts - q
        d2 = np.einsum("ij,ij->i", diff, diff)
        if len(self.pts) > k:
            part = np.argpartition(d2, k - 1)[:k]
            order = part[np.argsort(d2[part])]
        else:
            order = np.argsort(d2)
        return order.astype(np.int32), np.sqrt(np.maximum(d2[order], 0.0))

    def query_batch_nearest(self, query_pts):
        """Return ``(indices, distances)`` for the single nearest point to each query point."""
        q = np.asarray(query_pts, dtype=np.float64)
        n = len(q)
        if n == 0 or len(self.pts) == 0:
            return np.zeros(n, dtype=np.int32), np.full(n, np.inf, dtype=np.float64)
        if len(self.pts) <= 4096 and n <= 8192:
            idx_out = np.empty(n, dtype=np.int32)
            dist_out = np.empty(n, dtype=np.float64)
            p_norm2 = np.einsum("ij,ij->i", self.pts, self.pts)
            chunk = 512
            for s in range(0, n, chunk):
                qc = q[s:s + chunk]
                q_norm2 = np.einsum("ij,ij->i", qc, qc)[:, None]
                d2 = np.maximum(q_norm2 + p_norm2[None, :] - 2.0 * (qc @ self.pts.T), 0.0)
                imin = np.argmin(d2, axis=1)
                idx_out[s:s + chunk] = imin
                dist_out[s:s + chunk] = np.sqrt(d2[np.arange(len(qc)), imin])
            return idx_out, dist_out

        idx_out = np.empty(n, dtype=np.int32)
        dist_out = np.empty(n, dtype=np.float64)
        for i in range(n):
            ii, dd = self.query_k(q[i], k=1, max_ring=4)
            idx_out[i] = ii[0]
            dist_out[i] = dd[0]
        return idx_out, dist_out


# ---------------------------------------------------------------------------
# Color math: sRGB<->Linear, HSV conversion, chroma-key split & despill
# ---------------------------------------------------------------------------

def srgb_to_linear(rgb):
    """Exact IEC 61966-2-1 sRGB [0, 1] -> Scene Linear RGB."""
    c = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def rgb_to_hsv_array(rgb):
    """Vectorized RGB [0, 1] -> HSV (H in [0, 1), S in [0, 1], V in [0, 1])."""
    arr = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    h = np.zeros_like(cmax)
    nz = delta > 1e-7
    rm = nz & (cmax == r)
    gm = nz & (cmax == g) & (~rm)
    bm = nz & (~rm) & (~gm)
    h[rm] = ((g[rm] - b[rm]) / delta[rm]) % 6.0
    h[gm] = ((b[gm] - r[gm]) / delta[gm]) + 2.0
    h[bm] = ((r[bm] - g[bm]) / delta[bm]) + 4.0
    h = (h / 6.0) % 1.0

    s = np.where(cmax > 1e-7, delta / np.maximum(cmax, 1e-7), 0.0)
    v = cmax
    return np.stack([h, s, v], axis=-1)


def despill_rgb(rgb, key_rgb=(0.22, 0.92, 0.22), strength=0.85):
    """Suppress chroma-key spill along any dominant key channel without turning tips grey."""
    arr = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0).copy()
    st = float(np.clip(strength, 0.0, 1.0))
    if st <= 1e-6 or arr.size == 0:
        return arr
    key = np.clip(np.asarray(key_rgb, dtype=np.float64)[:3], 0.0, 1.0)
    if float(key.max() - key.min()) < 0.15:
        return arr
    dom = int(np.argmax(key))
    others = [c for c in (0, 1, 2) if c != dom]
    a, b = others[0], others[1]
    ref_lvl = np.maximum(arr[..., a], arr[..., b]) * 0.65 + 0.35 * 0.5 * (arr[..., a] + arr[..., b])
    excess = np.maximum(0.0, arr[..., dom] - ref_lvl)
    arr[..., dom] = np.clip(arr[..., dom] - st * excess, 0.0, 1.0)
    boost = 0.12 * st * excess
    arr[..., a] = np.clip(arr[..., a] + boost, 0.0, 1.0)
    arr[..., b] = np.clip(arr[..., b] + boost * 0.7, 0.0, 1.0)
    return arr


def _compact_submesh(verts, tris, mask, tri_rgb=None):
    """Extract triangles selected by boolean ``mask`` and compact their vertex table."""
    sel_tris = tris[mask]
    if len(sel_tris) == 0:
        empty_v = np.zeros((0, 3), dtype=np.float64)
        empty_t = np.zeros((0, 3), dtype=np.int32)
        empty_c = np.zeros((0, 3), dtype=np.float64) if tri_rgb is not None else None
        return empty_v, empty_t, empty_c
    uniq, inv = np.unique(sel_tris.ravel(), return_inverse=True)
    new_v = verts[uniq].copy()
    new_t = inv.reshape(-1, 3).astype(np.int32)
    new_c = tri_rgb[mask].copy() if tri_rgb is not None else None
    return new_v, new_t, new_c


def weld_coincident_vertices(verts, tris, tol=None):
    """Weld duplicate vertices introduced by glTF/Tripo/FBX UV and normal seam splits.

    Returns ``(welded_verts, welded_tris, old_to_new_idx)`` in O(V log V) pure NumPy.
    Crucial so Multi-Source Dijkstra and triangle adjacency stay connected across UV islands.
    """
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    if len(v) == 0 or len(t) == 0:
        return v.copy(), t.copy(), np.arange(len(v), dtype=np.int32)
    span = float(np.linalg.norm(v.max(axis=0) - v.min(axis=0)))
    eps = float(max(1e-6, span * 5e-4)) if (tol is None or tol <= 0.0) else float(tol)
    q = np.round(v / eps).astype(np.int64)
    # Lexicographical unique over quantized 3D coordinates.
    _, first_idx, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    # Average positions of welded duplicates for exact sub-tolerance centering.
    nw = len(first_idx)
    w_verts = np.zeros((nw, 3), dtype=np.float64)
    w_cnt = np.zeros(nw, dtype=np.float64)
    np.add.at(w_verts, inv, v)
    np.add.at(w_cnt, inv, 1.0)
    w_verts /= np.maximum(w_cnt[:, None], 1.0)
    w_tris = inv[t].astype(np.int32)
    return w_verts, w_tris, inv.astype(np.int32)


def _triangle_adjacency(tris, verts=None):
    """Build triangle-to-triangle adjacency list via shared undirected edges (welding split seams)."""
    if verts is not None and len(verts) > 0 and len(tris) > 0:
        _, tris, _ = weld_coincident_vertices(verts, tris)
    n = len(tris)
    adj = [[] for _ in range(n)]
    edge_map = {}
    for ti in range(n):
        v0, v1, v2 = int(tris[ti, 0]), int(tris[ti, 1]), int(tris[ti, 2])
        for a, b in ((v0, v1), (v1, v2), (v2, v0)):
            if a == b:
                continue
            e = (a, b) if a < b else (b, a)
            prev = edge_map.get(e)
            if prev is None:
                edge_map[e] = ti
            else:
                adj[prev].append(ti)
                adj[ti].append(prev)
    return adj


def chroma_key_split_mesh(verts, tris, tri_rgb=None, mode="AUTO",
                          key_rgb=(0.22, 0.92, 0.22), threshold=0.36, *,
                          return_mask=False):
    """Split a fused mannequin+hair mesh (e.g. Tripo green-mannequin GLB) into hair and mannequin.

    Returns ``(hair_v, hair_t, hair_rgb, mann_v, mann_t, info)``.
    """
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    c = None if tri_rgb is None else np.clip(np.asarray(tri_rgb, dtype=np.float64), 0.0, 1.0)
    m = str(mode or "AUTO").upper()
    if len(t) == 0 or len(v) == 0:
        raise ValueError("Source hair mesh has no triangles")

    if m == "OFF" or c is None or len(c) != len(t):
        if m == "FORCE" and (c is None or len(c) != len(t)):
            raise ValueError("chroma_key_mode='FORCE' requires texture, vertex color, or material color data")
        res = (v.copy(), t.copy(), (None if c is None else c.copy()), np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int32), {
            "keyed": False, "mode": m, "mannequin_tris": 0, "hair_tris": int(len(t)),
        })
        return (*res, np.zeros(len(t), dtype=bool)) if return_mask else res

    key = np.clip(np.asarray(key_rgb, dtype=np.float64)[:3], 0.0, 1.0)
    key_hsv = rgb_to_hsv_array(key[None, :])[0]
    hsv = rgb_to_hsv_array(c)
    th = float(np.clip(threshold, 0.05, 0.9))

    if key_hsv[1] >= 0.20:
        dh = np.abs(hsv[:, 0] - key_hsv[0])
        dh = np.minimum(dh, 1.0 - dh)
        h_tol = float(np.clip(0.15 * (th / 0.36), 0.04, 0.25))
        s_min = float(np.clip(0.54 - th, 0.16, 0.55))
        dom = int(np.argmax(key))
        others = [ch for ch in (0, 1, 2) if ch != dom]
        dom_excess = c[:, dom] - np.maximum(c[:, others[0]], c[:, others[1]])

        h_score = np.clip(1.0 - dh / h_tol, 0.0, 1.0)
        s_score = np.clip((hsv[:, 1] - s_min) / max(0.18, 1.0 - s_min), 0.0, 1.0)
        v_ok = (hsv[:, 2] >= 0.06).astype(np.float64)
        e_ok = np.clip((dom_excess + 0.02) / 0.14, 0.0, 1.0)
        score = h_score * s_score * v_ok * (0.35 + 0.65 * e_ok)
    else:
        dist = np.linalg.norm(c - key[None, :], axis=1)
        score = np.clip(1.0 - dist / max(0.08, th), 0.0, 1.0)

    strong = score >= 0.42
    soft = score >= 0.18

    keyed_mask = strong.copy()
    if np.any(strong) and np.any(soft & ~strong):
        adj = _triangle_adjacency(t, verts=v)
        frontier = list(np.flatnonzero(strong))
        for _ring in range(2):
            nxt = []
            for ti in frontier:
                for nb in adj[ti]:
                    if soft[nb] and not keyed_mask[nb]:
                        keyed_mask[nb] = True
                        nxt.append(nb)
            if not nxt:
                break
            frontier = nxt

        hair_mask = ~keyed_mask
        if np.any(hair_mask):
            visited = np.zeros(len(t), dtype=bool)
            comps = []
            for ti in np.flatnonzero(hair_mask):
                if visited[ti]:
                    continue
                q = deque([int(ti)])
                visited[ti] = True
                comp = []
                while q:
                    cur = q.popleft()
                    comp.append(cur)
                    for nb in adj[cur]:
                        if hair_mask[nb] and not visited[nb]:
                            visited[nb] = True
                            q.append(nb)
                comps.append(comp)
            if len(comps) > 1:
                max_sz = max(len(cp) for cp in comps)
                min_keep = max(4, int(0.008 * max_sz))
                for cp in comps:
                    if len(cp) < min_keep:
                        keyed_mask[cp] = True

    keyed_frac = float(np.mean(keyed_mask))
    if m == "AUTO" and not (0.05 <= keyed_frac <= 0.95):
        res = (v.copy(), t.copy(), c.copy(), np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int32), {
            "keyed": False, "mode": m, "mannequin_tris": 0, "hair_tris": int(len(t)),
            "keyed_fraction": round(keyed_frac, 4),
        })
        return (*res, np.zeros(len(t), dtype=bool)) if return_mask else res

    hair_mask = ~keyed_mask
    if not np.any(hair_mask):
        raise ValueError("Chroma-key removed all hair triangles; lower chroma_key_threshold or set chroma_key_mode='OFF'")

    hair_v, hair_t, hair_c = _compact_submesh(v, t, hair_mask, c)
    mann_v, mann_t, _ = _compact_submesh(v, t, keyed_mask, None)
    res = (hair_v, hair_t, hair_c, mann_v, mann_t, {
        "keyed": True, "mode": m,
        "mannequin_tris": int(len(mann_t)),
        "hair_tris": int(len(hair_t)),
        "keyed_fraction": round(keyed_frac, 4),
    })
    return (*res, keyed_mask) if return_mask else res
