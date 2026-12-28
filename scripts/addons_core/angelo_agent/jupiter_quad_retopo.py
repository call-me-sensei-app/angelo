# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-06 NEURAL-QUAD-RETOPO: 4-RoSy field-aligned all-quad retopology + ABF++ UV unwrap (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux with zero top-level ``bpy`` imports.
Bridges ``angelo_jupiter_retopo_field_quad`` and ``angelo_jupiter_uv_abfpp`` via
``jupiter_silicon_bridge`` with a 100% pure-Python 4-RoSy + Catmull-Clark quad extraction
and ABF++ angle-space conformal UV flattening fallback.
"""

import ctypes, math, time

from . import jupiter_silicon_bridge as _jb
from . import perf_flags

_EPS = 1e-12


class QuadRetopoError(RuntimeError):
    """Base error for JUPITER-06 Quad Retopology and ABF++ UV operations."""


class QuadRetopoDisabledError(QuadRetopoError):
    """Raised when ``ANGELO_JUPITER_QUAD_RETOPO`` is disabled."""


def _require_enabled(environ=None):
    if not perf_flags.jupiter_quad_retopo(environ=environ):
        raise QuadRetopoDisabledError("JUPITER-06 Quad Retopo & ABF++ UV is disabled (ANGELO_JUPITER_QUAD_RETOPO=0)")


def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def _scale(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _norm(v): return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
def _unit(v):
    n = _norm(v)
    return (v[0] / n, v[1] / n, v[2] / n) if n > _EPS else (0.0, 0.0, 1.0)


def _tri_normal(p0, p1, p2):
    c = _cross(_sub(p1, p0), _sub(p2, p0))
    m = _norm(c)
    return ((c[0] / m, c[1] / m, c[2] / m), 0.5 * m) if m > _EPS else ((0.0, 0.0, 1.0), 0.0)


def _quad_quality(p0, p1, p2, p3):
    pts = (p0, p1, p2, p3)
    edges = [_sub(pts[(i + 1) & 3], pts[i]) for i in range(4)]
    lens = [_norm(e) for e in edges]
    max_l = max(lens)
    if max_l <= _EPS or min(lens) <= _EPS:
        return 0.0
    n0 = _cross(edges[0], edges[1])
    if _norm(n0) <= _EPS:
        return 0.0
    n_ref, sin_sum = _unit(n0), 0.0
    for i in range(4):
        cr = _cross(edges[i], _scale(edges[(i - 1) & 3], -1.0))
        cm = _norm(cr)
        if _dot(cr, n_ref) < -1e-6 * cm:
            return 0.0
        sin_sum += min(1.0, cm / max(lens[(i - 1) & 3] * lens[i], _EPS))
    return max(0.0, min(1.0, 0.75 * (0.25 * sin_sum) + 0.25 * (min(lens) / max_l)))


def _validate_quads(verts, quads):
    n_v = len(verts)
    if not quads or n_v < 4:
        return False, 0.0
    for v in verts:
        if len(v) < 3 or not (math.isfinite(v[0]) and math.isfinite(v[1]) and math.isfinite(v[2])):
            return False, 0.0
    q_sum = 0.0
    for q in quads:
        if len(q) != 4:
            return False, 0.0
        a, b, c, d = int(q[0]), int(q[1]), int(q[2]), int(q[3])
        if len({a, b, c, d}) != 4 or not (0 <= a < n_v and 0 <= b < n_v and 0 <= c < n_v and 0 <= d < n_v):
            return False, 0.0
        qual = _quad_quality(verts[a], verts[b], verts[c], verts[d])
        if qual <= 1e-6:
            return False, 0.0
        q_sum += qual
    return True, q_sum / float(len(quads))


def _smooth_4rosy_field(verts, tris, crease_cos, smooth_iters):
    n_v = len(verts)
    v_nrm, edge_tris, t_nrms = [[0.0, 0.0, 0.0] for _ in range(n_v)], {}, []
    for ti, (a, b, c) in enumerate(tris):
        n, area = _tri_normal(verts[a], verts[b], verts[c])
        t_nrms.append(n)
        for v in (a, b, c):
            v_nrm[v][0] += n[0] * area; v_nrm[v][1] += n[1] * area; v_nrm[v][2] += n[2] * area
        for u, v in ((a, b), (b, c), (c, a)):
            edge_tris.setdefault((u, v) if u < v else (v, u), []).append(ti)
    normals = [_unit(vn) for vn in v_nrm]
    crease_edges, crease_verts, adj = set(), set(), [set() for _ in range(n_v)]
    for (u, v), tlist in edge_tris.items():
        adj[u].add(v); adj[v].add(u)
        if len(tlist) != 2 or _dot(t_nrms[tlist[0]], t_nrms[tlist[1]]) < crease_cos:
            crease_edges.add((u, v)); crease_verts.add(u); crease_verts.add(v)
    rosy = []
    for i in range(n_v):
        n = normals[i]
        best_e = _unit(_cross(n, (0.0, 1.0, 0.0) if abs(n[0]) > 0.9 else (1.0, 0.0, 0.0)))
        for nb in adj[i]:
            d = _sub(verts[nb], verts[i])
            d = _sub(d, _scale(n, _dot(d, n)))
            if _norm(d) > _EPS:
                best_e = _unit(d)
                if ((i, nb) if i < nb else (nb, i)) in crease_edges:
                    break
        rosy.append(best_e)
    for _ in range(max(1, min(smooth_iters, 16))):
        nxt = list(rosy)
        for i in range(n_v):
            if i in crease_verts or not adj[i]:
                continue
            ni, acc = normals[i], rosy[i]
            for nb in adj[i]:
                pj = _sub(rosy[nb], _scale(ni, _dot(rosy[nb], ni)))
                if _norm(pj) <= _EPS:
                    continue
                pj = _unit(pj); qj = _cross(ni, pj)
                acc = _unit(_add(acc, max((pj, _scale(pj, -1.0), qj, _scale(qj, -1.0)), key=lambda v: _dot(v, acc))))
            nxt[i] = acc
        rosy = nxt
    return crease_edges, rosy, edge_tris


def _pair_tris_to_quads(verts, tris, edge_tris, crease_edges, rosy):
    cands = []
    for (u, v), tlist in edge_tris.items():
        if len(tlist) != 2 or (u, v) in crease_edges:
            continue
        t0, t1 = tlist
        cyc0, cyc1 = tris[t0], tris[t1]
        iu = cyc0.index(u)
        o1 = next((x for x in cyc1 if x != u and x != v), -1)
        quad = (u, o1, v, cyc0[(iu + 2) % 3]) if cyc0[(iu + 1) % 3] == v else (u, cyc0[(iu + 1) % 3], v, o1)
        if o1 < 0 or len(set(quad)) != 4:
            continue
        qual = _quad_quality(verts[quad[0]], verts[quad[1]], verts[quad[2]], verts[quad[3]])
        if qual < 0.72:
            continue
        align = abs(_dot(_unit(_sub(verts[quad[1]], verts[quad[0]])), rosy[quad[0]]))
        cands.append((qual + 0.15 * max(align, math.sqrt(max(0.0, 1.0 - align * align))), t0, t1, quad))
    cands.sort(key=lambda x: x[0], reverse=True)
    used, quads = [False] * len(tris), []
    for _, t0, t1, q in cands:
        if not used[t0] and not used[t1]:
            used[t0] = used[t1] = True; quads.append(list(q))
    return quads, [tris[i] for i in range(len(tris)) if not used[i]]


def _catmull_clark_all_quad(verts, faces):
    new_verts, edge_mid, quads = [list(v) for v in verts], {}, []
    def _mid(u, v):
        k = (u, v) if u < v else (v, u)
        idx = edge_mid.get(k)
        if idx is None:
            pu, pv = verts[u], verts[v]
            idx = len(new_verts); edge_mid[k] = idx
            new_verts.append([0.5 * (pu[0] + pv[0]), 0.5 * (pu[1] + pv[1]), 0.5 * (pu[2] + pv[2])])
        return idx
    for f in faces:
        m, inv = len(f), 1.0 / len(f)
        fc = len(new_verts)
        new_verts.append([sum(verts[i][c] for i in f) * inv for c in range(3)])
        mids = [_mid(f[i], f[(i + 1) % m]) for i in range(m)]
        for i in range(m):
            quads.append([f[i], mids[i], fc, mids[(i - 1) % m]])
    return new_verts, quads


def _tangential_smooth_quads(verts, quads, smooth_iters, crease_cos):
    n_v, edge_faces, f_nrms = len(verts), {}, []
    for qi, (a, b, c, d) in enumerate(quads):
        f_nrms.append(_tri_normal(verts[a], verts[b], verts[c])[0])
        for u, v in ((a, b), (b, c), (c, d), (d, a)):
            edge_faces.setdefault((u, v) if u < v else (v, u), []).append(qi)
    adj, locked = [set() for _ in range(n_v)], set()
    for (u, v), fl in edge_faces.items():
        adj[u].add(v); adj[v].add(u)
        if len(fl) != 2 or _dot(f_nrms[fl[0]], f_nrms[fl[1]]) < crease_cos:
            locked.add(u); locked.add(v)
    v_nrms = [[0.0, 0.0, 0.0] for _ in range(n_v)]
    for qi, q in enumerate(quads):
        n = f_nrms[qi]
        for v in q:
            v_nrms[v][0] += n[0]; v_nrms[v][1] += n[1]; v_nrms[v][2] += n[2]
    normals, pos = [_unit(vn) for vn in v_nrms], [list(v) for v in verts]
    for _ in range(max(0, min(smooth_iters, 16))):
        nxt = [list(p) for p in pos]
        for i in range(n_v):
            if i in locked or not adj[i]:
                continue
            inv = 1.0 / len(adj[i])
            avg = (sum(pos[j][0] for j in adj[i]) * inv, sum(pos[j][1] for j in adj[i]) * inv, sum(pos[j][2] for j in adj[i]) * inv)
            delta = _sub(avg, pos[i])
            tang = _sub(delta, _scale(normals[i], _dot(delta, normals[i])))
            nxt[i] = [pos[i][0] + 0.35 * tang[0], pos[i][1] + 0.35 * tang[1], pos[i][2] + 0.35 * tang[2]]
        pos = nxt
    return pos


def retopologize_to_quads(verts, tris, *, target_edge_len=0.2, crease_angle_deg=35.0, smooth_iters=8, backend="AUTO", environ=None):
    """Field-aligned all-quad retopology (native JUPITER-06 C++/GPU with pure-Python parity fallback)."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    v_list = [[float(v[0]), float(v[1]), float(v[2])] for v in verts]
    t_list = [(int(t[0]), int(t[1]), int(t[2])) for t in tris if len(t) == 3]
    if len(v_list) < 3 or not t_list:
        raise QuadRetopoError("Input mesh must have >= 3 vertices and >= 1 triangle")
    if any(not (0 <= a < len(v_list) and 0 <= b < len(v_list) and 0 <= c < len(v_list)) for a, b, c in t_list):
        raise QuadRetopoError("Triangle vertex index out of range")
    t_len, c_deg, s_it = max(1e-4, float(target_edge_len)), max(1.0, min(179.0, float(crease_angle_deg))), max(0, int(smooth_iters))
    if str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK"):
        lib = _jb.get_lib()
        if lib is not None and hasattr(lib, "angelo_jupiter_retopo_field_quad"):
            max_v, max_q = max(len(v_list) * 8, 4096), max(len(t_list) * 4, 4096)
            nv, nq, mq, np = ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_float(0.0), _jb._msb._try_numpy()
            if np is not None:
                vf, ti = np.ascontiguousarray(v_list, dtype=np.float32), np.ascontiguousarray(t_list, dtype=np.int32)
                ov, oq = np.empty((max_v, 3), dtype=np.float32), np.empty((max_q, 4), dtype=np.int32)
                rc = lib.angelo_jupiter_retopo_field_quad(vf.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(v_list), ti.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), len(t_list), t_len, c_deg, s_it, max_v, max_q, ov.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), oq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), _jb._bcode(backend))
                qv, qf = (ov[:nv.value].astype(np.float64).tolist(), oq[:nq.value].tolist()) if (rc >= 0 and nq.value > 0) else (None, None)
            else:
                vf = (ctypes.c_float * (len(v_list) * 3))(*[c for v in v_list for c in v])
                ti = (ctypes.c_int32 * (len(t_list) * 3))(*[i for t in t_list for i in t])
                ov, oq = (ctypes.c_float * (max_v * 3))(), (ctypes.c_int32 * (max_q * 4))()
                rc = lib.angelo_jupiter_retopo_field_quad(vf, len(v_list), ti, len(t_list), t_len, c_deg, s_it, max_v, max_q, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), _jb._bcode(backend))
                qv = [[float(ov[i * 3]), float(ov[i * 3 + 1]), float(ov[i * 3 + 2])] for i in range(nv.value)] if (rc >= 0 and nq.value > 0) else None
                qf = [[int(oq[i * 4]), int(oq[i * 4 + 1]), int(oq[i * 4 + 2]), int(oq[i * 4 + 3])] for i in range(nq.value)] if (rc >= 0 and nq.value > 0) else None
            if rc >= 0 and nq.value > 0:
                valid, py_q = _validate_quads(qv, qf)
                ms, bname = (time.perf_counter() - t0) * 1000.0, _jb.BACKEND_NAMES.get(rc, "CPU")
                perf_flags.record_trace("jupiter_quad_retopo", ms, extra={"quads": len(qf), "quality": round(py_q, 4), "backend": bname}, environ=environ)
                return {"verts": qv, "quads": qf, "num_verts": len(qv), "num_quads": len(qf), "mean_quad_quality": float(mq.value if mq.value > 0.0 else py_q), "all_quads_valid": valid, "backend": bname, "elapsed_ms": ms}
    crease_cos = math.cos(math.radians(c_deg))
    crease_edges, rosy, edge_tris = _smooth_4rosy_field(v_list, t_list, crease_cos, s_it)
    paired, leftover = _pair_tris_to_quads(v_list, t_list, edge_tris, crease_edges, rosy)
    mean_elen = sum(_norm(_sub(v_list[u], v_list[v])) for u, v in edge_tris) / max(len(edge_tris), 1)
    if not leftover and paired:
        out_v, out_q = [list(v) for v in v_list], paired
        if mean_elen > 1.8 * t_len and len(out_q) < 2048:
            out_v, out_q = _catmull_clark_all_quad(out_v, out_q)
    else:
        out_v, out_q = _catmull_clark_all_quad(v_list, paired + [list(t) for t in leftover])
    out_v = _tangential_smooth_quads(out_v, out_q, s_it, crease_cos)
    valid, mean_q = _validate_quads(out_v, out_q)
    ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("jupiter_quad_retopo", ms, extra={"quads": len(out_q), "quality": round(mean_q, 4), "backend": "PYTHON"}, environ=environ)
    return {"verts": out_v, "quads": out_q, "num_verts": len(out_v), "num_quads": len(out_q), "mean_quad_quality": float(mean_q), "all_quads_valid": valid, "backend": "PYTHON", "elapsed_ms": ms}


