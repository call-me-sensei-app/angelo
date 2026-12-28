# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agentic CAD/BIM/Revit Remodeling core: Diagnose, Planar Cleanup, Z-Fighting Resolver,
Transform-Invariant Family Instancing, Real-World Metric UVs & Semantic Architectural Rebuild."""

from __future__ import annotations

import hashlib
import math

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

_INTERNAL_SYNC_COLLECTIONS = frozenset({"_BIM_Sync_Previous", "_BIM_Sync_Quarantine"})
_ZFIGHT_SCAN_LIMIT = 256


def is_internal_sync_object(obj) -> bool:
    """Return True if ``obj`` belongs to internal sync backup/quarantine or temporary helpers."""
    if obj.name.startswith("__Angelo_"):
        return True
    cols = tuple(getattr(obj, "users_collection", ()) or ())
    if cols and all(c.name in _INTERNAL_SYNC_COLLECTIONS for c in cols):
        return True
    return any(c.name in _INTERNAL_SYNC_COLLECTIONS for c in cols)


def _resolve_targets(scene, target_names=(), collection_name=None):
    if target_names:
        resolved = []
        missing = []
        for nm in target_names:
            o = scene.objects.get(nm)
            if o is None or o.type != "MESH" or o.data is None:
                missing.append(str(nm))
            else:
                resolved.append(o)
        if missing:
            raise ValueError(f"Target mesh object(s) not found in scene: {', '.join(missing[:8])}")
        return resolved
    if collection_name:
        col = bpy.data.collections.get(collection_name)
        if col is None:
            raise ValueError(f"Collection not found: {collection_name}")
        scene_objs = set(scene.objects)
        return [
            o for o in col.all_objects
            if o in scene_objs and o.type == "MESH" and o.data is not None and not is_internal_sync_object(o)
        ]
    return [
        o for o in scene.objects
        if o.type == "MESH" and o.data is not None and not is_internal_sync_object(o)
    ]


def world_vertices_np(obj) -> np.ndarray:
    """Return ``(N, 3)`` float64 world-space vertices for ``obj``."""
    me = obj.data
    nv = len(me.vertices)
    if nv == 0:
        return np.zeros((0, 3), dtype=np.float64)
    co = np.empty(nv * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    pts = co.reshape((nv, 3)).astype(np.float64)
    mw = np.array(obj.matrix_world, dtype=np.float64)
    return pts @ mw[:3, :3].T + mw[:3, 3]


def local_vertices_np(obj) -> np.ndarray:
    """Return ``(N, 3)`` float64 local-space vertices for ``obj``."""
    me = obj.data
    nv = len(me.vertices)
    if nv == 0:
        return np.zeros((0, 3), dtype=np.float64)
    co = np.empty(nv * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    return co.reshape((nv, 3)).astype(np.float64)


def mesh_local_hash(obj, tol_m: float = 0.002) -> str:
    """Order-invariant hash of local vertex coordinates (detects exact mesh identity before transforms)."""
    pts = local_vertices_np(obj)
    if len(pts) == 0:
        return "empty"
    inv_tol = 1.0 / max(1e-5, float(tol_m))
    q = np.round(pts * inv_tol).astype(np.int64)
    idx = np.lexsort((q[:, 2], q[:, 1], q[:, 0]))
    return f"{len(pts)}:" + hashlib.sha256(q[idx].tobytes()).hexdigest()[:20]


def mesh_world_volume(obj) -> float:
    """Approximate unsigned world-space volume via BMesh (0.0 for empty/non-mesh)."""
    me = obj.data
    if me is None or len(me.polygons) == 0:
        return 0.0
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        local_vol = abs(float(bm.calc_volume(signed=True)))
    finally:
        bm.free()
    det = abs(float(obj.matrix_world.to_3x3().determinant()))
    return local_vol * det


def _canonical_rotation_candidates(eigvals: np.ndarray, R: np.ndarray) -> list[np.ndarray]:
    """Generate right-handed orthogonal candidates covering sign flips and equal-eigenvalue swaps."""
    # Start with base column permutations when eigenvalues are nearly degenerate (e.g. square column/cube)
    scale_ref = max(1e-6, float(eigvals.max()) if len(eigvals) else 1.0)
    tol = 1e-4 * scale_ref
    perms = [(0, 1, 2)]
    if abs(eigvals[0] - eigvals[1]) <= tol:
        perms.append((1, 0, 2))
    if abs(eigvals[1] - eigvals[2]) <= tol:
        perms.append((0, 2, 1))
    if abs(eigvals[0] - eigvals[2]) <= tol:
        perms.extend(((2, 0, 1), (1, 2, 0), (2, 1, 0)))

    cands = []
    for p in dict.fromkeys(perms):
        Rp = R[:, list(p)].copy()
        if np.linalg.det(Rp) < 0.0:
            Rp[:, 2] = -Rp[:, 2]
        for s0 in (1.0, -1.0):
            for s1 in (1.0, -1.0):
                s2 = s0 * s1  # preserves det = +1
                cands.append(Rp * np.array([s0, s1, s2], dtype=np.float64))
    return cands


def _align_degenerate_plane(rel: np.ndarray, eigvals_ord: np.ndarray, R: np.ndarray) -> np.ndarray:
    """When two PCA eigenvalues match (e.g. square column cross-section), snap the degenerate 2D basis
    to the minimum-area 2D OBB so rotated square columns always yield identical canonical extents."""
    scale_ref = max(1e-6, float(eigvals_ord.max()) if len(eigvals_ord) else 1.0)
    tol = 1e-3 * scale_ref
    pairs = []
    if abs(eigvals_ord[0] - eigvals_ord[1]) <= tol and abs(eigvals_ord[1] - eigvals_ord[2]) > tol:
        pairs.append((0, 1))
    elif abs(eigvals_ord[1] - eigvals_ord[2]) <= tol and abs(eigvals_ord[0] - eigvals_ord[1]) > tol:
        pairs.append((1, 2))
    if not pairs or len(rel) < 3:
        return R
    i0, i1 = pairs[0]
    u0, u1 = R[:, i0], R[:, i1]
    p2 = np.column_stack((rel @ u0, rel @ u1))
    # 2D monotone-chain convex hull (exact, deterministic, O(N log N))
    pts_u = np.unique(np.round(p2, 6), axis=0)
    if len(pts_u) < 3:
        return R
    pts_u = pts_u[np.lexsort((pts_u[:, 1], pts_u[:, 0]))]
    def _cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for pt in pts_u:
        while len(lower) >= 2 and _cross(lower[-2], lower[-1], pt) <= 1e-12:
            lower.pop()
        lower.append(pt)
    for pt in reversed(pts_u):
        while len(upper) >= 2 and _cross(upper[-2], upper[-1], pt) <= 1e-12:
            upper.pop()
        upper.append(pt)
    hull = np.array(lower[:-1] + upper[:-1], dtype=np.float64)
    if len(hull) < 3:
        return R
    best_area = float("inf")
    best_theta = 0.0
    for k in range(len(hull)):
        e = hull[(k + 1) % len(hull)] - hull[k]
        elen = float(math.hypot(e[0], e[1]))
        if elen <= 1e-9:
            continue
        th = math.atan2(e[1], e[0])
        c_t, s_t = math.cos(th), math.sin(th)
        rx = p2[:, 0] * c_t + p2[:, 1] * s_t
        ry = -p2[:, 0] * s_t + p2[:, 1] * c_t
        area = float((rx.max() - rx.min()) * (ry.max() - ry.min()))
        if area < best_area - 1e-9:
            best_area = area
            best_theta = th
    c_t, s_t = math.cos(best_theta), math.sin(best_theta)
    R_out = R.copy()
    R_out[:, i0] = u0 * c_t + u1 * s_t
    R_out[:, i1] = -u0 * s_t + u1 * c_t
    if np.linalg.det(R_out) < 0.0:
        R_out[:, i1] = -R_out[:, i1]
    return R_out


def canonical_shape_frame(pts_w: np.ndarray, tol_m: float = 0.005):
    """Compute transform-invariant canonical PCA/OBB frame ``(centroid, R_3x3, extents, shape_hash)``."""
    if len(pts_w) == 0:
        return np.zeros(3), np.eye(3), np.zeros(3), "empty"
    c = pts_w.mean(axis=0)
    rel = pts_w - c
    cov = (rel.T @ rel) / max(1, len(rel))
    eigvals, eigvecs = np.linalg.eigh(cov)
    # Descending eigenvalue order => column 0 is longest axis, column 2 is thinnest axis
    order = np.argsort(-eigvals)
    eigvals_ord = eigvals[order]
    R = eigvecs[:, order].copy()
    if np.linalg.det(R) < 0.0:
        R[:, 2] = -R[:, 2]
    R = _align_degenerate_plane(rel, eigvals_ord, R)

    # Test right-handed sign flips (+ degenerate axis permutations) and pick lexicographically canonical
    # cloud; tie-break symmetric shapes deterministically toward world +X/+Y/+Z (maximum trace(Rc)).
    inv_tol = 1.0 / max(1e-5, float(tol_m))
    best_key = None
    best_tie = None
    best_R = R
    best_ext = np.zeros(3)
    for Rc in _canonical_rotation_candidates(eigvals_ord, R):
        loc = rel @ Rc
        q = np.round(loc * inv_tol).astype(np.int64)
        idx = np.lexsort((q[:, 2], q[:, 1], q[:, 0]))
        h_bytes = q[idx].tobytes()
        # Higher trace(Rc) => closer to world identity; negative so smaller tuple wins
        tie = (-round(float(np.trace(Rc)), 6), tuple(-round(float(v), 5) for v in Rc.ravel()))
        if best_key is None or h_bytes < best_key or (h_bytes == best_key and tie < best_tie):
            best_key = h_bytes
            best_tie = tie
            best_R = Rc
            best_ext = loc.max(axis=0) - loc.min(axis=0)

    ext_q = tuple(round(float(x), 3) for x in best_ext)
    h = hashlib.sha256(best_key).hexdigest()[:20]
    return c, best_R, np.array(ext_q, dtype=np.float64), f"{len(pts_w)}:{ext_q[0]:.3f}x{ext_q[1]:.3f}x{ext_q[2]:.3f}:{h}"


def _object_world_aabb(obj):
    if not obj.bound_box:
        t = obj.matrix_world.translation
        return (t.x, t.y, t.z), (t.x, t.y, t.z)
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    mn = (min(v.x for v in corners), min(v.y for v in corners), min(v.z for v in corners))
    mx = (max(v.x for v in corners), max(v.y for v in corners), max(v.z for v in corners))
    return mn, mx


def _object_world_center(obj) -> Vector:
    if not obj.bound_box:
        return obj.matrix_world.translation.copy()
    return sum((obj.matrix_world @ Vector(c) for c in obj.bound_box), Vector()) / 8.0


def _aabb_overlap(a_mn, a_mx, b_mn, b_mx, pad=0.002):
    return (
        a_mn[0] - pad <= b_mx[0] and a_mx[0] + pad >= b_mn[0]
        and a_mn[1] - pad <= b_mx[1] and a_mx[1] + pad >= b_mn[1]
        and a_mn[2] - pad <= b_mx[2] and a_mx[2] + pad >= b_mn[2]
    )


def _extract_world_face_planes(obj, max_faces=4000):
    """Return ``[(normal_v, plane_d, center_v, area, radius)]`` for planar face overlap detection."""
    me = obj.data
    if len(me.polygons) == 0 or len(me.polygons) > max_faces:
        return []
    mw = obj.matrix_world
    nmat = mw.to_3x3().inverted_safe().transposed()
    out = []
    for p in me.polygons:
        if p.area <= 1e-8:
            continue
        n = nmat @ p.normal
        if n.length <= 1e-8:
            continue
        n.normalize()
        c = mw @ p.center
        d = n.dot(c)
        r = math.sqrt(max(1e-8, p.area / math.pi))
        out.append((n, d, c, float(p.area), r))
    return out


def detect_zfighting_pairs(objs, *, plane_tol_m=0.001, angle_tol_deg=1.0):
    """Detect coplanar overlapping face pairs across touching objects (e.g. Revit wall/slab overlaps)."""
    cos_min = math.cos(math.radians(float(angle_tol_deg)))
    aabbs = [_object_world_aabb(o) for o in objs]
    planes_cache = {}
    pairs = []
    n_objs = len(objs)
    for i in range(n_objs):
        for j in range(i + 1, n_objs):
            if not _aabb_overlap(aabbs[i][0], aabbs[i][1], aabbs[j][0], aabbs[j][1], pad=plane_tol_m * 2.0):
                continue
            pi = planes_cache.setdefault(i, _extract_world_face_planes(objs[i]))
            pj = planes_cache.setdefault(j, _extract_world_face_planes(objs[j]))
            if not pi or not pj:
                continue
            hits = 0
            avg_normal = Vector((0.0, 0.0, 0.0))
            distinct_axes: list[Vector] = []
            for ni, di, ci, _ai, ri in pi:
                for nj, dj, cj, _aj, rj in pj:
                    dot = ni.dot(nj)
                    if abs(dot) < cos_min:
                        continue
                    signed_dj = dj if dot >= 0.0 else -dj
                    if abs(di - signed_dj) > plane_tol_m:
                        continue
                    diff = cj - ci
                    perp = diff - ni * diff.dot(ni)
                    if perp.length < (ri + rj) * 0.92:
                        hits += 1
                        avg_normal += nj
                        u = nj.normalized()
                        # Canonicalize sign deterministically (positive largest-abs component)
                        max_c = max((abs(u.x), u.x), (abs(u.y), u.y), (abs(u.z), u.z), key=lambda t: t[0])[1]
                        if max_c < 0.0:
                            u = -u
                        if len(distinct_axes) < 3 and all(abs(u.dot(prev)) < 0.7 for prev in distinct_axes):
                            distinct_axes.append(u)
            if hits > 0:
                if avg_normal.length > 1e-6:
                    avg_normal.normalize()
                else:
                    avg_normal = distinct_axes[0] if distinct_axes else Vector((0.0, 0.0, 1.0))
                pairs.append({
                    "object_a": objs[i].name,
                    "object_b": objs[j].name,
                    "coplanar_face_hits": hits,
                    "offset_normal": [round(avg_normal.x, 4), round(avg_normal.y, 4), round(avg_normal.z, 4)],
                    "offset_axes": [[round(u.x, 4), round(u.y, 4), round(u.z, 4)] for u in distinct_axes],
                })
    return pairs


def diagnose_cad_bim(scene, targets) -> dict:
    """Comprehensive architectural CAD/BIM quality diagnosis returning structured remediation steps."""
    tri_soup = []
    baked_origins = []
    missing_uv = []
    non_manifold = []
    no_bevel = []
    shape_groups: dict[str, list[str]] = {}
    total_polys = 0
    total_tris = 0

    for obj in targets:
        me = obj.data
        np_cnt = len(me.polygons)
        if np_cnt == 0:
            continue
        lt = np.empty(np_cnt, dtype=np.int32)
        me.polygons.foreach_get("loop_total", lt)
        t_cnt = int((lt == 3).sum())
        total_polys += np_cnt
        total_tris += t_cnt
        tri_ratio = t_cnt / float(max(1, np_cnt))
        if np_cnt >= 12 and tri_ratio >= 0.75:
            tri_soup.append({"object": obj.name, "polys": np_cnt, "tri_ratio": round(tri_ratio, 3)})

        if not me.uv_layers:
            missing_uv.append(obj.name)

        loc = obj.matrix_world.translation
        if loc.length < 1e-4 and obj.bound_box:
            bb_c = sum((Vector(c) for c in obj.bound_box), Vector()) / 8.0
            if bb_c.length > 0.5:
                baked_origins.append(obj.name)

        if not any(m.type == "BEVEL" for m in obj.modifiers):
            no_bevel.append(obj.name)

        if len(me.vertices) <= 50000:
            bm = bmesh.new()
            try:
                bm.from_mesh(me)
                nm_edges = sum(1 for e in bm.edges if not e.is_manifold)
            finally:
                bm.free()
            if nm_edges > 0:
                non_manifold.append({"object": obj.name, "non_manifold_edges": nm_edges})

        if len(me.vertices) <= 20000:
            pts_w = world_vertices_np(obj)
            _c, _r, _ext, sh = canonical_shape_frame(pts_w, tol_m=0.005)
            fam = str(obj.get("angelo_bim_family_type") or "")
            gkey = f"{fam}|{sh}" if fam else sh
            shape_groups.setdefault(gkey, []).append(obj.name)

    uninstanced_groups = []
    for _gk, names in shape_groups.items():
        if len(names) >= 2:
            unique_meshes = {scene.objects[n].data.as_pointer() for n in names if n in scene.objects}
            if len(unique_meshes) > 1:
                uninstanced_groups.append({"count": len(names), "unique_meshes": len(unique_meshes), "sample": names[:5]})

    zfight_truncated = len(targets) > _ZFIGHT_SCAN_LIMIT
    zfight = detect_zfighting_pairs(targets[:_ZFIGHT_SCAN_LIMIT])
    steps = []
    if tri_soup or baked_origins or non_manifold:
        steps.append({"op": "CLEAN_PLANAR", "reason": f"{len(tri_soup)} tri-soup, {len(baked_origins)} baked-origin, {len(non_manifold)} non-manifold mesh(es)"})
    if uninstanced_groups:
        steps.append({"op": "AUTO_INSTANCE", "reason": f"{len(uninstanced_groups)} repeated uninstanced family group(s)"})
    if zfight:
        steps.append({"op": "RESOLVE_ZFIGHTING", "reason": f"{len(zfight)} coplanar overlapping object pair(s)"})
    if missing_uv:
        steps.append({"op": "METRIC_UV", "reason": f"{len(missing_uv)} mesh(es) missing architectural UVs"})

    return {
        "object_count": len(targets),
        "total_polygons": total_polys,
        "tri_ratio": round(total_tris / float(max(1, total_polys)), 3),
        "tri_soup_count": len(tri_soup),
        "tri_soup_sample": tri_soup[:12],
        "baked_origin_count": len(baked_origins),
        "missing_uv_count": len(missing_uv),
        "non_manifold_count": len(non_manifold),
        "unbeveled_count": len(no_bevel),
        "uninstanced_family_groups": uninstanced_groups[:12],
        "zfighting_pairs": zfight[:16],
        "zfighting_scan_truncated": zfight_truncated,
        "zfighting_scanned_objects": min(len(targets), _ZFIGHT_SCAN_LIMIT),
        "has_sync_baseline": "angelo_bim_sync_v1" in scene,
        "recommended_plan": steps,
    }


def clean_planar_cad(scene, targets, *, angle_deg=1.5, weld_dist_m=1e-4, rebase_origins=True, add_arch_bevel=True, bevel_width_m=0.003, dry_run=True) -> dict:
    """Planar-preserving CAD untriangulation, vertex weld, duplicate-face cull, origin rebase & architectural bevel."""
    angle_rad = math.radians(float(angle_deg))
    polys_before = 0
    polys_after = 0
    rebased = 0
    beveled = 0
    changed = []
    seen_meshes = set()

    for obj in targets:
        me = obj.data
        polys_before += len(me.polygons)
        if dry_run:
            polys_after += len(me.polygons)
            continue

        m_ptr = me.as_pointer()
        if m_ptr not in seen_meshes:
            seen_meshes.add(m_ptr)
            bm = bmesh.new()
            try:
                bm.from_mesh(me)
                bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=float(weld_dist_m))
                # Deduplicate faces by BMVert object identity (never stale v.index)
                seen_f = set()
                dup_faces = []
                for f in bm.faces:
                    key = frozenset(f.verts)
                    if key in seen_f:
                        dup_faces.append(f)
                    else:
                        seen_f.add(key)
                if dup_faces:
                    bmesh.ops.delete(bm, geom=dup_faces, context="FACES_ONLY")
                bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=1e-6)
                loose_v = [v for v in bm.verts if not v.link_edges]
                if loose_v:
                    bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
                bmesh.ops.dissolve_limit(
                    bm, angle_limit=angle_rad, use_dissolve_boundaries=False,
                    verts=list(bm.verts), edges=list(bm.edges),
                    delimit={"MATERIAL", "SHARP", "SEAM", "UV"},
                )
                bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
                # Enable smooth face shading + sharp edges (>30 deg) so WEIGHTED_NORMAL works cleanly
                for f in bm.faces:
                    f.smooth = True
                sharp_rad = math.radians(30.0)
                for e in bm.edges:
                    if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= sharp_rad:
                        e.smooth = False
                bm.to_mesh(me)
            finally:
                bm.free()
            me.update()

            if rebase_origins and me.users == 1 and obj.matrix_world.translation.length < 1e-4 and obj.bound_box:
                bb = [Vector(c) for c in obj.bound_box]
                cx = 0.5 * (min(v.x for v in bb) + max(v.x for v in bb))
                cy = 0.5 * (min(v.y for v in bb) + max(v.y for v in bb))
                cz = min(v.z for v in bb)
                shift = Vector((cx, cy, cz))
                if shift.length > 0.1:
                    me.transform(Matrix.Translation(-shift))
                    obj.matrix_world = obj.matrix_world @ Matrix.Translation(shift)
                    rebased += 1

        if add_arch_bevel and not any(m.type == "BEVEL" for m in obj.modifiers):
            bm_mod = obj.modifiers.new("Angelo_ArchBevel", "BEVEL")
            bm_mod.limit_method = "ANGLE"
            bm_mod.angle_limit = math.radians(30.0)
            bm_mod.width = float(bevel_width_m)
            bm_mod.segments = 2
            bm_mod.use_clamp_overlap = True
            if not any(m.type == "WEIGHTED_NORMAL" for m in obj.modifiers):
                wn = obj.modifiers.new("Angelo_WeightedNormal", "WEIGHTED_NORMAL")
                wn.keep_sharp = True
            beveled += 1

        polys_after += len(me.polygons)
        if obj.get("angelo_remodel_state") not in {"REMODELED", "LOCKED"}:
            obj["angelo_remodel_state"] = "CLEANED"
        changed.append(obj.name)

    return {
        "dry_run": dry_run, "objects_processed": len(targets),
        "polygons_before": polys_before, "polygons_after": polys_after,
        "polygons_reduced": max(0, polys_before - polys_after),
        "origins_rebased": rebased, "arch_bevels_added": beveled,
        "changed": changed,
    }


def resolve_zfighting(scene, targets, *, plane_tol_m=0.001, angle_tol_deg=1.0, offset_m=0.0015, dry_run=True) -> dict:
    """Resolve coplanar overlapping z-fighting face pairs across touching objects via deterministic outward micro-offset."""
    truncated = len(targets) > _ZFIGHT_SCAN_LIMIT
    scanned = targets[:_ZFIGHT_SCAN_LIMIT]
    pairs = detect_zfighting_pairs(scanned, plane_tol_m=plane_tol_m, angle_tol_deg=angle_tol_deg)
    shifted = []
    changed = []
    mover_deltas: dict[str, tuple] = {}
    # Walls/floors stay fixed; secondary/overlapping elements accumulate clearance across orthogonal axes
    prio_rank = {"IFCWALL": 0, "IFCWALLSTANDARDCASE": 0, "IFCSLAB": 1, "IFCCOLUMN": 2, "IFCWINDOW": 3, "IFCDOOR": 3}
    for pair in pairs:
        oa = scene.objects.get(pair["object_a"])
        ob = scene.objects.get(pair["object_b"])
        if oa is None or ob is None:
            continue
        ra = prio_rank.get(str(oa.get("angelo_ifc_class") or "").upper(), 5)
        rb = prio_rank.get(str(ob.get("angelo_ifc_class") or "").upper(), 5)
        mover = ob if rb >= ra else oa
        fixed = oa if mover is ob else ob
        sep = _object_world_center(mover) - _object_world_center(fixed)
        raw_axes = pair.get("offset_axes") or [pair["offset_normal"]]
        acc_obj, acc_vs, acc_axes, acc_delta = mover_deltas.get(
            mover.name, (mover, fixed.name, [], Vector((0.0, 0.0, 0.0)))
        )
        for ax in raw_axes[:3]:
            u = Vector(ax)
            if u.length <= 1e-6:
                continue
            u.normalize()
            if any(abs(u.dot(prev_u)) >= 0.7 for prev_u in acc_axes):
                continue
            # Offset AWAY from the fixed object's center along each independent coplanar axis
            if sep.dot(u) < -1e-6:
                u = -u
            acc_axes.append(u)
            acc_delta += u * float(offset_m)
        mover_deltas[mover.name] = (acc_obj, acc_vs, acc_axes, acc_delta)

    for mover_name, (mover, fixed_name, _axes, delta) in mover_deltas.items():
        if delta.length <= 1e-9:
            delta = Vector((0.0, 0.0, float(offset_m)))
        shifted.append({"object": mover_name, "vs": fixed_name, "delta_m": [round(delta.x, 6), round(delta.y, 6), round(delta.z, 6)]})
        if not dry_run:
            mover.matrix_world = Matrix.Translation(delta) @ mover.matrix_world
            changed.append(mover_name)
    out = {
        "dry_run": dry_run, "zfighting_pairs_detected": len(pairs),
        "objects_resolved": len(shifted), "resolutions": shifted[:24], "changed": changed,
        "truncated": truncated, "scanned_objects": len(scanned), "total_objects": len(targets),
    }
    if float(offset_m) <= float(plane_tol_m):
        out["warning"] = f"offset_m ({offset_m}) <= plane_tol_m ({plane_tol_m}); re-diagnose may still flag pairs."
    return out


def auto_instance_families(scene, targets, *, shape_tol_m=0.005, dry_run=True) -> dict:
    """Transform-invariant repeated-family instancer: matches baked-world Revit/IFC/CAD parts into shared masters."""
    groups: dict[str, list[tuple]] = {}
    for obj in targets:
        if obj.data.library is not None or len(obj.data.vertices) == 0 or len(obj.data.vertices) > 50000:
            continue
        pts_w = world_vertices_np(obj)
        c, R, ext, sh = canonical_shape_frame(pts_w, tol_m=shape_tol_m)
        fam = str(obj.get("angelo_bim_family_type") or "")
        mats = "|".join(m.name if m else "" for m in obj.data.materials)
        gkey = f"{fam}|{sh}|{mats}"
        groups.setdefault(gkey, []).append((obj, c, R, ext))

    instanced_groups = []
    total_linked = 0
    changed = []
    for _gk, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(items) < 2:
            continue
        # Skip groups whose members already all share the exact same mesh datablock
        if len({it[0].data.as_pointer() for it in items}) <= 1:
            continue
        master_obj, c0, R0, _ext0 = items[0]
        master_mesh = master_obj.data
        instanced_groups.append({
            "master": master_obj.name, "master_mesh": master_mesh.name,
            "instance_count": len(items), "members": [it[0].name for it in items[:8]],
        })
        if not dry_run:
            M0 = Matrix((
                (R0[0, 0], R0[0, 1], R0[0, 2], c0[0]),
                (R0[1, 0], R0[1, 1], R0[1, 2], c0[1]),
                (R0[2, 0], R0[2, 1], R0[2, 2], c0[2]),
                (0.0, 0.0, 0.0, 1.0),
            ))
            delta_mesh = M0.inverted_safe() @ master_obj.matrix_world
            if master_mesh.users > 1:
                master_mesh = master_mesh.copy()
                master_obj.data = master_mesh
            master_mesh.transform(delta_mesh)
            master_mesh.update()
            master_obj.matrix_world = M0
            changed.append(master_obj.name)

            for dup_obj, ci, Ri, _exti in items[1:]:
                Mi = Matrix((
                    (Ri[0, 0], Ri[0, 1], Ri[0, 2], ci[0]),
                    (Ri[1, 0], Ri[1, 1], Ri[1, 2], ci[1]),
                    (Ri[2, 0], Ri[2, 1], Ri[2, 2], ci[2]),
                    (0.0, 0.0, 0.0, 1.0),
                ))
                old_me = dup_obj.data
                dup_obj.data = master_mesh
                dup_obj.matrix_world = Mi
                if old_me is not master_mesh and old_me.users == 0:
                    bpy.data.meshes.remove(old_me)
                changed.append(dup_obj.name)
                total_linked += 1
        else:
            total_linked += len(items) - 1

    return {
        "dry_run": dry_run, "family_groups": len(instanced_groups),
        "instances_linked": total_linked, "groups": instanced_groups[:16], "changed": changed,
    }


def apply_metric_arch_uv(scene, targets, *, tile_size_m=1.0, uv_layer="UVMap", dry_run=True) -> dict:
    """Gravity- and wall-plane-aligned real-world metric architectural UV projection (1 UV unit = tile_size_m)."""
    inv_tile = 1.0 / max(0.01, float(tile_size_m))
    changed = []
    seen = set()
    world_up = Vector((0.0, 0.0, 1.0))
    for obj in targets:
        me = obj.data
        m_ptr = me.as_pointer()
        if m_ptr in seen:
            continue
        seen.add(m_ptr)
        if dry_run:
            changed.append(obj.name)
            continue
        mw = obj.matrix_world
        nmat = mw.to_3x3().inverted_safe().transposed()
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            uv = bm.loops.layers.uv.get(uv_layer) or bm.loops.layers.uv.new(uv_layer)
            for f in bm.faces:
                wn = nmat @ f.normal
                if wn.length > 1e-8:
                    wn.normalize()
                else:
                    wn = world_up.copy()
                if abs(wn.z) >= 0.7071:
                    # Horizontal floor/ceiling/flat roof: unstretched world X/Y
                    for loop in f.loops:
                        wp = mw @ loop.vert.co
                        loop[uv].uv = (wp.x * inv_tile, wp.y * inv_tile)
                else:
                    # True face-tangent horizontal & up-slope projection (handles 45 deg / angled walls unstretched!)
                    t = world_up.cross(wn)
                    if t.length <= 1e-6:
                        t = Vector((1.0, 0.0, 0.0))
                    else:
                        t.normalize()
                    b = wn.cross(t)
                    if b.length <= 1e-6:
                        b = world_up.copy()
                    else:
                        b.normalize()
                    for loop in f.loops:
                        wp = mw @ loop.vert.co
                        loop[uv].uv = (wp.dot(t) * inv_tile, wp.dot(b) * inv_tile)
            bm.to_mesh(me)
        finally:
            bm.free()
        me.update()
        changed.append(obj.name)
    return {"dry_run": dry_run, "tile_size_m": float(tile_size_m), "uv_layer": uv_layer, "objects_uv_mapped": len(changed), "changed": changed}
