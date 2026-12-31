# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender main-thread read-only executor for ``angelo_measure`` (BBOX/MESH_BVH, truncation-honest assertions)."""
from collections import namedtuple
from itertools import islice
import math, time  # noqa: E401
from . import handles_v2
from .measure_tool_spec import DEFAULT_MAX_DISTANCE, DEFAULT_TOLERANCE, validate_measure
from .refusal_codes import RefusalError, refusal_code

MAX_MEASURE_VERTICES, MAX_MEASURE_FACES, MAX_FALLBACK_TRI_PAIRS = 500_000, 500_000, 200_000
_TRUNC_KEYS = ("objects_truncated", "pairs_truncated", "overlap_truncated", "uv_overlap_truncated")
_INCOMPLETE_REASON = "Measurement was truncated and cannot certify the requested predicate"
_BUDGET_HOOK = None
_MeshSnap = namedtuple("_MeshSnap", "handle name obj_type space evaluated is_mesh verts polys tris edges bbox_min bbox_max matrix_det")

def _truncation_reasons(raw):
    if not isinstance(raw, dict): return []
    reasons = list(dict.fromkeys(r for r in (raw.get("incomplete_reasons") or ()) if isinstance(r, str) and r))
    for k in _TRUNC_KEYS:
        if raw.get(k) is True and k not in reasons: reasons.append(k)
    return reasons or [k for k in ("truncated", "incomplete") if raw.get(k) is True]

def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _norm(v): return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
def _dist_sq(p, q): return _dot(_sub(p, q), _sub(p, q))
def _add_s(a, b, s): return (a[0] + b[0] * s, a[1] + b[1] * s, a[2] + b[2] * s)
def _tri_area2(a, b, c): return _norm(_cross(_sub(b, a), _sub(c, a)))
def _valid_tris(snap): return [(a, b, c) for a, b, c in snap.tris if _tri_area2(snap.verts[a], snap.verts[b], snap.verts[c]) >= 2e-18]
def _point_seg_dist_sq(p, u, v):
    d = _sub(v, u); l2 = _dot(d, d)
    return _dist_sq(p, u) if l2 < 1e-18 else _dist_sq(p, _add_s(u, d, max(0.0, min(1.0, _dot(_sub(p, u), d) / l2))))
def _mat_rows(matrix): return [[float(matrix[r][c]) for c in range(4)] for r in range(3)]
def _mat_det3(r): return (r[0][0] * (r[1][1] * r[2][2] - r[1][2] * r[2][1]) - r[0][1] * (r[1][0] * r[2][2] - r[1][2] * r[2][0]) + r[0][2] * (r[1][0] * r[2][1] - r[1][1] * r[2][0]))
def _bbox_of(pts): return (None, None) if not pts else ([min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)])
def _box_stats(lo, hi): return [hi[i] - lo[i] for i in range(3)], [0.5 * (lo[i] + hi[i]) for i in range(3)]
def _apply_mat(rows, pt):
    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
    return (x, y, z) if rows is None else (rows[0][0] * x + rows[0][1] * y + rows[0][2] * z + rows[0][3], rows[1][0] * x + rows[1][1] * y + rows[1][2] * z + rows[1][3], rows[2][0] * x + rows[2][1] * y + rows[2][2] * z + rows[2][3])