def _triangulate_faces(faces):
    tris = []
    for f in faces:
        if len(f) == 3: tris.append((int(f[0]), int(f[1]), int(f[2])))
        elif len(f) >= 4:
            a = int(f[0])
            for i in range(1, len(f) - 1): tris.append((a, int(f[i]), int(f[i + 1])))
    return tris


def _tri_angles_3d(p0, p1, p2):
    pts = (p0, p1, p2)
    return [max(1e-3, min(math.pi - 1e-3, math.acos(max(-1.0, min(1.0, _dot(u := _sub(pts[(i + 1) % 3], pts[i]), v := _sub(pts[(i + 2) % 3], pts[i])) / max(_norm(u) * _norm(v), _EPS)))))) for i in range(3)]


def _tri_angles_2d(u0, u1, u2):
    pts = (u0, u1, u2)
    out = []
    for i in range(3):
        ax, ay = pts[(i + 1) % 3][0] - pts[i][0], pts[(i + 1) % 3][1] - pts[i][1]
        bx, by = pts[(i + 2) % 3][0] - pts[i][0], pts[(i + 2) % 3][1] - pts[i][1]
        out.append(math.acos(max(-1.0, min(1.0, (ax * bx + ay * by) / max(math.hypot(ax, ay) * math.hypot(bx, by), _EPS)))))
    return out


