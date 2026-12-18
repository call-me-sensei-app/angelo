# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast vectorized flipped-face and inward-shell winding analysis for engine preflight.

Pure NumPy core (``analyze_triangles``) plus Blender mesh reader (``inspect_mesh``,
``inspect_object``, ``find_bad_polygons``). Detects two classes of winding defects:
- Inconsistent winding across shared manifold edges (works on closed and open shells).
- Closed shells wound inward (negative local signed volume), excluding legitimate
  interior cavities nested inside an enclosing outer closed shell of the same mesh.
"""

from collections import deque

import numpy as np

from . import mesh_buffers

# Bounded per-mesh cost so preflight stays fast on massive sculpts; meshes above
# this limit return an explicit skipped record rather than silently passing.
MAX_WINDING_TRIANGLES = 500_000
_MAX_CAVITY_TRI_WORK = 2_000_000

# Three mutually skew unit ray directions for majority-vote Jordan parity tests.
_PARITY_DIRS = np.array([
    [0.3713906763541037, 0.5570860145311556, 0.7427813527082074],
    [-0.6172133998483676, 0.7715167498104595, 0.1543033499620919],
    [0.2672612419124244, -0.5345224838248488, 0.8017837257372732],
], dtype=np.float64)


def _connected_components(n_tris, t0, t1):
    """Vectorized Shiloach-Vishkin connected components guaranteed to converge."""
    parent = np.arange(n_tris, dtype=np.int32)
    if len(t0) == 0:
        return parent
    while True:
        pa = parent[t0]
        pb = parent[t1]
        diff = pa != pb
        if not np.any(diff):
            break
        lo = np.minimum(pa[diff], pb[diff])
        hi = np.maximum(pa[diff], pb[diff])
        np.minimum.at(parent, hi, lo)
        parent = parent[parent]
        parent = parent[parent]
    while True:
        nxt = parent[parent]
        if np.array_equal(nxt, parent):
            break
        parent = nxt
    return parent


def _signed_volumes(positions, tris, comp_ids, n_comps):
    """Per-component signed volume, rebased per component for float64 precision far from origin."""
    first_tri = np.full(n_comps, -1, dtype=np.int32)
    first_tri[comp_ids] = np.arange(len(tris), dtype=np.int32)
    origins = positions[tris[first_tri, 0]].astype(np.float64)
    tri_origins = origins[comp_ids]
    p0 = positions[tris[:, 0]].astype(np.float64) - tri_origins
    p1 = positions[tris[:, 1]].astype(np.float64) - tri_origins
    p2 = positions[tris[:, 2]].astype(np.float64) - tri_origins
    tri_vols = np.einsum("ij,ij->i", p0, np.cross(p1, p2)) / 6.0
    return np.bincount(comp_ids, weights=tri_vols, minlength=n_comps), tri_vols


def _ray_hits_count(origin, ray_dir, v0, e1, e2):
    """Count intersections of ray ``origin + t * ray_dir`` (t > 0) with triangles (Möller-Trumbore)."""
    h = np.cross(ray_dir, e2)
    a = np.einsum("ij,ij->i", e1, h)
    valid = np.abs(a) > 1e-12
    if not np.any(valid):
        return 0
    v0_v, e1_v, e2_v, h_v, a_v = v0[valid], e1[valid], e2[valid], h[valid], a[valid]
    f = 1.0 / a_v
    s = origin - v0_v
    u = f * np.einsum("ij,ij->i", s, h_v)
    mask = (u >= 0.0) & (u <= 1.0)
    if not np.any(mask):
        return 0
    e1_m, e2_m, f_m, s_m, u_m = e1_v[mask], e2_v[mask], f[mask], s[mask], u[mask]
    q = np.cross(s_m, e1_m)
    v = f_m * np.einsum("ij,j->i", q, ray_dir)
    mask2 = (v >= 0.0) & (u_m + v <= 1.0)
    if not np.any(mask2):
        return 0
    t = f_m[mask2] * np.einsum("ij,ij->i", e2_m[mask2], q[mask2])
    return int(np.count_nonzero(t > 1e-9))


def _point_inside_shell(point, v0, e1, e2):
    """3-ray majority-vote Jordan parity test (orientation-independent)."""
    odd_votes = 0
    for ray_dir in _PARITY_DIRS:
        if (_ray_hits_count(point, ray_dir, v0, e1, e2) & 1) == 1:
            odd_votes += 1
            if odd_votes >= 2:
                return True
    return False


def _probe_points(positions, comp_tris):
    """Pick up to 3 deterministic, triangle-order-independent surface probe points."""
    p0 = positions[comp_tris[:, 0]]
    p1 = positions[comp_tris[:, 1]]
    p2 = positions[comp_tris[:, 2]]
    centroids = (p0 + p1 + p2) / 3.0
    areas2 = np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    # Lexicographic sort on coordinates for order-independent min/max picks.
    lex = np.lexsort((centroids[:, 2], centroids[:, 1], centroids[:, 0]))
    picks = [int(lex[0]), int(lex[-1])]
    area_lex = np.lexsort((centroids[:, 2], centroids[:, 1], centroids[:, 0], areas2))
    best_area = int(area_lex[-1])
    if best_area not in picks:
        picks.append(best_area)
    return [centroids[idx] for idx in picks]


def _is_interior_cavity(comp_idx, probes, valid_closed, comp_lo, comp_hi, comp_diag,
                        positions, sorted_tris, comp_starts, comp_ends, shell_cache, budget):
    """True when all probe points of ``comp_idx`` lie inside an odd number of enclosing closed shells."""
    lo_c = comp_lo[comp_idx]
    hi_c = comp_hi[comp_idx]
    diag_c = float(comp_diag[comp_idx])
    enclosing = 0
    for other in valid_closed:
        if other == comp_idx:
            continue
        diag_o = float(comp_diag[other])
        tol = 1e-6 * max(diag_o, 1e-6)
        if diag_o + tol < diag_c:
            continue
        lo_o, hi_o = comp_lo[other], comp_hi[other]
        # Strict AABB containment rejects intersecting or disjoint shells immediately.
        if (lo_c[0] < lo_o[0] - tol or hi_c[0] > hi_o[0] + tol or
                lo_c[1] < lo_o[1] - tol or hi_c[1] > hi_o[1] + tol or
                lo_c[2] < lo_o[2] - tol or hi_c[2] > hi_o[2] + tol):
            continue
        n_other = int(comp_ends[other] - comp_starts[other])
        cost = n_other * len(probes) * 3
        if budget[0] + cost > _MAX_CAVITY_TRI_WORK:
            continue
        budget[0] += cost
        cached = shell_cache.get(other)
        if cached is None:
            o_tris = sorted_tris[comp_starts[other]:comp_ends[other]]
            v0 = positions[o_tris[:, 0]]
            e1 = positions[o_tris[:, 1]] - v0
            e2 = positions[o_tris[:, 2]] - v0
            cached = shell_cache[other] = (v0, e1, e2)
        v0, e1, e2 = cached
        if all(_point_inside_shell(pt, v0, e1, e2) for pt in probes):
            enclosing += 1
    return (enclosing & 1) == 1


def _bicolor_component(members, t0, t1, inc_mask, tri_vols):
    """BFS 2-coloring of an inconsistent component -> (c0, c1, non_orientable, oriented_vol, seam_tris)."""
    adj = {int(t): [] for t in members.tolist()}
    for a, b, inc in zip(t0.tolist(), t1.tolist(), inc_mask.tolist()):
        adj[a].append((b, inc))
        adj[b].append((a, inc))
    parity = {}
    non_orientable = False
    for start in adj:
        if start in parity:
            continue
        parity[start] = 0
        queue = deque([start])
        while queue:
            cur = queue.popleft()
            p_cur = parity[cur]
            for nxt, inc in adj[cur]:
                wanted = p_cur ^ (1 if inc else 0)
                if nxt not in parity:
                    parity[nxt] = wanted
                    queue.append(nxt)
                elif parity[nxt] != wanted:
                    non_orientable = True
    if non_orientable:
        seam_tris = set()
        for a, b, inc in zip(t0.tolist(), t1.tolist(), inc_mask.tolist()):
            if inc:
                seam_tris.add(a)
                seam_tris.add(b)
        return [], [], True, 0.0, sorted(seam_tris)
    c0 = [t for t, p in parity.items() if p == 0]
    c1 = [t for t, p in parity.items() if p == 1]
    oriented_vol = float(np.sum(tri_vols[c0]) - np.sum(tri_vols[c1]))
    return c0, c1, False, oriented_vol, []


def _edge_adjacency(tris, n_verts):
    """Build sorted undirected edge runs and manifold triangle-pair arrays."""
    n_tris = len(tris)
    e_a, e_b = tris[:, [0, 1, 2]].reshape(-1), tris[:, [1, 2, 0]].reshape(-1)
    tri_idx = np.repeat(np.arange(n_tris, dtype=np.int32), 3)
    keys = np.minimum(e_a, e_b).astype(np.int64) * int(n_verts) + np.maximum(e_a, e_b).astype(np.int64)
    order = np.argsort(keys, kind="mergesort")
    s_keys, s_tris, s_fwd = keys[order], tri_idx[order], (e_a < e_b)[order]
    change = np.empty(len(s_keys) + 1, dtype=bool)
    change[0] = change[-1] = True
    change[1:-1] = s_keys[1:] != s_keys[:-1]
    starts, ends = np.flatnonzero(change[:-1]), np.flatnonzero(change[1:]) + 1
    return s_keys, s_tris, s_fwd, starts, ends, ends - starts


def _maybe_weld_split_vertices(positions, tris):
    """Weld exact float32-coincident vertices (flat-shaded / Edge-Split glTF crates) for adjacency."""
    pts32 = np.ascontiguousarray(positions.astype(np.float32) + np.float32(0.0))
    view = pts32.view(np.dtype((np.void, pts32.dtype.itemsize * 3))).ravel()
    unique_v, inv = np.unique(view, return_inverse=True)
    if len(unique_v) >= len(positions):
        return tris, len(positions)
    return inv[tris].astype(np.int32), len(unique_v)


def _open_components(n_comps, comp_ids, s_keys, s_tris, starts, counts, non_manifold_edges):
    """Mark components open if any incident edge does not appear exactly twice INSIDE the component."""
    comp_open = np.zeros(n_comps, dtype=bool)
    boundary_runs = starts[counts == 1]
    if len(boundary_runs):
        comp_open[comp_ids[s_tris[boundary_runs]]] = True
    if non_manifold_edges:
        nm_mask = np.repeat(counts > 2, counts)
        nm_keys, nm_comps = s_keys[nm_mask], comp_ids[s_tris[nm_mask]].astype(np.int64)
        nm_order = np.lexsort((nm_comps, nm_keys))
        sk, sc = nm_keys[nm_order], nm_comps[nm_order]
        chg = np.empty(len(sk) + 1, dtype=bool)
        chg[0] = chg[-1] = True
        chg[1:-1] = (sk[1:] != sk[:-1]) | (sc[1:] != sc[:-1])
        r_starts = np.flatnonzero(chg[:-1])
        bad_nm = r_starts[(np.flatnonzero(chg[1:]) + 1 - r_starts) != 2]
        if len(bad_nm):
            comp_open[sc[bad_nm]] = True
    return comp_open


def analyze_triangles(positions, tris, poly_indices=None, *, return_bad_polys=False):
    """Analyze triangle winding; returns dict of defects, skipped record, or None when clean.

    ``positions``: (V, 3) float array. ``tris``: (T, 3) int32 vertex indices.
    ``poly_indices``: optional (T,) int32 polygon index per triangle so counts report true polygons.
    """
    positions = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(tris, dtype=np.int32)
    if len(tris) == 0 or len(positions) == 0:
        return None
    if len(tris) > MAX_WINDING_TRIANGLES:
        return {"skipped": True, "skip_reason": "triangle_limit",
                "triangles": int(len(tris)), "limit": MAX_WINDING_TRIANGLES}
    poly_indices = np.arange(len(tris), dtype=np.int32) if poly_indices is None else np.asarray(poly_indices, dtype=np.int32)
    valid = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 2] != tris[:, 0])
    if not np.any(valid):
        return None
    tris, poly_indices = tris[valid], poly_indices[valid]
    flat_pts = positions[tris.reshape(-1)]
    diag = float(np.linalg.norm(np.max(flat_pts, axis=0) - np.min(flat_pts, axis=0)))
    if not np.isfinite(diag) or diag <= 0.0:
        return None
    p0 = positions[tris[:, 0]]
    nonzero = np.linalg.norm(np.cross(positions[tris[:, 1]] - p0, positions[tris[:, 2]] - p0), axis=1) > 1e-16 * diag * diag
    if not np.any(nonzero):
        return None
    tris, poly_indices = tris[nonzero], poly_indices[nonzero]
    n_tris, n_verts = len(tris), len(positions)

    # First check raw vertex adjacency; if split vertices leave open seams, weld exact float32 duplicates.
    s_keys, s_tris, s_fwd, starts, ends, counts = _edge_adjacency(tris, n_verts)
    if np.any(counts == 1):
        welded_tris, n_unique = _maybe_weld_split_vertices(positions, tris)
        if n_unique < n_verts and np.all((welded_tris[:, 0] != welded_tris[:, 1]) &
                                         (welded_tris[:, 1] != welded_tris[:, 2]) &
                                         (welded_tris[:, 2] != welded_tris[:, 0])):
            s_keys, s_tris, s_fwd, starts, ends, counts = _edge_adjacency(welded_tris, n_unique)

    manifold_runs = starts[counts == 2]
    t0, t1 = s_tris[manifold_runs], s_tris[manifold_runs + 1]
    inc_edge = s_fwd[manifold_runs] == s_fwd[manifold_runs + 1]
    non_manifold_edges = int(np.count_nonzero(counts > 2))
    unique_roots, comp_ids = np.unique(_connected_components(n_tris, t0, t1), return_inverse=True)
    n_comps = len(unique_roots)
    comp_open = _open_components(n_comps, comp_ids, s_keys, s_tris, starts, counts, non_manifold_edges)

    # O(N) CSR component slices and per-component AABBs + local volume tolerances.
    tri_order = np.argsort(comp_ids, kind="mergesort")
    comp_starts = np.searchsorted(comp_ids[tri_order], np.arange(n_comps, dtype=np.int32))
    comp_ends = np.append(comp_starts[1:], n_tris).astype(np.int32)
    comp_counts = comp_ends - comp_starts
    sorted_tris = tris[tri_order]
    tri_pts = positions[sorted_tris]
    comp_lo = np.minimum.reduceat(np.min(tri_pts, axis=1), comp_starts, axis=0)
    comp_hi = np.maximum.reduceat(np.max(tri_pts, axis=1), comp_starts, axis=0)
    comp_diag = np.linalg.norm(comp_hi - comp_lo, axis=1)
    comp_vol_eps = np.maximum(1e-18, 1e-12 * (comp_diag ** 3))
    comp_vols, tri_vols = _signed_volumes(positions, tris, comp_ids, n_comps)

    # Group manifold edges by component in O(E) so per-component lookup is O(1).
    edge_comps = comp_ids[t0]
    inc_comps = sorted(set(edge_comps[inc_edge].tolist())) if np.any(inc_edge) else []
    inc_data = {}
    if inc_comps:
        e_order = np.argsort(edge_comps, kind="mergesort")
        s_ec = edge_comps[e_order]
        e_starts = np.searchsorted(s_ec, np.arange(n_comps, dtype=np.int32))
        e_ends = np.searchsorted(s_ec, np.arange(n_comps, dtype=np.int32), side="right")
        s_t0, s_t1, s_inc = t0[e_order], t1[e_order], inc_edge[e_order]
        for comp in inc_comps:
            es, ee = int(e_starts[comp]), int(e_ends[comp])
            members = tri_order[comp_starts[comp]:comp_ends[comp]]
            inc_data[comp] = _bicolor_component(members, s_t0[es:ee], s_t1[es:ee], s_inc[es:ee], tri_vols)

    # All orientable closed shells (including inconsistent orientable shells!) participate in
    # orientation-independent Jordan cavity containment tests.
    valid_closed = [
        c for c in range(n_comps)
        if not comp_open[c] and comp_counts[c] >= 4 and (
            (not inc_data[c][2] and abs(inc_data[c][3]) > comp_vol_eps[c]) if c in inc_data
            else abs(comp_vols[c]) > comp_vol_eps[c]
        )
    ]
    valid_closed_set = set(valid_closed)
    shell_cache, cavity_budget, cavity_map = {}, [0], {}

    def _check_cavity(comp_idx):
        if comp_idx not in cavity_map:
            if len(valid_closed) <= 1 or comp_idx not in valid_closed_set:
                cavity_map[comp_idx] = False
            else:
                probes = _probe_points(positions, sorted_tris[comp_starts[comp_idx]:comp_ends[comp_idx]])
                cavity_map[comp_idx] = _is_interior_cavity(
                    comp_idx, probes, valid_closed, comp_lo, comp_hi, comp_diag,
                    positions, sorted_tris, comp_starts, comp_ends, shell_cache, cavity_budget)
        return cavity_map[comp_idx]

    bad_flip_tris, bad_inward_tris = [], []
    non_orientable, non_orientable_faces, inward_shells = False, 0, 0
    for comp in inc_comps:
        c0, c1, non_ori, o_vol, seam_tris = inc_data[comp]
        if non_ori:
            non_orientable = True
            seam_polys = np.unique(poly_indices[seam_tris]) if seam_tris else ()
            non_orientable_faces += max(1, len(seam_polys) // 2)
        elif comp in valid_closed_set:
            expected_sign = -1.0 if _check_cavity(comp) else 1.0
            bad_flip_tris.extend(c1 if (o_vol * expected_sign) >= 0.0 else c0)
        else:
            bad_flip_tris.extend(c1 if len(c1) <= len(c0) else c0)

    for c in valid_closed:
        if c not in inc_data and comp_vols[c] < -comp_vol_eps[c] and not _check_cavity(c):
            inward_shells += 1
            bad_inward_tris.extend(tri_order[comp_starts[c]:comp_ends[c]].tolist())

    flipped_polys = np.unique(poly_indices[bad_flip_tris]) if bad_flip_tris else np.empty(0, dtype=np.int32)
    inward_polys = np.unique(poly_indices[bad_inward_tris]) if bad_inward_tris else np.empty(0, dtype=np.int32)
    flipped_faces = int(len(flipped_polys)) + int(non_orientable_faces)
    inward_faces = int(len(inward_polys))
    if flipped_faces == 0 and inward_shells == 0:
        return None
    result = {"flipped_faces": flipped_faces, "inward_shells": int(inward_shells), "inward_faces": inward_faces,
              "non_orientable": bool(non_orientable), "non_manifold_edges": int(non_manifold_edges)}
    if return_bad_polys:
        result["bad_poly_indices"] = np.unique(np.concatenate([flipped_polys, inward_polys])).tolist()
    return result


def _read_mesh_triangles(mesh):
    """Extract (positions, tris, poly_indices, raw_count) from a Blender Mesh datablock."""
    if len(mesh.polygons) > 0 and len(mesh.loop_triangles) == 0:
        mesh.calc_loop_triangles()
    tris = mesh.loop_triangles
    count = len(tris)
    if count == 0:
        return None, None, None, 0
    if count > MAX_WINDING_TRIANGLES:
        return None, None, None, count
    positions = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, positions)
    tri_verts = np.empty(count * 3, dtype=np.int32)
    tris.foreach_get("vertices", tri_verts)
    tri_polys = np.empty(count, dtype=np.int32)
    tris.foreach_get("polygon_index", tri_polys)
    return positions.reshape(-1, 3), tri_verts.reshape(-1, 3), tri_polys, count


def _has_inverted_hull_outline(obj, applies_modifiers):
    """True when an active Solidify modifier intentionally flips normals (anime inverted-hull outline)."""
    if not applies_modifiers:
        return False
    return any(mod.type == "SOLIDIFY" and mod.show_viewport and getattr(mod, "use_flip_normals", False)
               for mod in obj.modifiers)


def _mesh_has_custom_normals(mesh):
    return bool(mesh.has_custom_normals or mesh.attributes.get("custom_normal") is not None)


def _is_double_sided(mesh):
    mats = [m for m in getattr(mesh, "materials", ()) if m is not None]
    return bool(mats) and all(not getattr(m, "use_backface_culling", False) for m in mats)


def _fix_blocker(obj, mesh, editable, applies_modifiers, non_orientable, negative_scale):
    if (obj.library is not None or obj.override_library is not None or
            mesh.library is not None or mesh.override_library is not None):
        return "linked_or_override"
    if mesh.users > 1:
        return "shared_mesh"
    if not editable:
        return "linked_or_override"
    if negative_scale:
        return "negative_scale"
    if _mesh_has_custom_normals(mesh):
        return "custom_normals"
    if applies_modifiers and any(m.show_viewport for m in obj.modifiers):
        return "modifier_generated"
    if non_orientable:
        return "non_orientable"
    return None


def inspect_mesh(obj, target_mesh, applies_modifiers, editable):
    """Analyze an already-evaluated Blender mesh datablock for ``obj``."""
    if obj.type != "MESH" or obj.data is None or target_mesh is None:
        return None
    positions, tris, poly_indices, raw_count = _read_mesh_triangles(target_mesh)
    if raw_count > MAX_WINDING_TRIANGLES:
        return {"skipped": True, "skip_reason": "triangle_limit",
                "triangles": int(raw_count), "limit": MAX_WINDING_TRIANGLES}
    if positions is None:
        return None
    result = analyze_triangles(positions, tris, poly_indices=poly_indices)
    if result is None or result.get("skipped"):
        return result
    if (result["flipped_faces"] == 0 and result["inward_shells"] > 0 and
            _has_inverted_hull_outline(obj, applies_modifiers)):
        return None
    mesh = obj.data
    negative_scale = bool(obj.matrix_world.determinant() < 0.0)
    blocker = _fix_blocker(obj, mesh, editable, applies_modifiers, result["non_orientable"], negative_scale)
    result["fix_safe"] = blocker is None
    result["fix_blocker"] = blocker
    result["negative_scale"] = negative_scale
    result["double_sided"] = _is_double_sided(mesh)
    return result


def inspect_object(obj, depsgraph, applies_modifiers, editable):
    """Return winding defect facts for a MESH object as exported, or None when clean."""
    if obj.type != "MESH" or obj.data is None:
        return None
    evaluated = None
    try:
        if applies_modifiers and obj.modifiers and depsgraph is not None:
            evaluated = obj.evaluated_get(depsgraph)
            try:
                target = evaluated.to_mesh()
            except RuntimeError:
                return None
            if target is None:
                return None
        else:
            target = obj.data
        return inspect_mesh(obj, target, applies_modifiers, editable)
    finally:
        if evaluated is not None:
            evaluated.to_mesh_clear()


def find_bad_polygons(mesh):
    """Return ``(bad_poly_indices, meta)`` on a base Blender Mesh datablock for targeted repair."""
    positions, tris, poly_indices, raw_count = _read_mesh_triangles(mesh)
    if raw_count > MAX_WINDING_TRIANGLES:
        return [], {"skipped": True, "triangles": int(raw_count)}
    if positions is None:
        return [], {}
    res = analyze_triangles(positions, tris, poly_indices=poly_indices, return_bad_polys=True)
    if res is None:
        return [], {}
    return res.get("bad_poly_indices", []), res