def _extract_mesh_snap(obj, handle, depsgraph, *, evaluated=True, space="WORLD"):
    if _BUDGET_HOOK is not None: _BUDGET_HOOK(0)
    rows = _mat_rows(obj.matrix_world) if space == "WORLD" else None
    det, name = (_mat_det3(rows) if rows is not None else 1.0), str(obj.name)[:128]
    if obj.type == "MESH" and getattr(obj, "data", None) is not None:
        eval_obj, mesh = None, obj.data
        try:
            if evaluated and depsgraph is not None and hasattr(obj, "evaluated_get"):
                eval_obj = obj.evaluated_get(depsgraph)
                if space == "WORLD" and hasattr(eval_obj, "matrix_world"):
                    rows = _mat_rows(eval_obj.matrix_world); det = _mat_det3(rows)
                cand = eval_obj.to_mesh() if hasattr(eval_obj, "to_mesh") else None
                if cand is not None: mesh = cand
            if len(mesh.vertices) > MAX_MEASURE_VERTICES or len(getattr(mesh, "polygons", ())) > MAX_MEASURE_FACES:
                raise RefusalError("Mesh exceeds bounded angelo_measure limits", code="LIMIT_EXCEEDED")
            verts = [_apply_mat(rows, v.co) for v in mesh.vertices]
            polys = [tuple(int(i) for i in p.vertices) for p in getattr(mesh, "polygons", ()) if len(p.vertices) >= 3]
            tris = []
            if hasattr(mesh, "calc_loop_triangles") and hasattr(mesh, "loop_triangles"):
                try:
                    mesh.calc_loop_triangles()
                    tris = [(int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])) for lt in mesh.loop_triangles]
                except (RuntimeError, AttributeError, TypeError): tris = []
            if not tris and polys:
                tris = [(pv[0], pv[i], pv[i + 1]) for pv in polys for i in range(1, len(pv) - 1)]
            if _BUDGET_HOOK is not None: _BUDGET_HOOK(len(verts) + len(tris))
            edges = [(int(e.vertices[0]), int(e.vertices[1])) for e in getattr(mesh, "edges", ())]
            lo, hi = _bbox_of(verts)
            if lo is not None:
                return _MeshSnap(handle, name, obj.type, space, evaluated, True, verts, polys, tris, edges, lo, hi, det)
        finally:
            if eval_obj is not None and hasattr(eval_obj, "to_mesh_clear"): eval_obj.to_mesh_clear()
    corners = getattr(obj, "bound_box", None)
    lo, hi = _bbox_of([_apply_mat(rows, c) for c in corners] if corners else [_apply_mat(rows, (0.0, 0.0, 0.0))])
    return _MeshSnap(handle, name, obj.type, space, evaluated, False, [], [], [], [], lo, hi, det)

def _bbox_gap(lo_a, hi_a, lo_b, hi_b):
    axis_gaps = [max(lo_a[i] - hi_b[i], lo_b[i] - hi_a[i]) for i in range(3)]
    overlaps = all(g <= 0.0 for g in axis_gaps)
    return math.sqrt(sum(max(0.0, g) ** 2 for g in axis_gaps)), overlaps, axis_gaps, ([max(0.0, -g) for g in axis_gaps] if overlaps else [0.0, 0.0, 0.0])

def _point_tri_dist_sq(p, a, b, c):
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    if _norm(_cross(ab, ac)) < 2e-18:
        return min(_point_seg_dist_sq(p, a, b), _point_seg_dist_sq(p, b, c), _point_seg_dist_sq(p, c, a))
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0: return _dot(ap, ap)
    bp = _sub(p, b); d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0.0 and d4 <= d3: return _dot(bp, bp)
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        return _dist_sq(p, _add_s(a, ab, d1 / (d1 - d3))) if abs(d1 - d3) >= 1e-18 else _dot(ap, ap)
    cp = _sub(p, c); d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0.0 and d5 <= d6: return _dot(cp, cp)
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        return _dist_sq(p, _add_s(a, ac, d2 / (d2 - d6))) if abs(d2 - d6) >= 1e-18 else _dot(ap, ap)
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        denom = (d4 - d3) + (d5 - d6)
        return _dist_sq(p, _add_s(b, _sub(c, b), (d4 - d3) / denom)) if abs(denom) >= 1e-18 else _dot(bp, bp)
    denom = va + vb + vc
    if abs(denom) < 1e-18:
        return min(_point_seg_dist_sq(p, a, b), _point_seg_dist_sq(p, b, c), _point_seg_dist_sq(p, c, a))
    inv = 1.0 / denom; v, w = vb * inv, vc * inv
    return _dist_sq(p, (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w, a[2] + ab[2] * v + ac[2] * w))

def _ray_tri_hit(origin, direction, a, b, c, max_dist):
    eps = 1e-9; e1, e2 = _sub(b, a), _sub(c, a); n = _cross(e1, e2); n_len = _norm(n)
    if n_len < 2e-18: return None
    h = _cross(direction, e2); det = _dot(e1, h)
    if abs(det) < eps: return None
    inv, s = 1.0 / det, _sub(origin, a); u = inv * _dot(s, h)
    if not (-eps <= u <= 1.0 + eps): return None
    q = _cross(s, e1); v = inv * _dot(direction, q)
    if v < -eps or u + v > 1.0 + eps: return None
    t = inv * _dot(e2, q)
    if not (eps <= t <= max_dist): return None
    return t, _add_s(origin, direction, t), (n[0] / n_len, n[1] / n_len, n[2] / n_len)