def _uv_abfpp_py(verts, tris, max_iters):
    n_v, n_t = len(verts), len(tris)
    betas = [_tri_angles_3d(verts[a], verts[b], verts[c]) for a, b, c in tris]
    alphas, inv_w = [list(b) for b in betas], [[max(b * b, 0.04) for b in row] for row in betas]
    edge_cnt, v_corners = {}, [[] for _ in range(n_v)]
    for ti, (a, b, c) in enumerate(tris):
        for ci, vid in enumerate((a, b, c)): v_corners[vid].append((ti, ci))
        for u, v in ((a, b), (b, c), (c, a)):
            k = (u, v) if u < v else (v, u); edge_cnt[k] = edge_cnt.get(k, 0) + 1
    bdy_verts = {v for (u, w), cnt in edge_cnt.items() if cnt == 1 for v in (u, w)}
    int_verts = [v for v in range(n_v) if v not in bdy_verts and v_corners[v]]
    for _ in range(max(1, min(max_iters, 40))):
        for ti in range(n_t):
            s, ws = sum(alphas[ti]) - math.pi, sum(inv_w[ti])
            for ci in range(3): alphas[ti][ci] = max(1e-3, min(math.pi - 1e-3, alphas[ti][ci] - s * (inv_w[ti][ci] / ws)))
        for v in int_verts:
            cs = v_corners[v]
            s, ws = sum(alphas[ti][ci] for ti, ci in cs) - math.tau, sum(inv_w[ti][ci] for ti, ci in cs)
            for ti, ci in cs: alphas[ti][ci] = max(1e-3, min(math.pi - 1e-3, alphas[ti][ci] - s * (inv_w[ti][ci] / ws)))
    inv_n = 1.0 / n_v
    ctr = [sum(v[c] for v in verts) * inv_n for c in range(3)]
    centered = [(v[0] - ctr[0], v[1] - ctr[1], v[2] - ctr[2]) for v in verts]
    if bdy_verts:
        cov = [[sum(p[r] * p[c] for p in centered) for c in range(3)] for r in range(3)]
        e1, e2 = (1.0, 0.2, 0.1), (0.1, 1.0, 0.2)
        for _ in range(16): e1 = _unit((_dot(cov[0], e1), _dot(cov[1], e1), _dot(cov[2], e1)))
        for _ in range(16):
            e2 = (_dot(cov[0], e2), _dot(cov[1], e2), _dot(cov[2], e2))
            e2 = _unit(_sub(e2, _scale(e1, _dot(e2, e1))))
        uvs = [[_dot(p, e1), _dot(p, e2)] for p in centered]
        a_i = max(bdy_verts, key=lambda i: uvs[i][0] ** 2 + uvs[i][1] ** 2)
        b_i = max(bdy_verts, key=lambda i: (uvs[i][0] - uvs[a_i][0]) ** 2 + (uvs[i][1] - uvs[a_i][1]) ** 2)
        pinned = {a_i, b_i}
        for _ in range(max(2, min(max_iters, 24))):
            au, av, aw = [0.0] * n_v, [0.0] * n_v, [0.0] * n_v
            for ti, tri_v in enumerate(tris):
                al = alphas[ti]
                for c in range(3):
                    vi, vj, vk = tri_v[c], tri_v[(c + 1) % 3], tri_v[(c + 2) % 3]
                    sr = math.sin(al[(c + 1) % 3]) / max(math.sin(al[(c + 2) % 3]), 1e-3)
                    ca, sa = math.cos(al[c]), math.sin(al[c])
                    dx, dy = uvs[vj][0] - uvs[vi][0], uvs[vj][1] - uvs[vi][1]
                    au[vk] += uvs[vi][0] + sr * (ca * dx - sa * dy); av[vk] += uvs[vi][1] + sr * (sa * dx + ca * dy); aw[vk] += 1.0
            for v in range(n_v):
                if v not in pinned and aw[v] > 0.0:
                    uvs[v][0] = 0.5 * uvs[v][0] + 0.5 * (au[v] / aw[v]); uvs[v][1] = 0.5 * uvs[v][1] + 0.5 * (av[v] / aw[v])
    else:
        uvs = [[u_p[0] / max(1.0 - min(u_p[2], 0.92), 0.08), u_p[1] / max(1.0 - min(u_p[2], 0.92), 0.08)] for u_p in (_unit(p) for p in centered)]
    min_u, max_u = min(p[0] for p in uvs), max(p[0] for p in uvs)
    min_v, max_v = min(p[1] for p in uvs), max(p[1] for p in uvs)
    span = max(max_u - min_u, max_v - min_v, 1e-8)
    uvs = [[max(0.0, min(1.0, (p[0] - min_u) / span)), max(0.0, min(1.0, (p[1] - min_v) / span))] for p in uvs]
    ang_sum, a3_list, a2_list = 0.0, [], []
    for ti, (a, b, c) in enumerate(tris):
        ang2 = _tri_angles_2d(uvs[a], uvs[b], uvs[c])
        ang_sum += sum(abs(ang2[ci] - betas[ti][ci]) for ci in range(3))
        a3_list.append(_tri_normal(verts[a], verts[b], verts[c])[1])
        a2_list.append(0.5 * abs((uvs[b][0] - uvs[a][0]) * (uvs[c][1] - uvs[a][1]) - (uvs[b][1] - uvs[a][1]) * (uvs[c][0] - uvs[a][0])))
    s3, s2 = max(sum(a3_list), _EPS), max(sum(a2_list), _EPS)
    dist = sum(abs(a2 / s2 - a3 / s3) for a3, a2 in zip(a3_list, a2_list))
    return uvs, math.degrees(ang_sum / max(3 * n_t, 1)), dist, min(1.0, sum(a2_list))


