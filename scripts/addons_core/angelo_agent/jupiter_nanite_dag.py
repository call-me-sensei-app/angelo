# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-04 NANITE-DAG-CORE: 128-tri meshlet QEM cluster-DAG & crack-free screen-error cut (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux with zero top-level ``bpy`` imports.
Uses ``jupiter_silicon_bridge`` native C++17/Metal/CUDA kernels when present and provides
a complete adjacency-grouped, boundary-locked QEM cluster-DAG pure-Python parity fallback.
"""

import ctypes, heapq, math, time

from . import jupiter_silicon_bridge as _jb
from . import perf_flags

_EPS = 1e-12


class NaniteDagError(RuntimeError):
    """Base error for JUPITER-04 Nanite Cluster-DAG operations."""


class NaniteDagDisabledError(NaniteDagError):
    """Raised when ``ANGELO_JUPITER_NANITE_DAG`` is disabled."""


def _require_enabled(environ=None):
    if not perf_flags.jupiter_nanite_dag(environ=environ):
        raise NaniteDagDisabledError("JUPITER-04 Nanite Cluster-DAG is disabled (ANGELO_JUPITER_NANITE_DAG=0)")


def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _norm(v): return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
def _unit(v):
    n = _norm(v)
    return (v[0] / n, v[1] / n, v[2] / n) if n > _EPS else (0.0, 0.0, 1.0)


def _tri_normal_area(p0, p1, p2):
    c = _cross(_sub(p1, p0), _sub(p2, p0))
    m = _norm(c)
    return ((c[0] / m, c[1] / m, c[2] / m), 0.5 * m) if m > _EPS else ((0.0, 0.0, 0.0), 0.0)


def _camera_basis(cam_pos, cam_look_at):
    pos = (float(cam_pos[0]), float(cam_pos[1]), float(cam_pos[2]))
    look = (float(cam_look_at[0]), float(cam_look_at[1]), float(cam_look_at[2]))
    fwd = _unit(_sub(look, pos))
    up_ref = (0.0, 1.0, 0.0) if abs(fwd[2]) > 0.995 else (0.0, 0.0, 1.0)
    right = _unit(_cross(fwd, up_ref))
    return pos, fwd, right, _unit(_cross(right, fwd))


def _normalize_mesh(verts, tris):
    v_list = [[float(v[0]), float(v[1]), float(v[2])] for v in verts]
    n_v = len(v_list)
    if n_v < 3:
        raise NaniteDagError(f"Expected >= 3 vertices, got {n_v}")
    for i, v in enumerate(v_list):
        if not (math.isfinite(v[0]) and math.isfinite(v[1]) and math.isfinite(v[2])):
            raise NaniteDagError(f"Non-finite vertex at index {i}")
    t_list = [
        (int(t[0]), int(t[1]), int(t[2])) for t in tris
        if len(t) == 3 and 0 <= int(t[0]) < n_v and 0 <= int(t[1]) < n_v and 0 <= int(t[2]) < n_v
        and int(t[0]) != int(t[1]) and int(t[1]) != int(t[2]) and int(t[2]) != int(t[0])
    ]
    if not t_list:
        raise NaniteDagError("Mesh contains no valid non-degenerate triangles")
    return v_list, t_list


def _sphere_from_points(pts):
    if not pts:
        return (0.0, 0.0, 0.0), 0.0
    inv = 1.0 / len(pts)
    c = (sum(p[0] for p in pts) * inv, sum(p[1] for p in pts) * inv, sum(p[2] for p in pts) * inv)
    return c, math.sqrt(max((p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2 for p in pts))


def _merge_spheres(spheres):
    inv = 1.0 / max(len(spheres), 1)
    c = (sum(s[0][0] for s in spheres) * inv, sum(s[0][1] for s in spheres) * inv, sum(s[0][2] for s in spheres) * inv)
    return c, max((_norm(_sub(s[0], c)) + s[1] for s in spheres), default=0.0)


def _partition_tris(verts, tris, max_cluster_tris):
    if len(tris) <= max_cluster_tris:
        return [list(tris)] if tris else []
    cents = [((verts[a][0] + verts[b][0] + verts[c][0]) / 3.0, (verts[a][1] + verts[b][1] + verts[c][1]) / 3.0, (verts[a][2] + verts[b][2] + verts[c][2]) / 3.0) for a, b, c in tris]
    stack, out = [list(range(len(tris)))], []
    while stack:
        idxs = stack.pop()
        if len(idxs) <= max_cluster_tris:
            out.append([tris[i] for i in idxs])
            continue
        spans = [max(cents[i][ax] for i in idxs) - min(cents[i][ax] for i in idxs) for ax in range(3)]
        axis = 0 if spans[0] >= spans[1] and spans[0] >= spans[2] else (1 if spans[1] >= spans[2] else 2)
        idxs.sort(key=lambda i: cents[i][axis])
        mid = len(idxs) // 2
        stack.append(idxs[mid:]); stack.append(idxs[:mid])
    return out


def _qem_add_plane(q, n, p, w):
    a, b, c = n
    d = -(a * p[0] + b * p[1] + c * p[2])
    q[0] += w * a * a; q[1] += w * a * b; q[2] += w * a * c; q[3] += w * a * d
    q[4] += w * b * b; q[5] += w * b * c; q[6] += w * b * d
    q[7] += w * c * c; q[8] += w * c * d; q[9] += w * d * d; q[10] += w


def _qem_eval(q, p):
    x, y, z = p
    val = q[0]*x*x + 2*q[1]*x*y + 2*q[2]*x*z + 2*q[3]*x + q[4]*y*y + 2*q[5]*y*z + 2*q[6]*y + q[7]*z*z + 2*q[8]*z + q[9]
    return (val / max(q[10], 1e-12)) if val > 0.0 else 0.0


def _qem_best_pos(q, p0, p1):
    pm = (0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1]), 0.5 * (p0[2] + p1[2]))
    cands = [p0, p1, pm]
    a00, a01, a02, b0, a11, a12, b1, a22, b2 = q[0], q[1], q[2], -q[3], q[4], q[5], -q[6], q[7], -q[8]
    det = a00 * (a11 * a22 - a12 * a12) - a01 * (a01 * a22 - a12 * a02) + a02 * (a01 * a12 - a11 * a02)
    if abs(det) > 1e-9:
        inv = 1.0 / det
        opt = (
            inv * (b0 * (a11 * a22 - a12 * a12) - a01 * (b1 * a22 - a12 * b2) + a02 * (b1 * a12 - a11 * b2)),
            inv * (a00 * (b1 * a22 - a12 * b2) - b0 * (a01 * a22 - a12 * a02) + a02 * (a01 * b2 - b1 * a02)),
            inv * (a00 * (a11 * b2 - b1 * a12) - a01 * (a01 * b2 - b1 * a02) + b0 * (a01 * a12 - a11 * a02)),
        )
        if all(math.isfinite(c) for c in opt) and _norm(_sub(opt, pm)) <= 1.5 * max(_norm(_sub(p1, p0)), 1e-6):
            cands.append(opt)
    return min(((_qem_eval(q, c), c) for c in cands), key=lambda x: x[0])


def _edge_cost(q, u, v, verts, locked):
    if u in locked: return _qem_eval(q, verts[u]), tuple(verts[u])
    if v in locked: return _qem_eval(q, verts[v]), tuple(verts[v])
    return _qem_best_pos(q, tuple(verts[u]), tuple(verts[v]))


def _simplify_group_qem(dag_verts, group_tris, locked_verts, target_tris):
    """Boundary-locked manifold-safe QEM edge collapse allocating new interior vertices."""
    tris = list(group_tris)
    if len(tris) <= target_tris or len(tris) <= 4:
        return tris, 0.0
    v_tris, quadrics, edge_count = {}, {}, {}
    for ti, (a, b, c) in enumerate(tris):
        n, area = _tri_normal_area(dag_verts[a], dag_verts[b], dag_verts[c])
        for v in (a, b, c):
            v_tris.setdefault(v, set()).add(ti)
            quadrics.setdefault(v, [0.0] * 11)
            if area > _EPS:
                _qem_add_plane(quadrics[v], n, dag_verts[v], area)
        for u, v in ((a, b), (b, c), (c, a)):
            k = (u, v) if u < v else (v, u)
            edge_count[k] = edge_count.get(k, 0) + 1
    locked = set(locked_verts) | {w for (u, v), cnt in edge_count.items() if cnt != 2 for w in (u, v)}
    heap, seen = [], set()
    for (u, v), cnt in edge_count.items():
        if cnt == 2 and not (u in locked and v in locked):
            err, pos = _edge_cost([quadrics[u][i] + quadrics[v][i] for i in range(11)], u, v, dag_verts, locked)
            heapq.heappush(heap, (err, u, v, pos)); seen.add((u, v))
    alive, alive_cnt, max_err, attempts = [True] * len(tris), len(tris), 0.0, 0

    def _neighbors(v):
        nb = {w for ti in v_tris.get(v, ()) if alive[ti] for w in tris[ti]}
        nb.discard(v)
        return nb

    while heap and alive_cnt > target_tris and attempts < len(tris) * 5:
        attempts += 1
        err, u, v, pos = heapq.heappop(heap)
        if u in locked and v in locked: continue
        tu = [ti for ti in v_tris.get(u, ()) if alive[ti]]
        tv = [ti for ti in v_tris.get(v, ()) if alive[ti]]
        shared = set(tu) & set(tv)
        if len(shared) != 2 or len(_neighbors(u) & _neighbors(v)) != 2: continue
        keep_locked = u if u in locked else (v if v in locked else None)
        new_pos = tuple(dag_verts[keep_locked]) if keep_locked is not None else pos
        affected = (set(tu) | set(tv)) - shared
        ok, new_keys = True, set()
        for ti in affected:
            a, b, c = tris[ti]
            na, nb, nc = (new_pos if a in (u, v) else dag_verts[a]), (new_pos if b in (u, v) else dag_verts[b]), (new_pos if c in (u, v) else dag_verts[c])
            old_n, _ = _tri_normal_area(dag_verts[a], dag_verts[b], dag_verts[c])
            new_n, new_area = _tri_normal_area(na, nb, nc)
            ka, kb, kc = (-1 if a in (u, v) else a), (-1 if b in (u, v) else b), (-1 if c in (u, v) else c)
            key = tuple(sorted((ka, kb, kc)))
            if new_area <= 1e-10 or _dot(old_n, new_n) < 0.2 or ka == kb or kb == kc or kc == ka or key in new_keys:
                ok = False; break
            new_keys.add(key)
        if not ok: continue
        if keep_locked is not None: new_vid = keep_locked
        else:
            new_vid = len(dag_verts)
            dag_verts.append([float(new_pos[0]), float(new_pos[1]), float(new_pos[2])])
        quadrics[new_vid] = [quadrics[u][i] + quadrics[v][i] for i in range(11)]
        for ti in shared: alive[ti] = False; alive_cnt -= 1
        for ti in affected:
            a, b, c = tris[ti]
            tris[ti] = (new_vid if a in (u, v) else a, new_vid if b in (u, v) else b, new_vid if c in (u, v) else c)
        v_tris[u], v_tris[v], v_tris[new_vid] = set(), set(), set(affected)
        max_err = max(max_err, math.sqrt(max(err, 0.0)))
        for nb in _neighbors(new_vid):
            ek = (new_vid, nb) if new_vid < nb else (nb, new_vid)
            if not (new_vid in locked and nb in locked) and ek not in seen:
                seen.add(ek)
                e2, p2 = _edge_cost([quadrics[new_vid][i] + quadrics[nb][i] for i in range(11)], new_vid, nb, dag_verts, locked)
                heapq.heappush(heap, (e2, new_vid, nb, p2))
    return [tris[i] for i in range(len(tris)) if alive[i]], max_err


def _group_clusters_adjacent(clusters, level_ids):
    edge_owners = {}
    for cid in level_ids:
        for a, b, c in clusters[cid]["tris"]:
            for u, v in ((a, b), (b, c), (c, a)):
                edge_owners.setdefault((u, v) if u < v else (v, u), []).append(cid)
    adj = {cid: {} for cid in level_ids}
    for owners in edge_owners.values():
        if len(owners) == 2 and owners[0] != owners[1]:
            c0, c1 = owners
            adj[c0][c1] = adj[c0].get(c1, 0) + 1; adj[c1][c0] = adj[c1].get(c0, 0) + 1
    rem, groups = set(level_ids), []
    while rem:
        seed = min(rem, key=lambda c: len(adj[c]))
        rem.remove(seed); grp = [seed]
        while len(grp) < 4 and rem:
            cand = max(rem, key=lambda c: (sum(adj[c].get(m, 0) for m in grp), -_norm(_sub(clusters[c]["bound"][0], clusters[seed]["bound"][0]))))
            rem.remove(cand); grp.append(cand)
        groups.append(grp)
    if len(groups) >= 2 and len(groups[-1]) == 1:
        groups[-2].extend(groups.pop())
    return groups


def _build_dag_py(verts, tris, max_cluster_tris):
    dag_verts = [list(v) for v in verts]
    clusters, cur_ids = [], []
    for chunk in _partition_tris(dag_verts, tris, max_cluster_tris):
        sp = _sphere_from_points([dag_verts[v] for t in chunk for v in t])
        cid = len(clusters)
        clusters.append({"id": cid, "level": 0, "tris": chunk, "bound": sp, "group_bound": sp, "parent_bound": sp, "cluster_error": 0.0, "parent_error": float("inf")})
        cur_ids.append(cid)
    num_levels, num_groups, max_error = 1, 0, 0.0
    while len(cur_ids) > 1 and num_levels < 10:
        groups = _group_clusters_adjacent(clusters, cur_ids)
        edge_groups = {}
        for gi, g_cids in enumerate(groups):
            for cid in g_cids:
                for a, b, c in clusters[cid]["tris"]:
                    for u, v in ((a, b), (b, c), (c, a)):
                        edge_groups.setdefault((u, v) if u < v else (v, u), set()).add(gi)
        next_ids, any_reduced = [], False
        for gi, g_cids in enumerate(groups):
            g_tris = [t for cid in g_cids for t in clusters[cid]["tris"]]
            locked = {w for a, b, c in g_tris for u, v in ((a, b), (b, c), (c, a)) if len(edge_groups.get((u, v) if u < v else (v, u), ())) > 1 for w in (u, v)}
            simp_tris, q_err = _simplify_group_qem(dag_verts, g_tris, locked, max(4, len(g_tris) // 2))
            if len(simp_tris) < len(g_tris):
                any_reduced = True
            g_sphere = _merge_spheres([clusters[cid]["bound"] for cid in g_cids])
            child_max = max(clusters[cid]["cluster_error"] for cid in g_cids)
            g_err = max(child_max * 1.35 + max(g_sphere[1] * 0.008, 1e-4), child_max + q_err)
            max_error = max(max_error, g_err); num_groups += 1
            for cid in g_cids:
                clusters[cid]["parent_error"] = g_err; clusters[cid]["parent_bound"] = g_sphere
            for chunk in _partition_tris(dag_verts, simp_tris, max_cluster_tris):
                sp = _sphere_from_points([dag_verts[v] for t in chunk for v in t])
                pid = len(clusters)
                clusters.append({"id": pid, "level": num_levels, "tris": chunk, "bound": sp, "group_bound": g_sphere, "parent_bound": g_sphere, "cluster_error": g_err, "parent_error": float("inf")})
                next_ids.append(pid)
        if not any_reduced and len(next_ids) >= len(cur_ids):
            for cid in cur_ids:
                clusters[cid]["parent_error"] = float("inf")
            del clusters[len(clusters) - len(next_ids):]
            break
        cur_ids = next_ids; num_levels += 1
    stats = {
        "num_levels": num_levels, "num_clusters": len(clusters), "num_groups": num_groups,
        "total_leaf_tris": len(tris), "total_dag_tris": sum(len(c["tris"]) for c in clusters),
        "max_error": float(max_error), "backend": "PYTHON",
    }
    return {"verts": dag_verts, "clusters": clusters, "stats": stats}


def _proj_pixel_error(sphere, err, cam_pos, proj_scale):
    if not math.isfinite(err): return float("inf")
    return 0.0 if err <= 0.0 else (err / max(_norm(_sub(sphere[0], cam_pos)) - sphere[1], 1e-4)) * proj_scale


class NaniteClusterDAG:
    """Context-managed JUPITER-04 Nanite Cluster-DAG handle (native C++/GPU or Python fallback)."""

    def __init__(self, *, handle=0, py_dag=None, stats=None, orig_verts_count=0, lib=None, src_mesh=None, max_cluster_tris=128):
        import threading
        self._handle, self._py_dag, self._lib, self._src_mesh, self._mct = int(handle), py_dag, lib, src_mesh, int(max_cluster_tris)
        self._stats, self._orig_verts_count, self._closed, self._lock = dict(stats or {}), int(orig_verts_count), False, threading.RLock()

    @property
    def stats(self): return dict(self._stats)
    @property
    def closed(self): return self._closed
    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb): self.close(); return False

    def close(self):
        with self._lock:
            if self._closed: return
            self._closed = True
            if self._handle > 0:
                try:
                    lib = self._lib or _jb.get_lib()
                    if lib is not None and hasattr(lib, "angelo_jupiter_nanite_destroy"):
                        lib.angelo_jupiter_nanite_destroy(self._handle)
                except Exception: pass
                self._handle = 0
                self._lib = None
            self._py_dag = None
            self._src_mesh = None

    def __del__(self):
        try: self.close()
        except Exception: pass

    def select_view_cut(self, cam_pos, cam_look_at, *, fov_deg=50.0, viewport_height=1080, pixel_error_threshold=1.0, aspect=16.0 / 9.0, backend="AUTO", environ=None):
        _require_enabled(environ=environ)
        if self._closed:
            raise NaniteDagError("Cannot select cut on a closed NaniteClusterDAG")
        t0 = time.perf_counter()
        pos, fwd, right, up = _camera_basis(cam_pos, cam_look_at)
        tan_y = math.tan(math.radians(max(1.0, min(175.0, float(fov_deg)))) * 0.5)
        tan_x, vh, thresh = tan_y * max(0.1, float(aspect)), max(16, int(viewport_height)), max(1e-4, float(pixel_error_threshold))
        leaf_t = max(1, int(self._stats.get("total_leaf_tris", 1)))
        want_py = str(backend or "AUTO").upper() in ("PYTHON", "FALLBACK")

        with self._lock:
            if self._closed:
                raise NaniteDagError("Cannot select cut on a closed NaniteClusterDAG")
            if self._handle > 0 and not want_py:
                lib = self._lib or _jb.get_lib()
                if lib is not None and hasattr(lib, "angelo_jupiter_nanite_select_cut"):
                    max_v = max(self._orig_verts_count * 2, self._stats.get("total_dag_tris", 256) * 3, 1024)
                    max_t = max(self._stats.get("total_dag_tris", 256) * 2, 1024)
                    nv, nt, ac = ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0)
                    np = _jb._msb._try_numpy()
                    if np is not None:
                        ov, ot = np.empty((max_v, 3), dtype=np.float32), np.empty((max_t, 3), dtype=np.int32)
                        rc = lib.angelo_jupiter_nanite_select_cut(self._handle, _jb._vec3(pos), _jb._vec3(fwd), _jb._vec3(right), _jb._vec3(up), float(tan_x), float(tan_y), vh, thresh, max_v, max_t, ov.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), ot.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), _jb._bcode(backend))
                        if rc >= 0:
                            verts, tris = ov[:nv.value].astype(np.float64).tolist(), ot[:nt.value].tolist()
                    else:
                        out_v, out_t = (ctypes.c_float * (max_v * 3))(), (ctypes.c_int32 * (max_t * 3))()
                        rc = lib.angelo_jupiter_nanite_select_cut(self._handle, _jb._vec3(pos), _jb._vec3(fwd), _jb._vec3(right), _jb._vec3(up), float(tan_x), float(tan_y), vh, thresh, max_v, max_t, out_v, out_t, ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), _jb._bcode(backend))
                        if rc >= 0:
                            verts = [[float(out_v[i * 3]), float(out_v[i * 3 + 1]), float(out_v[i * 3 + 2])] for i in range(nv.value)]
                            tris = [[int(out_t[i * 3]), int(out_t[i * 3 + 1]), int(out_t[i * 3 + 2])] for i in range(nt.value)]
                    if rc >= 0:
                        ms, bname = (time.perf_counter() - t0) * 1000.0, _jb.BACKEND_NAMES.get(rc, "CPU")
                        perf_flags.record_trace("jupiter_nanite_cut", ms, extra={"tris": len(tris), "clusters": ac.value, "backend": bname}, environ=environ)
                        return {"verts": verts, "tris": tris, "num_verts": len(verts), "num_tris": len(tris), "active_clusters": int(ac.value), "reduction_ratio": len(tris) / float(leaf_t), "backend": bname, "elapsed_ms": ms}
            if self._py_dag is None and self._src_mesh is not None:
                self._py_dag = _build_dag_py(self._src_mesh[0], self._src_mesh[1], self._mct)
            if self._py_dag is None:
                raise NaniteDagError("NaniteClusterDAG has no active backend data")
        proj_scale = float(vh) / (2.0 * max(tan_y, 1e-6))
        dag_verts = self._py_dag["verts"]
        selected = [c for c in self._py_dag["clusters"] if _proj_pixel_error(c["group_bound"], c["cluster_error"], pos, proj_scale) <= thresh < _proj_pixel_error(c["parent_bound"], c["parent_error"], pos, proj_scale)]
        if not selected:
            top = max(c["level"] for c in self._py_dag["clusters"])
            selected = [c for c in self._py_dag["clusters"] if c["level"] == top]
        v_map, out_verts, out_tris = {}, [], []
        for c in selected:
            for tri in c["tris"]:
                remapped = []
                for vid in tri:
                    loc = v_map.get(vid)
                    if loc is None:
                        loc = len(out_verts); v_map[vid] = loc; out_verts.append(list(dag_verts[vid]))
                    remapped.append(loc)
                out_tris.append(remapped)
        ms = (time.perf_counter() - t0) * 1000.0
        perf_flags.record_trace("jupiter_nanite_cut", ms, extra={"tris": len(out_tris), "clusters": len(selected), "backend": "PYTHON"}, environ=environ)
        return {"verts": out_verts, "tris": out_tris, "num_verts": len(out_verts), "num_tris": len(out_tris), "active_clusters": len(selected), "reduction_ratio": len(out_tris) / float(leaf_t), "backend": "PYTHON", "elapsed_ms": ms}


def build_nanite_dag(verts, tris, *, max_cluster_tris=128, backend="AUTO", environ=None):
    """Build a JUPITER-04 hierarchical Nanite Cluster-DAG from a triangle mesh."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    v_list, t_list = _normalize_mesh(verts, tris)
    mct = max(8, min(512, int(max_cluster_tris)))
    if str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK"):
        lib = _jb.get_lib()
        if lib is not None and all(hasattr(lib, s) for s in ("angelo_jupiter_nanite_build_dag", "angelo_jupiter_nanite_select_cut", "angelo_jupiter_nanite_destroy")):
            st, np = _jb.NaniteStatsC(), _jb._msb._try_numpy()
            if np is not None:
                vf_a, ti_a = np.ascontiguousarray(v_list, dtype=np.float32), np.ascontiguousarray(t_list, dtype=np.int32)
                handle = int(lib.angelo_jupiter_nanite_build_dag(vf_a.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(v_list), ti_a.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), len(t_list), mct, ctypes.byref(st)))
            else:
                vf = (ctypes.c_float * (len(v_list) * 3))(*[x for v in v_list for x in v])
                ti = (ctypes.c_int32 * (len(t_list) * 3))(*[idx for t in t_list for idx in t])
                handle = int(lib.angelo_jupiter_nanite_build_dag(vf, len(v_list), ti, len(t_list), mct, ctypes.byref(st)))
            if handle > 0:
                bname = _jb.jupiter_capabilities().get("backend_name", "CPU")
                stats = {"num_levels": int(st.num_levels), "num_clusters": int(st.num_clusters), "num_groups": int(st.num_groups), "total_leaf_tris": int(st.total_leaf_tris), "total_dag_tris": int(st.total_dag_tris), "max_error": float(st.max_error), "backend": bname}
                perf_flags.record_trace("jupiter_nanite_build", (time.perf_counter() - t0) * 1000.0, extra={"levels": stats["num_levels"], "clusters": stats["num_clusters"], "backend": bname}, environ=environ)
                return NaniteClusterDAG(handle=handle, stats=stats, orig_verts_count=len(v_list), lib=lib, src_mesh=(v_list, t_list), max_cluster_tris=mct)
    py_dag = _build_dag_py(v_list, t_list, mct)
    perf_flags.record_trace("jupiter_nanite_build", (time.perf_counter() - t0) * 1000.0, extra={"levels": py_dag["stats"]["num_levels"], "clusters": py_dag["stats"]["num_clusters"], "backend": "PYTHON"}, environ=environ)
    return NaniteClusterDAG(handle=0, py_dag=py_dag, stats=py_dag["stats"], orig_verts_count=len(v_list))