def _seg_crosses_tri(p, q, a, b, c, eps=1e-7):
    n = _cross(_sub(b, a), _sub(c, a)); n_len = _norm(n)
    if n_len < 2e-18: return False
    dp, dq = _dot(_sub(p, a), n) / n_len, _dot(_sub(q, a), n) / n_len
    if not ((dp > eps and dq < -eps) or (dp < -eps and dq > eps)): return False
    hit, margin = _add_s(p, _sub(q, p), dp / (dp - dq)), eps * n_len * n_len
    return (_dot(_cross(_sub(b, a), _sub(hit, a)), n) > margin
            and _dot(_cross(_sub(c, b), _sub(hit, b)), n) > margin
            and _dot(_cross(_sub(a, c), _sub(hit, c)), n) > margin)

def _tris_cross(ta, tb):
    return any(_seg_crosses_tri(ta[k], ta[(k + 1) % 3], *tb) or _seg_crosses_tri(tb[k], tb[(k + 1) % 3], *ta) for k in range(3))

def _interior_samples(snap, tris):
    pts = list(snap.verts[:32])
    if not (tris and _manifold_stats(snap)["is_closed"]): return pts
    min_dim = min(snap.bbox_max[i] - snap.bbox_min[i] for i in range(3))
    if min_dim <= 1e-12: return pts
    nudge, v = min(1e-4, 0.05 * min_dim), snap.verts
    sign = (-1.0 if _signed_volume(snap) < 0.0 else 1.0) * (-1.0 if snap.matrix_det < 0.0 else 1.0)
    for a, b, c in tris[::max(1, len(tris) // 32)][:32]:
        va, vb, vc = v[a], v[b], v[c]; n = _cross(_sub(vb, va), _sub(vc, va)); nl = _norm(n)
        if nl >= 2e-18:
            pts.append(_add_s(((va[0] + vb[0] + vc[0]) / 3.0, (va[1] + vb[1] + vc[1]) / 3.0, (va[2] + vb[2] + vc[2]) / 3.0), n, -sign * nudge / nl))
    return pts

def _check_contained(snap_a, snap_b, tris_a, tris_b):
    ray = (0.9713, 0.1931, 0.1379)
    def _probe(src, s_tris, dst, d_tris):
        if not (src.verts and d_tris and _manifold_stats(dst)["is_closed"]): return False, False
        lo, hi = dst.bbox_min, dst.bbox_max
        for pt in _interior_samples(src, s_tris):
            if not all(lo[i] + 1e-6 < pt[i] < hi[i] - 1e-6 for i in range(3)): continue
            if min(_point_tri_dist_sq(pt, dst.verts[a], dst.verts[b], dst.verts[c]) for a, b, c in d_tris) <= 1e-12: continue
            if (sum(1 for a, b, c in d_tris if _ray_tri_hit(pt, ray, dst.verts[a], dst.verts[b], dst.verts[c], 1e9) is not None) % 2) == 1:
                return True, all(lo[i] - 1e-6 <= p[i] <= hi[i] + 1e-6 for p in src.verts for i in range(3))
        return False, False
    hit_ab, full_ab = _probe(snap_a, tris_a, snap_b, tris_b)
    if full_ab: return True, "A_IN_B"
    hit_ba, full_ba = _probe(snap_b, tris_b, snap_a, tris_a)
    if full_ba: return True, "B_IN_A"
    return (hit_ab or hit_ba), None

def _mesh_bvh_clearance(snap_a, snap_b, tolerance):
    """Exact mesh surface distance and intersection; returns ``(method, dist, intersecting, contained)``."""
    ta, tb = (_valid_tris(snap_a), _valid_tris(snap_b)) if (snap_a.is_mesh and snap_b.is_mesh) else ([], [])
    if not (ta and tb): return "BBOX", None, None, None
    try:
        from .action_spatial_clearance import mesh_clearance_indexed
        res = mesh_clearance_indexed(snap_a.verts, ta, snap_b.verts, tb,
                                     contact_mm=max(0.05, tolerance * 1000.0), near_gap_mm=max(5.0, tolerance * 10000.0))
        return ("MESH_BVH", float(res.get("_raw_surface_distance", res.get("surface_distance", 0.0))),
                bool(res.get("intersecting")), res.get("contained"))
    except RefusalError: raise
    except Exception: pass  # noqa: BLE001
    va, vb = snap_a.verts, snap_b.verts
    try:
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree
        bvh_a, bvh_b = BVHTree.FromPolygons(va, ta), BVHTree.FromPolygons(vb, tb)
        pairs = bvh_a.overlap(bvh_b)
        if pairs:
            capped = len(pairs) > MAX_FALLBACK_TRI_PAIRS
            crossing = any(_tris_cross((va[ta[i][0]], va[ta[i][1]], va[ta[i][2]]),
                                       (vb[tb[j][0]], vb[tb[j][1]], vb[tb[j][2]])) for i, j in pairs[:MAX_FALLBACK_TRI_PAIRS])
            pen, contained = (False, None) if crossing else _check_contained(snap_a, snap_b, ta, tb)
            if crossing or pen: return "MESH_BVH_APPROX", 0.0, True, contained
            if capped: return "MESH_BVH_APPROX", None, None, contained
            try:
                from mathutils import geometry as _mgeom
                if not hasattr(_mgeom, "closest_point_on_tri"): raise ImportError("no closest_point_on_tri")
            except Exception: return "MESH_BVH_APPROX", None, None, contained
            min_sq = min(
                (min(_point_tri_dist_sq(va[v], vb[tb[j][0]], vb[tb[j][1]], vb[tb[j][2]]) for v in ta[i]) for i, j in pairs), default=math.inf)
            min_sq = min(min_sq, min(
                (min(_point_tri_dist_sq(vb[v], va[ta[i][0]], va[ta[i][1]], va[ta[i][2]]) for v in tb[j]) for i, j in pairs), default=math.inf))
            d = math.sqrt(min_sq) if math.isfinite(min_sq) else None
            return ("MESH_BVH_APPROX", d, False, contained) if (d is not None and d <= tolerance) else ("MESH_BVH_APPROX", d, None, contained)
        dists = ([h[3] for v in va if (h := bvh_b.find_nearest(Vector(v)))[3] is not None]
                 + [h[3] for v in vb if (h := bvh_a.find_nearest(Vector(v)))[3] is not None])
        pen, contained = _check_contained(snap_a, snap_b, ta, tb)
        return "MESH_BVH_APPROX", (0.0 if pen else (float(min(dists)) if dists else 0.0)), bool(pen), contained
    except RefusalError: raise
    except Exception: pass  # noqa: BLE001
    if len(ta) * len(tb) > MAX_FALLBACK_TRI_PAIRS:
        bbox_ov = _bbox_gap(snap_a.bbox_min, snap_a.bbox_max, snap_b.bbox_min, snap_b.bbox_max)[1]
        return ("MESH_BVH_APPROX", None, None, None) if bbox_ov else ("BBOX", None, None, None)
    min_sq = min([_point_tri_dist_sq(p, vb[i0], vb[i1], vb[i2]) for p in va for i0, i1, i2 in tb]
                 + [_point_tri_dist_sq(p, va[i0], va[i1], va[i2]) for p in vb for i0, i1, i2 in ta], default=math.inf)
    crossing = any(_tris_cross((va[ia0], va[ia1], va[ia2]), (vb[ib0], vb[ib1], vb[ib2]))
                   for ia0, ia1, ia2 in ta for ib0, ib1, ib2 in tb)
    pen, contained = (False, None) if crossing else _check_contained(snap_a, snap_b, ta, tb)
    intersecting = crossing or pen
    return "MESH_BVH_APPROX", (0.0 if intersecting else (math.sqrt(min_sq) if math.isfinite(min_sq) else 0.0)), intersecting, contained

def _manifold_stats(snap):
    if not snap.is_mesh: raise RefusalError("MANIFOLD measurement requires a MESH object", code="VALIDATION")
    edge_uses, dir_edges, used_verts = {}, {}, set()
    for e0, e1 in snap.edges:
        edge_uses.setdefault((e0, e1) if e0 <= e1 else (e1, e0), 0); used_verts.update((e0, e1))
    faces = snap.polys if snap.polys else snap.tris
    for poly in faces:
        used_verts.update(poly); n = len(poly)
        for i in range(n):
            u, v = poly[i], poly[(i + 1) % n]
            key = (u, v) if u <= v else (v, u)
            edge_uses[key] = edge_uses.get(key, 0) + 1; dir_edges[(u, v)] = dir_edges.get((u, v), 0) + 1
    boundary, nonmanifold, wire = sum(c == 1 for c in edge_uses.values()), sum(c > 2 for c in edge_uses.values()), sum(c == 0 for c in edge_uses.values())
    inconsistent = sum(1 for (u, v), c in edge_uses.items() if c == 2 and (dir_edges.get((u, v), 0) != 1 or dir_edges.get((v, u), 0) != 1))
    loose = max(0, len(snap.verts) - len(used_verts))
    is_manifold = bool(faces and boundary == 0 and nonmanifold == 0 and wire == 0 and loose == 0)
    consistent = inconsistent == 0
    return {"is_manifold": is_manifold, "consistent_winding": consistent, "inconsistent_edges": inconsistent,
            "is_closed": bool(is_manifold and consistent), "boundary_edges": boundary, "nonmanifold_edges": nonmanifold,
            "wire_edges": wire, "loose_verts": loose, "vertex_count": len(snap.verts), "edge_count": len(edge_uses), "face_count": len(faces)}


def _surface_area(snap):
    if not snap.is_mesh: raise RefusalError("AREA measurement requires a MESH object", code="VALIDATION")
    v = snap.verts; return sum(0.5 * _norm(_cross(_sub(v[i1], v[i0]), _sub(v[i2], v[i0]))) for i0, i1, i2 in snap.tris)
def _signed_volume(snap):
    if not snap.is_mesh: raise RefusalError("VOLUME measurement requires a MESH object", code="VALIDATION")
    v = snap.verts; vol = sum(_dot(v[i0], _cross(v[i1], v[i2])) / 6.0 for i0, i1, i2 in snap.tris)
    return -vol if snap.matrix_det < 0.0 else vol

def _ray_mesh_hit(snap, origin, direction, max_dist):
    tris = _valid_tris(snap)
    if not tris: return None
    found = None
    try:
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree
        loc, norm, face_idx, dist = BVHTree.FromPolygons(snap.verts, tris).ray_cast(Vector(origin), Vector(direction), max_dist)
        if loc is not None and dist is not None:
            found = (float(dist), [float(loc[0]), float(loc[1]), float(loc[2])], [float(norm[0]), float(norm[1]), float(norm[2])], int(face_idx))
    except Exception:  # noqa: BLE001
        best_t = max_dist
        for f_idx, (i0, i1, i2) in enumerate(tris):
            hit = _ray_tri_hit(origin, direction, snap.verts[i0], snap.verts[i1], snap.verts[i2], best_t)
            if hit is not None: best_t, found = hit[0], (hit[0], list(hit[1]), list(hit[2]), f_idx)
    if found is not None and snap.matrix_det < 0.0:
        found = (found[0], found[1], [-found[2][0], -found[2][1], -found[2][2]], found[3])
    return found

def _raycast(window, item, depsgraph):
    from . import headless_read_helpers as _rh, scene_queries
    origin, d_len = tuple(item["origin"]), _norm(item["direction"])
    direction, max_dist = tuple(c / d_len for c in item["direction"]), float(item.get("max_distance", DEFAULT_MAX_DISTANCE))
    objs = ([(h, o) for o, h in (_rh.resolve_read_target(window, item["target"]),)] if "target" in item
            else [(h, o) for o, h in (_rh.resolve_read_target(window, ref) for ref in item["targets"])] if "targets" in item
            else [(scene_queries.object_handle(o), o) for o in islice(window.scene.objects, scene_queries.MAX_OBJECTS) if o.type == "MESH"])
    best = None
    for handle, obj in objs:
        snap = _extract_mesh_snap(obj, handle, depsgraph, evaluated=item["evaluated"], space=item["space"])
        if snap.is_mesh and snap.tris:
            hit = _ray_mesh_hit(snap, origin, direction, max_dist)
            if hit is not None and (best is None or hit[0] < best["distance"]):
                best = {"hit": True, "distance": hit[0], "location": hit[1], "normal": hit[2],
                        "face_index": hit[3], "object": handle, "object_name": snap.name, "method": "MESH_BVH"}
    return best or {"hit": False, "distance": None, "location": None, "normal": None,
                    "face_index": None, "object": None, "object_name": None, "method": "MESH_BVH"}

def _eval_assertion(actual, op, expected, tol, precision=None, explicit_tol=None, *, truncated=False, metric=None):
    norm = {"<": "LT", "<=": "LE", "==": "EQ", ">=": "GE", ">": "GT"}.get(op, op)
    eff_tol = (explicit_tol if explicit_tol is not None
               else max(tol, abs(expected) * (10.0 ** (-(precision - 1))) * 0.5) if (norm == "EQ" and type(precision) is int) else tol)
    passed = False if (actual is None or not math.isfinite(actual)) else {
        "LT": actual < expected, "LE": actual <= expected + eff_tol, "EQ": abs(actual - expected) <= eff_tol,
        "GE": actual >= expected - eff_tol, "GT": actual > expected}[norm]
    if truncated and (norm in ("EQ", "LE", "LT") or not passed or metric not in ("overlap_count", "defect_count")):
        return {"passed": False, "status": "INCOMPLETE", "reason": _INCOMPLETE_REASON,
                "op": norm, "actual": actual, "expected": expected, "tolerance": eff_tol}
    return {"passed": bool(passed), "op": norm, "actual": actual, "expected": expected, "tolerance": eff_tol}

def _pair_gap_overlap(snap_a, snap_b, tol):
    bbox_dist, bbox_ov, axis_gaps, overlap_ext = _bbox_gap(snap_a.bbox_min, snap_a.bbox_max, snap_b.bbox_min, snap_b.bbox_max)
    method, surf_dist, mesh_int, contained = _mesh_bvh_clearance(snap_a, snap_b, tol)
    base = {"target": snap_a.handle, "target_b": snap_b.handle, "method": method, "bbox_gap": bbox_dist,
            "bbox_overlaps": bbox_ov, "bbox_overlap_extents": overlap_ext, "axis_gaps": axis_gaps}
    if method in ("MESH_BVH", "MESH_BVH_APPROX"):
        if mesh_int is None:
            gap = bbox_dist if surf_dist is None else surf_dist
            base.update(status="UNCONFIRMED", gap=gap, gap_mm=gap * 1000.0, mesh_intersecting=None,
                        confirmed_intersection=False, contained=contained, incomplete=True)
            return base
        gap = 0.0 if mesh_int else surf_dist
        status = "OVERLAP" if mesh_int else ("CONTACT" if surf_dist <= tol else "GAP")
        base.update(status=status, gap=gap, gap_mm=gap * 1000.0, mesh_intersecting=bool(mesh_int),
                    confirmed_intersection=bool(mesh_int), contained=contained)
        return base
    status = "BBOX_OVERLAP_UNCONFIRMED" if bbox_ov else ("CONTACT" if bbox_dist <= tol else "GAP")
    base.update(status=status, gap=bbox_dist, gap_mm=bbox_dist * 1000.0, mesh_intersecting=None,
                confirmed_intersection=False, contained=None)
    return base

def _pairs_of(item):
    return [(item["target"], item["target_b"])] if "target" in item else [
        (item["targets"][i], item["targets"][j]) for i in range(len(item["targets"])) for j in range(i + 1, len(item["targets"]))]


def _measure_one(window, item, depsgraph):
    from . import headless_read_helpers as _rh
    kind, space, evaluated, tol = item["kind"], item["space"], item["evaluated"], float(item.get("tolerance", DEFAULT_TOLERANCE))
    def snap_of(ref): obj, ch = _rh.resolve_read_target(window, ref); return _extract_mesh_snap(obj, ch, depsgraph, evaluated=evaluated, space=space)

    if kind in ("BOUNDS", "DIMENSIONS"):
        snaps = [snap_of(h) for h in ([item["target"]] if "target" in item else item["targets"])]
        rows = []
        for s in snaps:
            dims, center = _box_stats(s.bbox_min, s.bbox_max)
            row = {"target": s.handle, "name": s.name, "space": space, "evaluated": evaluated, "dimensions": dims, "center": center}
            row.update({"method": "MESH_BVH" if s.is_mesh else "BBOX", "min": s.bbox_min, "max": s.bbox_max} if kind == "BOUNDS"
                       else {"diagonal": _norm(tuple(dims)), "min_extent": min(dims), "max_extent": max(dims)})
            rows.append(row)
        metric = "max_dimension" if kind == "BOUNDS" else "max_extent"
        if len(rows) == 1: return rows[0], max(rows[0]["dimensions"]), metric
        u_lo, u_hi = [min(s.bbox_min[i] for s in snaps) for i in range(3)], [max(s.bbox_max[i] for s in snaps) for i in range(3)]
        u_dims, u_ctr = _box_stats(u_lo, u_hi)
        data = {"space": space, "evaluated": evaluated, "items": rows}
        if kind == "BOUNDS": data["union"] = {"min": u_lo, "max": u_hi, "center": u_ctr, "dimensions": u_dims}
        return data, max(u_dims), metric
    if kind == "DISTANCE":
        if "origin" in item:
            s, pt = snap_of(item["target"]), tuple(item["origin"])
            bbox_d = _norm(_sub(pt, [max(s.bbox_min[i], min(pt[i], s.bbox_max[i])) for i in range(3)]))
            vtris = _valid_tris(s) if s.is_mesh else []
            method = "MESH_BVH" if vtris else "BBOX"
            surf_d = math.sqrt(min(_point_tri_dist_sq(pt, s.verts[a], s.verts[b], s.verts[c]) for a, b, c in vtris)) if vtris else (
                math.sqrt(min(_dist_sq(pt, v) for v in s.verts)) if s.verts else bbox_d)
            return {"target": s.handle, "origin": list(pt), "space": space, "evaluated": evaluated, "method": method,
                    "distance": surf_d, "surface_distance": surf_d if method == "MESH_BVH" else None,
                    "bbox_distance": bbox_d, "center_distance": _norm(_sub(pt, _box_stats(s.bbox_min, s.bbox_max)[1]))}, surf_d, "distance"
        rows = []
        for ha, hb in _pairs_of(item):
            sa, sb = snap_of(ha), snap_of(hb); g = _pair_gap_overlap(sa, sb, tol)
            ca, cb = _box_stats(sa.bbox_min, sa.bbox_max)[1], _box_stats(sb.bbox_min, sb.bbox_max)[1]
            r = {"target": sa.handle, "target_b": sb.handle, "space": space, "evaluated": evaluated, "method": g["method"],
                 "distance": g["gap"], "surface_distance": g["gap"] if g["method"] in ("MESH_BVH", "MESH_BVH_APPROX") else None,
                 "bbox_distance": g["bbox_gap"], "center_distance": _norm(_sub(ca, cb)),
                 "bbox_overlaps": g["bbox_overlaps"], "mesh_intersecting": g["mesh_intersecting"]}
            if g.get("incomplete"): r["incomplete"] = True
            rows.append(r)
        if len(rows) == 1: return rows[0], rows[0]["distance"], "distance"
        out_d = {"space": space, "evaluated": evaluated, "pairs": rows}
        if any(r.get("incomplete") for r in rows): out_d["incomplete"] = True
        return out_d, min(r["distance"] for r in rows), "distance"
    if kind in ("GAP_OVERLAP", "CLEARANCE"):
        rows = []
        for ha, hb in _pairs_of(item):
            sa, sb = snap_of(ha), snap_of(hb)
            if sa.handle == sb.handle: raise RefusalError("%s requires two distinct objects" % kind, code="VALIDATION")
            row = _pair_gap_overlap(sa, sb, tol)
            if kind == "CLEARANCE":
                row["clearance_state"] = ("INTERSECTING" if row["confirmed_intersection"] else "UNCONFIRMED" if row["status"] == "UNCONFIRMED"
                                          else "BBOX_OVERLAP_UNCONFIRMED" if row["status"] == "BBOX_OVERLAP_UNCONFIRMED"
                                          else "CONTACT" if row["gap_mm"] <= max(0.5, tol * 1000.0) else "NEAR_GAP" if row["gap_mm"] <= 5.0 else "DISJOINT")
            rows.append(row)
        if len(rows) == 1: return rows[0], rows[0]["gap"], "gap"
        out_g = {"space": space, "evaluated": evaluated, "pairs": rows}
        if any(r.get("incomplete") for r in rows): out_g["incomplete"] = True
        return out_g, min(r["gap"] for r in rows), "gap"
    if kind == "CONTACT":
        sa = snap_of(item["target"])
        if "target_b" not in item:
            gz = float(item.get("ground_z", 0.0)); sg = sa.bbox_min[2] - gz; err, pen, flt = abs(sg), sg < -tol, sg > tol
            return {"target": sa.handle, "ground_z": gz, "min_z": sa.bbox_min[2], "signed_gap": sg, "gap": err,
                    "tolerance": tol, "in_contact": not pen and not flt, "penetrating": pen, "floating": flt,
                    "status": "PENETRATING" if pen else ("FLOATING" if flt else "CONTACT"),
                    "method": "MESH_BVH" if sa.is_mesh else "BBOX"}, err, "gap"
        sb = snap_of(item["target_b"])
        if sa.handle == sb.handle: raise RefusalError("CONTACT target and target_b must be distinct", code="VALIDATION")
        row = _pair_gap_overlap(sa, sb, tol); row.update(in_contact=(row["status"] == "CONTACT"), tolerance=tol); return row, row["gap"], "gap"
    if kind == "RAY_CAST": res = _raycast(window, item, depsgraph); return res, res["distance"], "distance"
    if kind == "MANIFOLD":
        s = snap_of(item["target"]); stats = _manifold_stats(s); stats.update(target=s.handle, evaluated=evaluated)
        return stats, float(stats["boundary_edges"] + stats["nonmanifold_edges"] + stats["wire_edges"] + stats["loose_verts"] + stats["inconsistent_edges"]), "defect_count"
    if kind == "AREA":
        s = snap_of(item["target"]); area = _surface_area(s)
        return {"target": s.handle, "space": space, "evaluated": evaluated, "area": area, "triangle_count": len(s.tris)}, area, "area"
    if kind == "VOLUME":
        s = snap_of(item["target"]); sv, is_closed = _signed_volume(s), _manifold_stats(s)["is_closed"]
        return {"target": s.handle, "space": space, "evaluated": evaluated, "signed_volume": sv, "volume": abs(sv),
                "is_closed": is_closed, "volume_is_approximate": not is_closed}, sv, "signed_volume"
    if kind in ("ALL_PAIRS_OVERLAP", "UV_AUDIT"):
        from . import measure_tool_v2_ops; return measure_tool_v2_ops.measure_v2_one(window, item, depsgraph)
    if kind == "TRAVERSAL":
        from .studios.level_blockout.traversal import evaluate_traversal
        if "origin" in item and "destination" in item:
            pa, pb = item["origin"], item["destination"]
        else:
            sa, sb = snap_of(item["target"]), snap_of(item["target_b"])
            ca, cb = _box_stats(sa.bbox_min, sa.bbox_max)[1], _box_stats(sb.bbox_min, sb.bbox_max)[1]
            pa, pb = [ca[0], ca[1], sa.bbox_max[2]], [cb[0], cb[1], sb.bbox_max[2]]
        res = evaluate_traversal(
            pa, pb, item.get("player_profile", "FPS_STANDARD"), sprinting=bool(item.get("sprinting", False)),
        )
        res.pop("arc_points", None)
        res.pop("metrics", None)
        return res, float(res["distance_3d_m"]), "distance_3d_m"
    raise ValueError("Unsupported measurement kind: %s" % kind)

def execute(window, arguments):
    """Execute 1-16 read-only ``angelo_measure`` calculations in one snapshot."""
    from . import scene_queries
    checked = validate_measure("angelo_measure", arguments)
    scene_queries._main_thread()
    started, initial_epoch = time.monotonic(), scene_queries.document_epoch()
    depsgraph = getattr(getattr(window, "view_layer", None), "depsgraph", None)
    precision, results, all_ok, assertion_outcomes = checked["precision"], [], True, []
    for index, item in enumerate(checked["measurements"]):
        entry_id, kind = item.get("id", "m%d" % index), item["kind"]
        try:
            if "frame_range" in item:
                from . import measure_tool_v2_ops
                entry, passed = measure_tool_v2_ops.measure_frame_range(
                    window, item, entry_id, precision, _measure_one, _eval_assertion)
                if passed is not None: assertion_outcomes.append(passed)
                results.append(entry); continue
            raw, metric_val, metric_name = _measure_one(window, item, depsgraph)
            entry = {"id": entry_id, "kind": kind, "ok": True, "data": handles_v2.round_payload(raw, sig_figs=precision)}
            if "assert_op" in item:
                assertion = _eval_assertion(metric_val, item["assert_op"], item["assert_value"], item["tolerance"], precision=precision,
                                            explicit_tol=item.get("assert_tolerance"), truncated=bool(_truncation_reasons(raw)), metric=metric_name)
                assertion["metric"] = metric_name; assertion_outcomes.append(assertion["passed"])
                entry["assertion"] = handles_v2.round_payload(assertion, sig_figs=precision)
            results.append(entry)
        except (RefusalError, scene_queries.SceneQueryError, ValueError, ArithmeticError, RuntimeError) as err:
            all_ok, code = False, refusal_code(err)
            err_payload = handles_v2.build_self_healing_error(
                "VALIDATION" if code == "UNKNOWN" else code, str(err), op_index=index, kind=kind, path=item.get("target"))
            results.append({"id": entry_id, "kind": kind, "ok": False, "error_code": err_payload["error_code"],
                            "error": err_payload["error"], "recovery": err_payload})
    if scene_queries.document_epoch() != initial_epoch:
        raise RefusalError("Document IDs were replaced during angelo_measure pass; measure again", code="STALE_REVISION")
    out = {"ok": all_ok, "read_only": True, "scene_changed": False, "document_epoch": initial_epoch,
           "precision": precision, "results": results, "measure_ms": round((time.monotonic() - started) * 1000.0, 3)}
    if assertion_outcomes: out["all_assertions_passed"] = all(assertion_outcomes)
    return out