def unwrap_uv_abfpp(verts, tris_or_quads, *, max_iters=20, backend="AUTO", environ=None):
    """ABF++ UV flattening for triangle or quad meshes (returns per-vertex UVs in ``[0, 1]^2``)."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    v_list = [[float(v[0]), float(v[1]), float(v[2])] for v in verts]
    t_list = _triangulate_faces(tris_or_quads)
    if len(v_list) < 3 or not t_list:
        raise QuadRetopoError("Input mesh must have >= 3 vertices and >= 1 face")
    if any(not (0 <= a < len(v_list) and 0 <= b < len(v_list) and 0 <= c < len(v_list)) for a, b, c in t_list):
        raise QuadRetopoError("Face vertex index out of range")
    mi = max(1, int(max_iters))
    if str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK"):
        lib = _jb.get_lib()
        if lib is not None and hasattr(lib, "angelo_jupiter_uv_abfpp"):
            m_err, a_dist, np = ctypes.c_float(0.0), ctypes.c_float(0.0), _jb._msb._try_numpy()
            if np is not None:
                vf, ti = np.ascontiguousarray(v_list, dtype=np.float32), np.ascontiguousarray(t_list, dtype=np.int32)
                ouv = np.empty((len(v_list), 2), dtype=np.float32)
                rc = lib.angelo_jupiter_uv_abfpp(vf.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(v_list), ti.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), len(t_list), mi, ouv.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), ctypes.byref(m_err), ctypes.byref(a_dist))
                if rc >= 0:
                    uvc = np.clip(ouv, 0.0, 1.0)
                    a, b, c = uvc[ti[:, 0]], uvc[ti[:, 1]], uvc[ti[:, 2]]
                    cov = float(min(1.0, 0.5 * np.sum(np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])))))
                    uvs = uvc.astype(np.float64).tolist()
            else:
                vf = (ctypes.c_float * (len(v_list) * 3))(*[c for v in v_list for c in v])
                ti = (ctypes.c_int32 * (len(t_list) * 3))(*[i for t in t_list for i in t])
                out_uv = (ctypes.c_float * (len(v_list) * 2))()
                rc = lib.angelo_jupiter_uv_abfpp(vf, len(v_list), ti, len(t_list), mi, out_uv, ctypes.byref(m_err), ctypes.byref(a_dist))
                if rc >= 0:
                    uvs = [[max(0.0, min(1.0, float(out_uv[i * 2]))), max(0.0, min(1.0, float(out_uv[i * 2 + 1])))] for i in range(len(v_list))]
                    cov = min(1.0, sum(0.5 * abs((uvs[b][0] - uvs[a][0]) * (uvs[c][1] - uvs[a][1]) - (uvs[b][1] - uvs[a][1]) * (uvs[c][0] - uvs[a][0])) for a, b, c in t_list))
            if rc >= 0:
                ms, bname = (time.perf_counter() - t0) * 1000.0, _jb.jupiter_capabilities().get("backend_name", "CPU")
                perf_flags.record_trace("jupiter_uv_abfpp", ms, extra={"verts": len(uvs), "angle_err": round(m_err.value, 3), "backend": bname}, environ=environ)
                return {"uvs": uvs, "num_uvs": len(uvs), "mean_angle_err_deg": float(m_err.value), "area_distortion": float(a_dist.value), "uv_coverage": float(cov), "backend": bname, "elapsed_ms": ms}
    uvs, m_err, a_dist, cov = _uv_abfpp_py(v_list, t_list, mi)
    ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("jupiter_uv_abfpp", ms, extra={"verts": len(uvs), "angle_err": round(m_err, 3), "backend": "PYTHON"}, environ=environ)
    return {"uvs": uvs, "num_uvs": len(uvs), "mean_angle_err_deg": float(m_err), "area_distortion": float(a_dist), "uv_coverage": float(cov), "backend": "PYTHON", "elapsed_ms": ms}


def retopo_and_unwrap(verts, tris, *, target_edge_len=0.2, crease_angle_deg=35.0, smooth_iters=8, max_uv_iters=20, backend="AUTO", environ=None):
    """One-call JUPITER-06 pipeline producing an all-quad retopologized mesh + ABF++ UVs."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    retopo = retopologize_to_quads(verts, tris, target_edge_len=target_edge_len, crease_angle_deg=crease_angle_deg, smooth_iters=smooth_iters, backend=backend, environ=environ)
    uv = unwrap_uv_abfpp(retopo["verts"], retopo["quads"], max_iters=max_uv_iters, backend=backend, environ=environ)
    ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("jupiter_retopo_and_unwrap", ms, extra={"quads": retopo["num_quads"], "backend": retopo["backend"]}, environ=environ)
    return {
        "verts": retopo["verts"], "quads": retopo["quads"], "uvs": uv["uvs"],
        "num_verts": retopo["num_verts"], "num_quads": retopo["num_quads"],
        "mean_quad_quality": retopo["mean_quad_quality"], "all_quads_valid": retopo["all_quads_valid"],
        "mean_angle_err_deg": uv["mean_angle_err_deg"], "area_distortion": uv["area_distortion"],
        "uv_coverage": uv["uv_coverage"], "backend": retopo["backend"], "elapsed_ms": ms,
    }