def select_view_cut(dag, cam_pos, cam_look_at, *, fov_deg=50.0, viewport_height=1080, pixel_error_threshold=1.0, aspect=16.0 / 9.0, backend="AUTO", environ=None):
    """Select a crack-free LOD cut from ``dag`` for the requested camera and pixel-error threshold."""
    return dag.select_view_cut(cam_pos, cam_look_at, fov_deg=fov_deg, viewport_height=viewport_height, pixel_error_threshold=pixel_error_threshold, aspect=aspect, backend=backend, environ=environ)


def verify_crack_free_cut(verts, tris):
    """Topological audit checking valid indices, non-degenerate tris, manifoldness, and crack-free boundaries."""
    n_v, n_t, invalid_idx, degen_tris, issues, edge_counts = len(verts), len(tris), 0, 0, [], {}
    for i, v in enumerate(verts):
        if len(v) < 3 or not (math.isfinite(v[0]) and math.isfinite(v[1]) and math.isfinite(v[2])):
            invalid_idx += 1
            if len(issues) < 8: issues.append(f"non-finite vertex {i}")
    for ti, t in enumerate(tris):
        if len(t) != 3: invalid_idx += 1; continue
        a, b, c = int(t[0]), int(t[1]), int(t[2])
        if not (0 <= a < n_v and 0 <= b < n_v and 0 <= c < n_v) or a == b or b == c or c == a:
            invalid_idx += 1
            if len(issues) < 8: issues.append(f"invalid tri {ti}: {(a, b, c)}")
            continue
        if _tri_normal_area(verts[a], verts[b], verts[c])[1] <= 1e-12:
            degen_tris += 1
            if len(issues) < 8: issues.append(f"degenerate tri {ti}")
        for u, v in ((a, b), (b, c), (c, a)):
            k = (u, v) if u < v else (v, u); edge_counts[k] = edge_counts.get(k, 0) + 1
    non_manifold = sum(1 for c in edge_counts.values() if c > 2)
    bdy_edges = [e for e, c in edge_counts.items() if c == 1]
    bdy_verts, t_junc = {v for e in bdy_edges for v in e}, 0
    for u, v in bdy_edges:
        pu, ev = verts[u], _sub(verts[v], verts[u]); elen2 = _dot(ev, ev)
        if elen2 <= _EPS: continue
        for w in bdy_verts:
            if w != u and w != v:
                pw = _sub(verts[w], pu); tp = _dot(pw, ev) / elen2
                if 1e-3 < tp < 1.0 - 1e-3 and (_dot(pw, pw) - tp * tp * elen2) < 1e-8 * elen2:
                    t_junc += 1
                    if len(issues) < 8: issues.append(f"T-junction vert {w} on edge {(u, v)}")
                    break
    ok = (invalid_idx == 0 and degen_tris == 0 and non_manifold == 0 and t_junc == 0 and n_t > 0)
    return {"ok": ok, "valid": ok, "num_verts": n_v, "num_tris": n_t, "invalid_index_count": invalid_idx,
            "degenerate_tri_count": degen_tris, "non_manifold_edge_count": non_manifold,
            "boundary_edge_count": len(bdy_edges), "t_junction_count": t_junc, "issues": issues}
