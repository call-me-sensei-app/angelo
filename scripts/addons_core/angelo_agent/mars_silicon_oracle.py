# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-04 SILICON-ORACLE: Cross-platform sub-millisecond BVH/RT spatial oracle.

Supports live Blender meshes (``bpy`` + ``mathutils.bvhtree.BVHTree`` + ``_bpy._angelo_scatter_paint``),
native C++17 ``bf_intern_angelo_deformable`` BVH acceleration when loaded, and a pure-NumPy chunk-AABB
Moller-Trumbore raycaster + Baerentzen-Aanaes signed-distance oracle for pre-realization APVM proxy
validation and Blender-free tests. Cross-platform across macOS, Windows, and Linux.
"""

from contextlib import contextmanager
import json, math, time
from . import perf_flags

_BOX_TRIS = ((4, 5, 6), (4, 6, 7), (0, 2, 1), (0, 3, 2), (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5))
_QUAD_TRIS = ((0, 1, 2), (0, 2, 3))
_CHUNK_SIZE = 32
_AZIMUTH_OFFSETS = (0.0, 15.0, -15.0, 30.0, -30.0, 45.0, -45.0, 90.0)

def _try_bpy():
    try: import bpy; return bpy
    except ImportError: return None
def _is_bpy_obj(obj): return (bpy := _try_bpy()) is not None and isinstance(obj, bpy.types.Object)
def _flush_bpy_state(depsgraph=None):
    for obj in (depsgraph, getattr(getattr(_try_bpy(), "context", None), "view_layer", None)):
        if obj is not None and hasattr(obj, "update"):
            try: obj.update()
            except Exception: pass
def _aabb_mesh(lo, hi):
    x0, y0, z0, x1, y1, z1 = float(lo[0]), float(lo[1]), float(lo[2]), float(hi[0]), float(hi[1]), float(hi[2])
    return (((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)), _QUAD_TRIS) if abs(z1 - z0) < 1e-7 else (((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)), _BOX_TRIS)

def _try_scatter_cast(depsgraph, origins, dirs, excluded, max_dist):
    if depsgraph is None: return None
    try:
        import _bpy, numpy as np
        if (mod := getattr(_bpy, "_angelo_scatter_paint", None)) is None or not hasattr(mod, "cast"): return None
        o = np.asarray(origins, dtype=np.float64).reshape(-1, 3)
        pos, nrm, found = mod.cast(depsgraph, o.ravel().tolist(), np.asarray(dirs, dtype=np.float64).ravel().tolist(), list(excluded or ()), None, [float(max_dist)] * len(o))
        hm, hp, hn = np.asarray(found, dtype=bool), np.asarray(pos, dtype=np.float64).reshape(len(o), 3), np.asarray(nrm, dtype=np.float64).reshape(len(o), 3)
        return hm, np.where(hm, np.linalg.norm(hp - o, axis=1), np.inf), hp, hn
    except Exception: return None
def extract_mesh_proxy(obj, *, depsgraph=None, default_name="Object"):
    """Normalize a ``bpy.types.Object``, mesh dict, or AABB proxy into ``(name, verts, tris, src)``."""
    import numpy as np
    if _is_bpy_obj(obj):
        ev = obj.evaluated_get(depsgraph if depsgraph is not None else _try_bpy().context.evaluated_depsgraph_get()); me = ev.to_mesh()
        try:
            me.calc_loop_triangles(); co = np.empty(len(me.vertices) * 3, dtype=np.float64); me.vertices.foreach_get("co", co)
            mat, ti = np.asarray(ev.matrix_world, dtype=np.float64), np.empty(len(me.loop_triangles) * 3, dtype=np.int32); me.loop_triangles.foreach_get("vertices", ti)
            return obj.name, co.reshape(-1, 3) @ mat[:3, :3].T + mat[:3, 3], ti.reshape(-1, 3), obj
        finally: ev.to_mesh_clear()
    get = obj.get if isinstance(obj, dict) else (lambda k, d=None: getattr(obj, k, d)); name = str(get("name", default_name) or default_name)
    if get("verts", None) is not None:
        verts = np.asarray(get("verts"), dtype=np.float64).reshape(-1, 3)
        rt = get("tris", None) if get("tris", None) is not None else ([(int(p[0]), int(p[k]), int(p[k + 1])) for p in get("faces") if len(p) >= 3 for k in range(1, len(p) - 1)] if get("faces", None) is not None else None)
        return name, verts, (np.asarray(rt, dtype=np.int32).reshape(-1, 3) if (rt is not None and len(rt)) else np.zeros((0, 3), dtype=np.int32)), obj
    if get("min", None) is not None and get("max", None) is not None: v, t = _aabb_mesh(get("min"), get("max")); return name, np.asarray(v, dtype=np.float64), np.asarray(t, dtype=np.int32), obj
    raise TypeError(f"Cannot extract mesh geometry from {type(obj).__name__} ({name!r})")
def translate_object(obj, delta, *, depsgraph=None):
    """Apply world-space ``(dx, dy, dz)`` translation to a Blender object or mesh/AABB proxy."""
    import numpy as np; d = np.asarray(delta, dtype=np.float64).reshape(3)
    if _is_bpy_obj(obj): obj.location.x += float(d[0]); obj.location.y += float(d[1]); obj.location.z += float(d[2]); _flush_bpy_state(depsgraph); return
    if isinstance(obj, dict):
        if obj.get("verts") is not None: v = np.asarray(obj["verts"], dtype=np.float64).reshape(-1, 3) + d; obj["verts"] = v if isinstance(obj["verts"], np.ndarray) else v.tolist()
        for k in ("min", "max", "location"):
            if obj.get(k) is not None: obj[k] = [float(obj[k][i]) + float(d[i]) for i in range(3)]
        return
    if hasattr(obj, "verts"): obj.verts = np.asarray(obj.verts, dtype=np.float64).reshape(-1, 3) + d
    if getattr(obj, "location", None) is not None: obj.location = [float(obj.location[i]) + float(d[i]) for i in range(3)]


class SpatialMeshBVH:
    """Chunk-AABB accelerated triangle BVH with exact raycast & lazy Baerentzen-Aanaes SDF."""

    def __init__(self, name, verts, tris, *, src=None, use_native=True):
        import numpy as np
        self.name, self.src = str(name), src
        self.verts = np.ascontiguousarray(verts, dtype=np.float64).reshape(-1, 3)
        self.tris = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
        self.backend, self._native, self._blender_bvh, self.chunks, self._sdf_ready = "NUMPY_BVH", None, None, (), False
        self.aabb_min = self.verts.min(axis=0) if len(self.verts) else np.zeros(3)
        self.aabb_max = self.verts.max(axis=0) if len(self.verts) else np.zeros(3)
        if not len(self.verts) or not len(self.tris):
            self.v0 = self.v1 = self.v2 = self.face_n = np.zeros((0, 3)); return
        v0, v1, v2 = self.verts[self.tris[:, 0]], self.verts[self.tris[:, 1]], self.verts[self.tris[:, 2]]
        tc = (v0 + v1 + v2) * (1.0 / 3.0)
        if len(self.tris) > _CHUNK_SIZE:
            order = np.argsort(tc[:, int(np.argmax(self.aabb_max - self.aabb_min))], kind="mergesort")
            self.tris, v0, v1, v2, tc = np.ascontiguousarray(self.tris[order], dtype=np.int32), v0[order], v1[order], v2[order], tc[order]
        self.v0, self.v1, self.v2, self.e1, self.e2, self.tri_c = v0, v1, v2, v1 - v0, v2 - v0, tc
        raw_n = np.cross(self.e1, self.e2)
        self.face_n = raw_n / np.maximum(np.linalg.norm(raw_n, axis=1, keepdims=True), 1e-12)
        self.chunks = tuple((s, min(s + _CHUNK_SIZE, len(self.tris)), np.minimum(np.minimum(v0[s:s + _CHUNK_SIZE].min(axis=0), v1[s:s + _CHUNK_SIZE].min(axis=0)), v2[s:s + _CHUNK_SIZE].min(axis=0)), np.maximum(np.maximum(v0[s:s + _CHUNK_SIZE].max(axis=0), v1[s:s + _CHUNK_SIZE].max(axis=0)), v2[s:s + _CHUNK_SIZE].max(axis=0))) for s in range(0, len(self.tris), _CHUNK_SIZE))
        self.chunk_min, self.chunk_max = np.asarray([c[2] for c in self.chunks]), np.asarray([c[3] for c in self.chunks])
        if use_native and len(self.tris) >= 16:
            try:
                from . import deformable_bvh_bridge as dbb
                if (nb := dbb.try_create_native_bvh(self.verts, self.tris)) is not None: self._native, self.backend = nb, "NATIVE_CPP_BVH"
            except Exception: pass
        if self._native is None and _is_bpy_obj(src):
            try:
                from mathutils.bvhtree import BVHTree
                self._blender_bvh, self.backend = BVHTree.FromPolygons(self.verts.tolist(), self.tris.tolist()), "BLENDER_BVH"
            except Exception: pass

    def close(self):
        if self._native is not None: self._native.close(); self._native = None

    def _ensure_sdf(self):
        if self._sdf_ready: return
        import numpy as np
        self.tri_c2 = np.sum(self.tri_c * self.tri_c, axis=1)
        self.tri_r = np.maximum(np.maximum(np.linalg.norm(self.v0 - self.tri_c, axis=1), np.linalg.norm(self.v1 - self.tri_c, axis=1)), np.linalg.norm(self.v2 - self.tri_c, axis=1))
        self._ab, self._ac = self.v1 - self.v0, self.v2 - self.v0; self._d = (np.sum(self._ab * self._ab, axis=1), np.sum(self._ab * self._ac, axis=1), np.sum(self._ac * self._ac, axis=1))
        vn, pts = np.zeros((len(self.verts), 3)), (self.v0, self.v1, self.v2)
        for s in range(3):
            a, b = pts[(s + 1) % 3] - pts[s], pts[(s + 2) % 3] - pts[s]
            np.add.at(vn, self.tris[:, s], self.face_n * np.arccos(np.clip(np.einsum("ij,ij->i", a, b) / np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-12), -1.0, 1.0))[:, None])
        self.vert_n = vn / np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
        edge_acc, t_list = {}, self.tris.tolist()
        for ti, (a, b, c) in enumerate(t_list):
            for u, v in ((a, b), (b, c), (c, a)):
                k = (u, v) if u < v else (v, u)
                edge_acc[k] = self.face_n[ti].copy() if k not in edge_acc else (edge_acc[k] + self.face_n[ti])
        self.tri_edge_n = np.asarray([[(v / ln if (ln := float(np.linalg.norm(v := edge_acc[(u, w) if u < w else (w, u)]))) > 1e-12 else self.face_n[ti]) for u, w in ((a, b), (b, c), (c, a))] for ti, (a, b, c) in enumerate(t_list)], dtype=np.float64)
        self._sdf_ready = True

    def raycast_batch(self, origins, dirs, max_dist=1e6):
        """Return ``(hit_mask, hit_dist, hit_pos, hit_normal)`` for ``(R, 3)`` rays."""
        import numpy as np
        orig, d_raw = np.asarray(origins, dtype=np.float64).reshape(-1, 3), np.asarray(dirs, dtype=np.float64).reshape(-1, 3)
        nr = len(orig); hit, hdist, hpos, hnrm = np.zeros(nr, dtype=bool), np.full(nr, np.inf), np.zeros((nr, 3)), np.zeros((nr, 3))
        if nr == 0 or not len(self.tris): return hit, hdist, hpos, hnrm
        d = d_raw / np.maximum(np.linalg.norm(d_raw, axis=1, keepdims=True), 1e-12)
        if self._native is not None and (res := self._native.raycast_batch(orig, d, max_dist=float(max_dist))) is not None:
            m = (res[3] >= 0) & (res[2] <= float(max_dist))
            hit[m], hdist[m], hpos[m], hnrm[m] = True, res[2][m], res[0][m], res[1][m]
            return hit, hdist, hpos, hnrm
        if self._blender_bvh is not None:
            from mathutils import Vector
            for i in range(nr):
                loc, nrm, idx, dist = self._blender_bvh.ray_cast(Vector(orig[i]), Vector(d[i]), float(max_dist))
                if idx is not None and dist <= max_dist: hit[i], hdist[i], hpos[i], hnrm[i] = True, float(dist), (loc.x, loc.y, loc.z), (nrm.x, nrm.y, nrm.z)
            return hit, hdist, hpos, hnrm
        inv_d = np.where(np.abs(d) > 1e-12, 1.0 / np.where(np.abs(d) > 1e-12, d, 1.0), np.copysign(1e12, d))
        t1, t2 = (self.aabb_min[None, :] - orig) * inv_d, (self.aabb_max[None, :] - orig) * inv_d
        tmin, tmax = np.maximum.reduce(np.minimum(t1, t2), axis=1), np.minimum.reduce(np.maximum(t1, t2), axis=1)
        active = np.flatnonzero((tmax >= np.maximum(tmin, 0.0)) & (tmin <= max_dist))
        if not len(active): return hit, hdist, hpos, hnrm
        if len(self.chunks) == 1: cmask = np.ones((len(active), 1), dtype=bool)
        else:
            ct1, ct2 = (self.chunk_min[None, :, :] - orig[active, None, :]) * inv_d[active, None, :], (self.chunk_max[None, :, :] - orig[active, None, :]) * inv_d[active, None, :]
            ctmin, ctmax = np.maximum.reduce(np.minimum(ct1, ct2), axis=2), np.minimum.reduce(np.maximum(ct1, ct2), axis=2)
            cmask = (ctmax >= np.maximum(ctmin, 0.0)) & (ctmin <= max_dist)
        for ci, (s, e, _, _) in enumerate(self.chunks):
            if not len(r_sub := np.flatnonzero(cmask[:, ci])): continue
            ri = active[r_sub]; ro, rd, e1, e2, v0 = orig[ri], d[ri], self.e1[s:e], self.e2[s:e], self.v0[s:e]
            pvec = np.cross(rd[:, None, :], e2[None, :, :]); det = np.einsum("ijk,jk->ij", pvec, e1)
            ok = np.abs(det) > 1e-10; inv_det = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
            tvec = ro[:, None, :] - v0[None, :, :]; u = np.einsum("ijk,ijk->ij", tvec, pvec) * inv_det
            qvec = np.cross(tvec, e1[None, :, :]); v, t = np.einsum("ik,ijk->ij", rd, qvec) * inv_det, np.einsum("ijk,jk->ij", qvec, e2) * inv_det
            t_f = np.where(ok & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1.0 + 1e-6) & (t >= 0.0) & (t <= max_dist), t, np.inf)
            bl = np.argmin(t_f, axis=1); bt = t_f[np.arange(len(ri)), bl]
            if np.any(better := bt < hdist[ri]):
                upd = ri[better]; hit[upd], hdist[upd], hpos[upd], hnrm[upd] = True, bt[better], orig[upd] + d[upd] * bt[better, None], self.face_n[s + bl[better]]
        return hit, hdist, hpos, hnrm

    def query_signed(self, points):
        """Return ``(nearest, pseudo_normal, signed_dist)`` via exact sphere-pruned Ericson queries."""
        import numpy as np
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3); n = len(pts)
        if n == 0 or not len(self.tris): return np.zeros((n, 3)), np.zeros((n, 3)), np.full(n, np.inf)
        if self._native is not None: return self._native.query(pts)
        self._ensure_sdf()
        bq, bn, bd2 = np.zeros((n, 3)), np.zeros((n, 3)), np.full(n, np.inf)
        for s0 in range(0, n, 256):
            p = pts[s0:s0 + 256]; m = len(p)
            dc = np.sqrt(np.maximum(np.sum(p * p, axis=1, keepdims=True) + self.tri_c2[None, :] - 2.0 * (p @ self.tri_c.T), 0.0))
            pi, ti = np.nonzero(dc - self.tri_r[None, :] <= np.min(dc, axis=1)[:, None] + 1e-9)
            q, d2, feat = _closest_pts_flat(p[pi], self.v0[ti], self.v1[ti], self.v2[ti], self._ab[ti], self._ac[ti], self._d[0][ti], self._d[1][ti], self._d[2][ti])
            order = np.lexsort((d2, pi)); sp = pi[order]
            first = np.empty(m, dtype=np.int32); first[0] = 0
            if m > 1: first[1:] = np.flatnonzero(sp[1:] != sp[:-1]) + 1
            win = order[first]; bt, bf, out_n = ti[win], feat[win], self.face_n[ti[win]].copy()
            for sl in range(3):
                if np.any(mv := bf == sl): out_n[mv] = self.vert_n[self.tris[bt[mv], sl]]
                if np.any(me := bf == 3 + sl): out_n[me] = self.tri_edge_n[bt[me], sl]
            bq[s0:s0 + m], bn[s0:s0 + m], bd2[s0:s0 + m] = q[win], out_n, d2[win]
        return bq, bn, np.where(np.einsum("ij,ij->i", pts - bq, bn) < 0.0, -1.0, 1.0) * np.sqrt(np.maximum(bd2, 0.0))

def _closest_pts_flat(p, a, b, c, ab=None, ac=None, ab2=None, ab_ac=None, ac2=None):
    import numpy as np
    if ab is None: ab, ac = b - a, c - a; ab2, ab_ac, ac2 = np.sum(ab * ab, axis=1), np.sum(ab * ac, axis=1), np.sum(ac * ac, axis=1)
    ap = p - a; d1, d2 = np.sum(ab * ap, axis=1), np.sum(ac * ap, axis=1); d3, d4, d5, d6 = d1 - ab2, d2 - ab_ac, d1 - ab_ac, d2 - ac2
    vc, vb, va = d1 * d4 - d3 * d2, d5 * d2 - d1 * d6, d3 * d6 - d5 * d4
    inv = 1.0 / np.maximum(va + vb + vc, 1e-18)
    q, feat = a + ab * (vb * inv)[:, None] + ac * (vc * inv)[:, None], np.full(len(p), 6, dtype=np.int8)
    for mask, val, fid in (
        ((va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0), b + (c - b) * ((d4 - d3) / np.maximum((d4 - d3) + (d5 - d6), 1e-18))[:, None], 4),
        ((vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0), a + ac * (d2 / np.maximum(d2 - d6, 1e-18))[:, None], 5),
        ((vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0), a + ab * (d1 / np.maximum(d1 - d3, 1e-18))[:, None], 3),
        ((d6 >= 0.0) & (d5 <= d6), c, 2), ((d3 >= 0.0) & (d4 <= d3), b, 1), ((d1 <= 0.0) & (d2 <= 0.0), a, 0),
    ):
        if np.any(mask): q[mask], feat[mask] = val[mask], fid
    return q, np.sum((p - q) ** 2, axis=1), feat

@contextmanager
def _open_bvhs(objs, *, depsgraph=None, prefix="Obj"):
    bvhs, owns = [], []
    try:
        for i, o in enumerate(objs or ()):
            if isinstance(o, SpatialMeshBVH): bvhs.append(o); owns.append(False)
            else: nm, v, t, src = extract_mesh_proxy(o, depsgraph=depsgraph, default_name=f"{prefix}_{i}"); bvhs.append(SpatialMeshBVH(nm, v, t, src=src)); owns.append(True)
        yield bvhs
    finally:
        for b, own in zip(bvhs, owns):
            if own: b.close()

@contextmanager
def _open_subject_and_scene(subject_objects, scene_objects, depsgraph):
    s_list = list(subject_objects or ()); s_ids = {id(o) for o in s_list}
    with _open_bvhs(s_list, depsgraph=depsgraph, prefix="Subject") as sb, _open_bvhs([o for o in (scene_objects or ()) if id(o) not in s_ids], depsgraph=depsgraph, prefix="Scene") as ob:
        sn = {b.name for b in sb}; yield sb, [b for b in ob if b.name not in sn]

def _sample_bottom_points(bvh, max_samples=64):
    import numpy as np
    if not len(bvh.verts): return np.zeros((0, 3))
    z_min, h = float(bvh.aabb_min[2]), max(float(bvh.aabb_max[2] - bvh.aabb_min[2]), 1e-4)
    low_v = bvh.verts[bvh.verts[:, 2] <= z_min + max(1e-4, 0.02 * h)]
    pts = [low_v[:: max(1, len(low_v) // max(1, max_samples // 2))][: max_samples // 2]] if len(low_v) else []
    if len(bvh.tris):
        dt = np.flatnonzero(bvh.face_n[:, 2] < -1e-3)
        if not len(dt): dt = np.flatnonzero(np.minimum(np.minimum(bvh.v0[:, 2], bvh.v1[:, 2]), bvh.v2[:, 2]) <= z_min + 0.15 * h)
        if len(dt) and (rem := max(0, max_samples - sum(len(p) for p in pts))) > 0:
            side = max(1, int(math.ceil(math.sqrt(max(1, math.ceil(rem / len(dt)))))))
            bary = np.asarray([(1.0 - (i + 1 / 3) / side - (j + 1 / 3) / side, (i + 1 / 3) / side, (j + 1 / 3) / side) for i in range(side) for j in range(side - i)])
            samp = (bary[None, :, 0:1] * bvh.v0[dt, None, :] + bary[None, :, 1:2] * bvh.v1[dt, None, :] + bary[None, :, 2:3] * bvh.v2[dt, None, :]).reshape(-1, 3)
            pts.append(samp[np.linspace(0, len(samp) - 1, rem, dtype=np.int32)] if len(samp) > rem else samp)
    return np.vstack(pts)[:max_samples] if pts else bvh.verts[:max_samples]

def ground_object(obj_or_mesh, support_objects, *, max_drop=50.0, clearance=0.0, apply=False, max_samples=64, depsgraph=None, environ=None):
    """Snap ``obj_or_mesh`` flush onto ``support_objects`` (or ``Z=0`` fallback) with zero float/sink."""
    t0 = time.perf_counter()
    if not perf_flags.mars_rt_oracle(environ=environ):
        return {"disabled": True, "dz": 0.0, "grounded": False, "support": None, "support_normal": [0.0, 0.0, 1.0], "contact_points": 0, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4), "backend": "DISABLED"}
    import numpy as np
    with _open_bvhs([obj_or_mesh], depsgraph=depsgraph, prefix="Target") as ob_l, _open_bvhs([s for s in (support_objects or ()) if s is not obj_or_mesh], depsgraph=depsgraph, prefix="Support") as sup_bvhs:
        ob = ob_l[0]; pts = _sample_bottom_points(ob, max_samples=max_samples)
        if not len(pts): return {"dz": 0.0, "grounded": False, "support": None, "support_normal": [0.0, 0.0, 1.0], "contact_points": 0, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4), "backend": ob.backend}
        n_pts, obj_h = len(pts), max(float(ob.aabb_max[2] - ob.aabb_min[2]), 0.05)
        dn_o, dn_d, up_d = pts.copy(), np.tile((0.0, 0.0, -1.0), (n_pts, 1)), np.tile((0.0, 0.0, 1.0), (n_pts, 1)); dn_o[:, 2] += 1e-4
        best_dz, best_sup, best_nrm, hit_any, backend = np.full(n_pts, -np.inf), [None] * n_pts, np.tile((0.0, 0.0, 1.0), (n_pts, 1)), np.zeros(n_pts, dtype=bool), ob.backend
        if not sup_bvhs and depsgraph is not None and _is_bpy_obj(obj_or_mesh) and (sc := _try_scatter_cast(depsgraph, dn_o, dn_d, [obj_or_mesh], float(max_drop) + 1e-4)) is not None and np.any(sc[0]):
            backend, dz_c = "BLENDER_SCATTER_CAST", (sc[2][:, 2] + float(clearance)) - pts[:, 2]
            for i in np.flatnonzero(sc[0]): best_dz[i], best_sup[i], best_nrm[i], hit_any[i] = float(dz_c[i]), "SCENE", sc[3][i], True
        for sb in sup_bvhs:
            backend = sb.backend if sb.backend != "NUMPY_BVH" else backend
            if sb.aabb_max[0] < ob.aabb_min[0] - 1e-5 or sb.aabb_min[0] > ob.aabb_max[0] + 1e-5 or sb.aabb_max[1] < ob.aabb_min[1] - 1e-5 or sb.aabb_min[1] > ob.aabb_max[1] + 1e-5: continue
            h_dn, _, p_dn, n_dn = sb.raycast_batch(dn_o, dn_d, max_dist=float(max_drop) + 1e-4)
            is_below = (sb.aabb_min[2] < ob.aabb_min[2] - 1e-4) and (sb.aabb_max[2] < ob.aabb_max[2] - 1e-4)
            z_ov = (sb.aabb_min[2] < ob.aabb_max[2] - 1e-4) and (sb.aabb_max[2] > ob.aabb_min[2] - 1e-4)
            need_up = (is_below & h_dn & (n_dn[:, 2] < -1e-3)) | (z_ov & (~h_dn) & (pts[:, 2] <= sb.aabb_max[2] + 1e-4))
            up_hit, p_up, n_up = np.zeros(n_pts, dtype=bool), np.zeros_like(p_dn), np.zeros_like(n_dn)
            if np.any(need_up): ui = np.flatnonzero(need_up); up_hit[ui], _, p_up[ui], n_up[ui] = sb.raycast_batch(pts[ui], up_d[ui], max_dist=min(float(max_drop), (obj_h + 2.0) if is_below else max(obj_h - 1e-4, 1e-3)))
            use_up, use_dn = up_hit & (n_up[:, 2] >= -1e-3), h_dn & ((n_dn[:, 2] >= -1e-3) | is_below)
            if not np.any(use_up | use_dn): continue
            hz, hn = np.where(use_up, p_up[:, 2], p_dn[:, 2]), np.where(use_up[:, None], n_up, n_dn)
            hn = np.where(hn[:, 2:3] < 0.0, -hn, hn); dz_c = (hz + float(clearance)) - pts[:, 2]
            for i in np.flatnonzero((use_up | use_dn) & (dz_c > best_dz)): best_dz[i], best_sup[i], best_nrm[i], hit_any[i] = float(dz_c[i]), sb.name, hn[i], True
        if np.any(hit_any):
            hi = int(np.argmax(np.where(hit_any, best_dz, -np.inf)))
            dz, sup_name, sup_n, c_pts, grounded = float(best_dz[hi]), best_sup[hi], best_nrm[hi].tolist(), int(np.count_nonzero(hit_any & (np.abs(best_dz - best_dz[hi]) <= 1e-3))), True
        else:
            dz0 = float(clearance) - float(ob.aabb_min[2]); grounded = dz0 >= -float(max_drop)
            dz, sup_name, sup_n, c_pts = (dz0, "GROUND_Z0", [0.0, 0.0, 1.0], int(np.count_nonzero(pts[:, 2] <= float(ob.aabb_min[2]) + 1e-3))) if grounded else (0.0, None, [0.0, 0.0, 1.0], 0)
        if apply and grounded and abs(dz) > 1e-9: translate_object(obj_or_mesh, (0.0, 0.0, dz), depsgraph=depsgraph)
        ms = round((time.perf_counter() - t0) * 1000.0, 4)
        perf_flags.record_trace("mars_rt_oracle", ms, tool="ground_object", extra={"grounded": grounded, "dz": round(dz, 6)}, environ=environ)
        return {"dz": round(dz, 7), "grounded": grounded, "support": sup_name, "support_normal": [round(float(v), 6) for v in sup_n], "contact_points": max(1, c_pts) if grounded else 0, "elapsed_ms": ms, "backend": backend}

def _sample_overlap_points(bvh, ov_min, ov_max, max_samples):
    import numpy as np
    lo, hi, pts = ov_min - 1e-4, ov_max + 1e-4, []
    if len(bvh.verts) and np.any(m := np.all((bvh.verts >= lo) & (bvh.verts <= hi), axis=1)): pts.append(bvh.verts[m])
    if len(bvh.tris) and len(ti := np.flatnonzero(np.all((np.maximum(np.maximum(bvh.v0, bvh.v1), bvh.v2) >= lo) & (np.minimum(np.minimum(bvh.v0, bvh.v1), bvh.v2) <= hi), axis=1))):
        v0, v1, v2 = bvh.v0[ti], bvh.v1[ti], bvh.v2[ti]
        pts.extend(((v0 + v1 + v2) / 3.0, 0.5 * (v0 + v1), 0.5 * (v1 + v2), 0.5 * (v2 + v0)))
    if not pts: return np.zeros((0, 3))
    all_p = np.vstack(pts)
    if np.any(in_ov := np.all((all_p >= lo) & (all_p <= hi), axis=1)): all_p = all_p[in_ov]
    return all_p[np.linspace(0, len(all_p) - 1, max_samples, dtype=np.int32)] if len(all_p) > max_samples else all_p

def _resolve_pair_overlap(ba, bb, max_samples, tol):
    import numpy as np
    ov_min, ov_max = np.maximum(ba.aabb_min, bb.aabb_min), np.minimum(ba.aabb_max, bb.aabb_max)
    if np.any((ov_max - ov_min) <= tol): return None
    pts_a, pts_b = _sample_overlap_points(ba, ov_min, ov_max, max_samples), _sample_overlap_points(bb, ov_min, ov_max, max_samples)
    _, n_ab, sd_ab = bb.query_signed(pts_a); _, n_ba, sd_ba = ba.query_signed(pts_b)
    pen_a, pen_b = (float(-np.min(sd_ab)) if len(sd_ab) else 0.0), (float(-np.min(sd_ba)) if len(sd_ba) else 0.0)
    if max(pen_a, pen_b) <= tol: return None
    ca, cb = 0.5 * (ba.aabb_min + ba.aabb_max), 0.5 * (bb.aabb_min + bb.aabb_max)
    c_dir = ca - cb; c_unit = c_dir / float(np.linalg.norm(c_dir)) if float(np.linalg.norm(c_dir)) > 1e-9 else np.array([0.0, 0.0, 1.0])
    p_depth, p_dir = (pen_a, n_ab[int(np.argmin(sd_ab))].copy()) if (pen_a >= pen_b and len(sd_ab)) else (pen_b, -n_ba[int(np.argmin(sd_ba))].copy())
    p_dir = p_dir / float(np.linalg.norm(p_dir)) if float(np.linalg.norm(p_dir)) > 1e-9 else c_unit
    push = p_dir * p_depth
    # Verify separation (include solid centroid ca only when ca itself is inside ba, avoiding hollow-arch false trigger).
    chk_a = np.vstack((pts_a, ca[None, :])) if (len(pts_a) and float(ba.query_signed(ca[None, :])[2][0]) < -tol) else pts_a
    chk_b = np.vstack((pts_b, cb[None, :])) if (len(pts_b) and float(bb.query_signed(cb[None, :])[2][0]) < -tol) else pts_b
    still_pen = (len(chk_a) and float(-np.min(bb.query_signed(chk_a + push[None, :])[2])) > tol * 2.0) or (len(chk_b) and float(-np.min(ba.query_signed(chk_b - push[None, :])[2])) > tol * 2.0)
    if still_pen:
        best_t, best_v = np.inf, push
        for d in [p_dir, -p_dir, c_unit] + [np.eye(3)[ax] * (1.0 if c_dir[ax] >= 0.0 else -1.0) for ax in range(3)]:
            du = d / max(float(np.linalg.norm(d)), 1e-12)
            if 0.0 < (t := float(np.max(bb.verts @ du) - np.min(ba.verts @ du))) < best_t: best_t, best_v = t, du * t
        if np.isfinite(best_t): p_depth, push = best_t, best_v
    return {"a": ba.name, "b": bb.name, "depth_m": round(float(p_depth), 6), "push_vec": [round(float(v), 6) for v in push]}

def check_clearances(objects, *, pairs=None, max_samples=128, clearance_tol=1e-5, depsgraph=None, environ=None):
    """Detect interpenetration between object pairs via AABB broadphase + bidirectional BVH probes."""
    t0 = time.perf_counter()
    if not perf_flags.mars_rt_oracle(environ=environ):
        return {"disabled": True, "overlaps": [], "clear": True, "pairs_checked": 0, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4), "backend": "DISABLED"}
    with _open_bvhs(objects, depsgraph=depsgraph, prefix="Obj") as bvhs:
        nmap = {b.name: i for i, b in enumerate(bvhs)}
        p_idx = ([(i, j) for i in range(len(bvhs)) for j in range(i + 1, len(bvhs))] if pairs is None
                 else [(ia, ib) for a, b in pairs for ia in [a if isinstance(a, int) else nmap.get(str(a))] for ib in [b if isinstance(b, int) else nmap.get(str(b))] if ia is not None and ib is not None and ia != ib])
        overlaps = [ov for ia, ib in p_idx if (ov := _resolve_pair_overlap(bvhs[ia], bvhs[ib], int(max_samples), float(clearance_tol))) is not None]
        ms = round((time.perf_counter() - t0) * 1000.0, 4)
        perf_flags.record_trace("mars_rt_oracle", ms, tool="check_clearances", extra={"overlaps": len(overlaps), "pairs": len(p_idx)}, environ=environ)
        return {"overlaps": overlaps, "clear": len(overlaps) == 0, "pairs_checked": len(p_idx), "elapsed_ms": ms, "backend": next((b.backend for b in bvhs if b.backend != "NUMPY_BVH"), "NUMPY_BVH")}

def _extract_camera(camera, *, depsgraph=None):
    import numpy as np
    if _is_bpy_obj(camera) and getattr(camera, "type", "") == "CAMERA":
        _flush_bpy_state(depsgraph)
        mat, cd, scn = np.asarray(camera.matrix_world, dtype=np.float64), camera.data, _try_bpy().context.scene
        lens, aspect = float(cd.lens), (float(scn.render.resolution_x) / max(float(scn.render.resolution_y), 1.0) if scn else 16.0 / 9.0)
        tan_hy = ((float(cd.sensor_height) * 0.5) / max(lens, 1e-3)) if (cd.sensor_fit == "VERTICAL" or (cd.sensor_fit == "AUTO" and aspect < 1.0)) else (((float(cd.sensor_width) * 0.5) / max(lens, 1e-3)) / aspect)
        return mat[:3, 3].copy(), mat[:3, 0].copy(), mat[:3, 1].copy(), -mat[:3, 2].copy(), tan_hy * aspect, tan_hy, lens, aspect, float(cd.clip_start), float(cd.clip_end)
    get = camera.get if isinstance(camera, dict) else (lambda k, d=None: getattr(camera, k, d))
    pos, lens, sw, res = np.asarray(get("location", (0.0, -5.0, 1.5)), dtype=np.float64).reshape(3), float(get("lens", get("focal_mm", 50.0))), float(get("sensor_width", 36.0)), get("resolution", None)
    aspect = float(res[0]) / max(float(res[1]), 1.0) if (res and len(res) == 2) else float(get("aspect", 16.0 / 9.0))
    tan_hy = math.tan(math.radians(float(get("fov_y_deg")) * 0.5)) if get("fov_y_deg") is not None else ((math.tan(math.radians(float(get("fov_x_deg")) * 0.5)) / aspect) if get("fov_x_deg") is not None else ((sw * 0.5) / max(lens, 1e-3)) / max(aspect, 1e-3))
    target = get("target", get("look_at", None))
    fwd = (np.asarray(target, dtype=np.float64).reshape(3) - pos) if target is not None else np.asarray(get("forward", (0.0, 1.0, 0.0)), dtype=np.float64).reshape(3)
    fwd = fwd / float(np.linalg.norm(fwd)) if float(np.linalg.norm(fwd)) > 1e-9 else np.array([0.0, 1.0, 0.0])
    right = np.cross(fwd, np.asarray(get("up", (0.0, 0.0, 1.0)), dtype=np.float64).reshape(3))
    right = right / float(np.linalg.norm(right)) if float(np.linalg.norm(right)) > 1e-6 else np.array([1.0, 0.0, 0.0])
    up = np.cross(right, fwd); up /= max(float(np.linalg.norm(up)), 1e-12)
    return pos, right, up, fwd, tan_hy * aspect, tan_hy, lens, aspect, float(get("clip_start", 0.05)), float(get("clip_end", 1000.0))

def _basis_to_euler_xyz(right, up, fwd):
    ry = math.asin(max(-1.0, min(1.0, -float(right[2]))))
    return [math.atan2(float(up[2]), float(-fwd[2])), ry, math.atan2(float(right[1]), float(right[0]))] if abs(math.cos(ry)) > 1e-6 else [math.atan2(float(fwd[1]), float(up[1])), ry, 0.0]

def _apply_camera_pose(camera, pos, target, euler, lens, *, depsgraph=None):
    if _is_bpy_obj(camera) and getattr(camera, "type", "") == "CAMERA":
        camera.location, camera.rotation_mode, camera.rotation_euler = tuple(float(v) for v in pos), "XYZ", tuple(float(v) for v in euler)
        if lens is not None: camera.data.lens = float(lens)
        _flush_bpy_state(depsgraph)
    elif isinstance(camera, dict): camera.update({"location": [float(v) for v in pos], "target": [float(v) for v in target], "rotation_euler": [float(v) for v in euler], **({"lens": float(lens)} if lens is not None else {})})
    else:
        for k, v in (("location", list(pos)), ("target", list(target)), ("rotation_euler", list(euler))):
            if hasattr(camera, k): setattr(camera, k, v)

def audit_camera_visibility(camera, subject_objects, scene_objects, *, grid=24, depsgraph=None, environ=None, _nbvh=None):
    """Project a ``grid x grid`` frustum ray fan against scene BVHs to audit occlusion & framing."""
    t0 = time.perf_counter()
    if not perf_flags.mars_rt_oracle(environ=environ): return {"disabled": True, "subject_coverage_pct": 0.0, "subject_visible_pct": 0.0, "subject_height_pct": 0.0, "occluders": [], "clipped_edges": [], "headroom_pct": 0.0, "ok": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4), "backend": "DISABLED"}
    import numpy as np
    from . import mars_silicon_bridge as _msb
    pos, right, up, fwd, tan_hx, tan_hy, _, _, clip_s, clip_e = _extract_camera(camera, depsgraph=depsgraph)
    g = max(4, int(grid))
    with _open_subject_and_scene(subject_objects, scene_objects, depsgraph) as (subj_bvhs, occ_bvhs):
        all_v = np.vstack([b.verts for b in subj_bvhs if len(b.verts)]) if subj_bvhs else np.zeros((0, 3))
        own_nb = _msb.native_bvh_from_meshes(subj_bvhs, occ_bvhs) if _nbvh is None else None
        if (nb := (_nbvh if _nbvh is not None else own_nb)) is not None:
            try: cov_pct, vis_pct, height_pct, occluders, clipped, headroom_pct, ok = _msb.native_bvh_audit_camera(nb, occ_bvhs, all_v, pos, right, up, fwd, tan_hx, tan_hy, clip_s, g)
            finally:
                if own_nb is not None: own_nb.close()
            ms = round((time.perf_counter() - t0) * 1000.0, 4); perf_flags.record_trace("mars_rt_oracle", ms, tool="audit_camera_visibility", extra={"ok": ok, "vis_pct": vis_pct, "backend": "NATIVE_MARS_BVH"}, environ=environ)
            return {"subject_coverage_pct": cov_pct, "subject_visible_pct": vis_pct, "subject_height_pct": height_pct, "occluders": occluders, "clipped_edges": clipped, "headroom_pct": headroom_pct, "ok": ok, "elapsed_ms": ms, "backend": "NATIVE_MARS_BVH"}
        lin = np.linspace(-1.0 + 1.0 / g, 1.0 - 1.0 / g, g); uu, vv = np.meshgrid(lin, lin)
        dirs = fwd[None, :] + (uu.ravel() * tan_hx)[:, None] * right[None, :] + (vv.ravel() * tan_hy)[:, None] * up[None, :]
        dirs /= np.maximum(np.linalg.norm(dirs, axis=1, keepdims=True), 1e-12); origs, nr = np.broadcast_to(pos[None, :], dirs.shape).copy(), g * g
        subj_dist, occ_dist, occ_idx = np.full(nr, np.inf), np.full(nr, np.inf), np.full(nr, -1, dtype=np.int32)
        for sb in subj_bvhs: hm, hd, _, _ = sb.raycast_batch(origs, dirs, max_dist=clip_e); subj_dist = np.where(hm & (hd >= clip_s) & (hd < subj_dist), hd, subj_dist)
        subj_hit = np.isfinite(subj_dist)
        for oi, ob in enumerate(occ_bvhs):
            hm, hd, _, _ = ob.raycast_batch(origs, dirs, max_dist=clip_e); closer = hm & (hd >= clip_s) & (hd < occ_dist)
            occ_dist, occ_idx = np.where(closer, hd, occ_dist), np.where(closer, oi, occ_idx)
        blocked = subj_hit & (occ_dist < subj_dist - 1e-4)
        vis_rays, subj_rays, occ_counts = int(np.count_nonzero(subj_hit & (~blocked))), int(np.count_nonzero(subj_hit)), {}
        for oi in occ_idx[blocked]:
            if oi >= 0: occ_counts[occ_bvhs[int(oi)].name] = occ_counts.get(occ_bvhs[int(oi)].name, 0) + 1
        occluders = sorted(({"name": k, "blocked_rays": c, "blocked_pct": round(100.0 * c / max(subj_rays, 1), 2)} for k, c in occ_counts.items()), key=lambda x: (-x["blocked_rays"], x["name"]))
        clipped, headroom_pct, height_pct = [], 0.0, 0.0
        if len(all_v):
            rel = all_v - pos[None, :]; zc, xc, yc = rel @ fwd, rel @ right, rel @ up
            if np.all(zc <= clip_s): clipped = ["LEFT", "RIGHT", "TOP", "BOTTOM"]
            else:
                vz = np.maximum(zc, 1e-4); nx, ny = xc / (vz * tan_hx), yc / (vz * tan_hy)
                clipped = [lbl for cond, lbl in ((float(nx.min()) < -1.0, "LEFT"), (float(nx.max()) > 1.0, "RIGHT"), (float(ny.max()) > 1.0, "TOP"), (float(ny.min()) < -1.0, "BOTTOM")) if cond]
                headroom_pct, height_pct = round(((1.0 - float(ny.max())) * 0.5) * 100.0, 2), round(((float(ny.max()) - float(ny.min())) * 0.5) * 100.0, 2)
        cov_pct, vis_pct = round(100.0 * vis_rays / nr, 2), (round(100.0 * vis_rays / subj_rays, 2) if subj_rays else 0.0)
        ok, ms = ((not clipped) and (vis_pct >= 80.0) and (vis_rays > 0) and (headroom_pct >= 0.0)), round((time.perf_counter() - t0) * 1000.0, 4)
        perf_flags.record_trace("mars_rt_oracle", ms, tool="audit_camera_visibility", extra={"ok": ok, "vis_pct": vis_pct}, environ=environ)
        return {"subject_coverage_pct": cov_pct, "subject_visible_pct": vis_pct, "subject_height_pct": height_pct, "occluders": occluders, "clipped_edges": clipped, "headroom_pct": headroom_pct, "ok": ok, "elapsed_ms": ms, "backend": next((b.backend for b in (subj_bvhs + occ_bvhs) if b.backend != "NUMPY_BVH"), "NUMPY_BVH")}

def auto_frame_camera(camera, subject_objects, scene_objects, *, rule="THIRDS", headroom=0.12, fill=0.62, azimuth_deg=None, elevation_deg=12.0, grid=24, apply=True, depsgraph=None, environ=None):
    """Solve exact camera pose for ``fill`` & ``headroom`` across 36 native / 8 fallback azimuths avoiding occluders."""
    t0 = time.perf_counter()
    if not perf_flags.mars_rt_oracle(environ=environ): return {"disabled": True, "ok": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4), "backend": "DISABLED"}
    import numpy as np
    from . import mars_silicon_bridge as _msb
    cam_pos0, _, _, _, tan_hx, tan_hy, lens, aspect, clip_s, clip_e = _extract_camera(camera, depsgraph=depsgraph)
    with _open_subject_and_scene(subject_objects, scene_objects, depsgraph) as (subj_bvhs, occ_bvhs):
        all_v = np.vstack([b.verts for b in subj_bvhs if len(b.verts)]) if subj_bvhs else np.zeros((0, 3))
        if not len(all_v): return {"ok": False, "error": "empty_subject", "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4), "backend": "NUMPY_BVH"}
        if len(all_v) > 512: all_v = all_v[np.linspace(0, len(all_v) - 1, 512, dtype=np.int32)]
        c = 0.5 * (all_v.min(axis=0) + all_v.max(axis=0)); dxy = cam_pos0[:2] - c[:2]
        az0 = float(azimuth_deg) if azimuth_deg is not None else (math.degrees(math.atan2(float(dxy[1]), float(dxy[0]))) if float(np.linalg.norm(dxy)) > 1e-5 else -90.0)
        el, y_top_tgt, target_span, rule_u = max(-85.0, min(85.0, float(elevation_deg))), 1.0 - 2.0 * float(headroom), max(0.05, min(0.95, float(fill))) * 2.0, str(rule or "THIRDS").upper()
        nbvh = _msb.native_bvh_from_meshes(subj_bvhs, occ_bvhs)
        try:
            offsets = _AZIMUTH_OFFSETS
            if nbvh is not None:
                est_r = max(float(np.ptp(all_v[:, 2])) / max(target_span * tan_hy, 1e-6), 0.25) + 0.5 * float(np.linalg.norm(all_v.max(axis=0) - all_v.min(axis=0)))
                sw = nbvh.auto_frame_sweep(all_v.min(axis=0), all_v.max(axis=0), est_r, lens, 36.0, 0, 36, az0, el)
                offsets = tuple(dict.fromkeys((round(sw["offset_deg"], 3), *_AZIMUTH_OFFSETS)))
            best, checked = None, 0
            for off in offsets:
                checked += 1; az, ar, er = az0 + off, math.radians(az0 + off), math.radians(el)
                u_dir = np.array([math.cos(er) * math.cos(ar), math.cos(er) * math.sin(ar), math.sin(er)]); fwd = -u_dir
                right = np.cross(fwd, np.array([0.0, 0.0, 1.0])); right /= max(float(np.linalg.norm(right)), 1e-12); up = np.cross(right, fwd); up /= max(float(np.linalg.norm(up)), 1e-12)
                rel = all_v - c[None, :]; vx, vy, vz = rel @ right, rel @ up, rel @ fwd
                dist, dx_aim, dy_aim = max(float(np.ptp(vy)) / max(target_span * tan_hy, 1e-6), 0.25) + float(np.max(np.abs(vz))), 0.0, 0.0
                for _ in range(8):
                    z_i = np.maximum(dist + vz, 1e-3); dist = max(dist * (max(float(np.ptp((vy - dy_aim) / (z_i * tan_hy))), 1e-5) / target_span), float(-vz.min()) + clip_s + 0.15)
                    z_i = np.maximum(dist + vz, 1e-3); x_span = float(np.ptp((vx - dx_aim) / (z_i * tan_hx)))
                    if x_span > 1.84: dist *= x_span / 1.84; z_i = np.maximum(dist + vz, 1e-3)
                    ny = (vy - dy_aim) / (z_i * tan_hy); it = int(np.argmax(ny)); dy_aim += (float(ny[it]) - y_top_tgt) * float(z_i[it]) * tan_hy
                    nx = (vx - dx_aim) / (z_i * tan_hx); x_ptp = float(np.ptp(nx))
                    x_tgt = min(0.18, max(0.0, 0.85 - 0.5 * x_ptp)) if (rule_u == "THIRDS" and x_ptp < 1.2) else 0.0
                    dx_aim += (0.5 * (float(nx.max()) + float(nx.min())) - x_tgt) * float(np.median(z_i)) * tan_hx
                aim = c + dx_aim * right + dy_aim * up; cam_pos, euler = aim + dist * u_dir, _basis_to_euler_xyz(right, up, fwd)
                vis = audit_camera_visibility({"location": cam_pos.tolist(), "target": aim.tolist(), "lens": lens, "aspect": aspect, "clip_start": clip_s, "clip_end": clip_e}, subj_bvhs, occ_bvhs, grid=grid, environ=environ, _nbvh=nbvh)
                score = (1 if vis["ok"] else 0, vis["subject_visible_pct"], -len(vis["clipped_edges"]), -abs(off))
                if best is None or score > best[0]: best = (score, cam_pos, aim, euler, dist, az, off, vis)
                if vis["ok"] and vis["subject_visible_pct"] >= 99.0 and (nbvh is not None or abs(off) == 0.0): break
        finally:
            if nbvh is not None: nbvh.close()
        _, cam_pos, aim, euler, dist, az, off, vis = best
        if apply: _apply_camera_pose(camera, cam_pos, aim, euler, lens, depsgraph=depsgraph)
        ms = round((time.perf_counter() - t0) * 1000.0, 4)
        perf_flags.record_trace("mars_rt_oracle", ms, tool="auto_frame_camera", extra={"ok": vis["ok"], "offset_deg": off}, environ=environ)
        return {"ok": vis["ok"], "location": [round(float(v), 6) for v in cam_pos], "target": [round(float(v), 6) for v in aim], "rotation_euler": [round(float(v), 6) for v in euler], "lens": round(float(lens), 3), "distance": round(float(dist), 6), "azimuth_deg": round(float(az), 3), "elevation_deg": round(float(el), 3), "offset_deg": round(float(off), 3), "candidates_checked": checked, "visibility": vis, "elapsed_ms": ms, "backend": vis["backend"]}

def post_commit_spatial_digest(scene_or_proxy, *, environ=None):
    """Emit an ultra-compact (<= 240 B JSON) spatial health digest for scene program receipts."""
    if not perf_flags.mars_rt_oracle(environ=environ): return {"disabled": True, "floating_count": 0, "overlap_count": 0, "camera_ok": None, "hints": []}
    bpy, meshes, cam, subjects = _try_bpy(), [], None, None
    if bpy is not None and isinstance(scene_or_proxy, bpy.types.Scene):
        meshes, cam = [o for o in scene_or_proxy.objects if o.type == "MESH" and not o.hide_viewport], scene_or_proxy.camera
    elif isinstance(scene_or_proxy, dict):
        raw = scene_or_proxy.get("objects")
        meshes = [{"name": k, **v} for k, v in raw.items() if isinstance(v, dict)] if isinstance(raw, dict) else list(raw or ())
        cam, subjects = scene_or_proxy.get("camera"), scene_or_proxy.get("subjects")
    elif isinstance(scene_or_proxy, (list, tuple)): meshes = list(scene_or_proxy)
    with _open_bvhs(meshes, prefix="M") as bvhs:
        hints, floating, floor_ids = [], 0, set()
        if bvhs:
            z_lo = min(float(b.aabb_min[2]) for b in bvhs)
            floor_ids = {id(b) for b in bvhs if abs(float(b.aabb_min[2]) - z_lo) <= 0.02 and (b.aabb_max[0] - b.aabb_min[0]) * (b.aabb_max[1] - b.aabb_min[1]) >= 2.0}
            for b in bvhs:
                if id(b) not in floor_ids and (g := ground_object(b, [s for s in bvhs if id(s) != id(b)], apply=False, max_samples=24, environ=environ))["grounded"] and g["dz"] < -0.005:
                    floating += 1; hints.append(f"ground:{b.name[:16]}")
        clr = check_clearances(bvhs, max_samples=64, environ=environ)
        hints.extend(f"sep:{ov['a'][:8]}/{ov['b'][:8]}" for ov in clr["overlaps"][:3])
        cam_ok = None
        if cam is not None and bvhs:
            subj = subjects if subjects else ([b for b in bvhs if id(b) not in floor_ids] if len(bvhs) > len(floor_ids) else bvhs)
            aud = audit_camera_visibility(cam, subj, bvhs, grid=16, environ=environ); cam_ok = bool(aud["ok"])
            if not cam_ok: hints.append("reframe:occluded" if aud["occluders"] else "reframe:clipped")
        out = {"floating_count": floating, "overlap_count": len(clr["overlaps"]), "camera_ok": cam_ok, "hints": hints[:5]}
        while len(json.dumps(out, separators=(",", ":")).encode("utf-8")) > 240 and out["hints"]: out["hints"].pop()
        return out
