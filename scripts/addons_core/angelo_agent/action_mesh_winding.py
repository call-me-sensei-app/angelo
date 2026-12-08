# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Linear-time, translation-invariant volume and nesting-aware closed-shell winding helpers.

Shared by ``action_parametric_ops`` and ``action_mesh_hygiene_ops`` so hollow
multi-shell solids always keep outer shells outward (+volume) and inner cavities
inward (-volume). Spatial AABB-BVH nesting analysis enforces explicit containment-pair
and triangle-work limits (raising ``RefusalError(code='LIMIT_EXCEEDED')`` on deeply
nested stacks or dense outer shells enclosing many separate cavities, where overlap
work charges the outer shell's triangle count per candidate cavity).
"""

import math

import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .refusal_codes import RefusalError

_AABB_LEAF_SIZE = 8
_OVERLAP_CHUNK = 64
_MAX_NESTING_BVH_CAP = 32768
_MAX_NESTING_TRI_WORK = 1_500_000

# Three mutually skew unit ray directions for majority-vote Jordan parity tests.
_PARITY_DIRS = (
    Vector((0.3713906763541037, 0.5570860145311556, 0.7427813527082074)),
    Vector((-0.6172133998483676, 0.7715167498104595, 0.1543033499620919)),
    Vector((0.2672612419124244, -0.5345224838248488, 0.8017837257372732)),
)


def face_components(bm):
    """Partition ``bm.faces`` into edge-connected components in O(V + E + F) time."""
    visited_faces, visited_edges, components = set(), set(), []
    for seed in bm.faces:
        if seed in visited_faces:
            continue
        comp, stack = [], [seed]
        visited_faces.add(seed)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for edge in cur.edges:
                if edge in visited_edges:
                    continue
                visited_edges.add(edge)
                for neighbor in edge.link_faces:
                    if neighbor not in visited_faces:
                        visited_faces.add(neighbor)
                        stack.append(neighbor)
        components.append(comp)
    return components


def is_closed_component(comp_faces):
    """True when ``comp_faces`` is a closed 2-manifold shell with no boundary or pinch vertices."""
    edges = {e for f in comp_faces for e in f.edges}
    if not edges or any(len(e.link_faces) != 2 for e in edges):
        return False
    return all(v.is_manifold for f in comp_faces for v in f.verts)


def component_volume_and_bounds(comp_faces):
    """Translation-invariant float64 ``math.fsum`` signed volume, AABB, extent and probe point.

    Iterates each face's vertices once (O(corners), never indexed ``face.verts[i]``).
    """
    if not comp_faces:
        zero = (0.0, 0.0, 0.0)
        return 0.0, zero, zero, 0.0, Vector(zero)
    first_vert = next(iter(comp_faces[0].verts))
    ox, oy, oz = float(first_vert.co.x), float(first_vert.co.y), float(first_vert.co.z)
    min_x = max_x = ox
    min_y, max_y, min_z, max_z = oy, oy, oz, oz
    terms, best_area, best_face = [], -1.0, comp_faces[0]

    for face in comp_faces:
        coords = []
        for vert in face.verts:
            x, y, z = float(vert.co.x), float(vert.co.y), float(vert.co.z)
            min_x, max_x = (x if x < min_x else min_x), (x if x > max_x else max_x)
            min_y, max_y = (y if y < min_y else min_y), (y if y > max_y else max_y)
            min_z, max_z = (z if z < min_z else min_z), (z if z > max_z else max_z)
            coords.append((x - ox, y - oy, z - oz))
        if len(coords) >= 3:
            ax, ay, az = coords[0]
            for idx in range(1, len(coords) - 1):
                bx, by, bz = coords[idx]
                cx, cy, cz = coords[idx + 1]
                terms.append(ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx))
        area = face.calc_area()
        if area > best_area:
            best_area, best_face = area, face

    vol = math.fsum(terms) / 6.0
    bmin, bmax = (min_x, min_y, min_z), (max_x, max_y, max_z)
    extent = max(max_x - min_x, max_y - min_y, max_z - min_z)
    return vol, bmin, bmax, extent, best_face.calc_center_median()


def volume_tolerance(extent):
    """Scale-relative signed-volume epsilon that preserves tiny valid shells."""
    return max(1e-18, 1e-12 * (float(extent) ** 3))


def _build_tris_bvh(comp_tris, origin):
    """Build a BVHTree from actual tessellated triangles shifted to component-local ``origin``."""
    vert_index, verts, tris = {}, [], []
    ox, oy, oz = origin
    for a, b, c in comp_tris:
        row = []
        for vert in (a, b, c):
            vid = vert_index.get(vert)
            if vid is None:
                vid = len(verts)
                vert_index[vert] = vid
                verts.append(Vector((float(vert.co.x) - ox, float(vert.co.y) - oy, float(vert.co.z) - oz)))
            row.append(vid)
        tris.append((row[0], row[1], row[2]))
    return BVHTree.FromPolygons(verts, tris, all_triangles=True) if tris else None


def _build_tri_chunk_bvh(comp_tris):
    """Partition ``comp_tris`` into spatially compact <=64-tri leaves for bounded <=4096-pair overlap."""
    if not comp_tris:
        return None
    items = [
        (min(a.co.x, b.co.x, c.co.x), min(a.co.y, b.co.y, c.co.y), min(a.co.z, b.co.z, c.co.z),
         max(a.co.x, b.co.x, c.co.x), max(a.co.y, b.co.y, c.co.y), max(a.co.z, b.co.z, c.co.z),
         (a.co.x + b.co.x + c.co.x) / 3.0, (a.co.y + b.co.y + c.co.y) / 3.0, (a.co.z + b.co.z + c.co.z) / 3.0)
        for a, b, c in comp_tris
    ]

    def _split(idxs):
        lo = tuple(min(items[k][a] for k in idxs) for a in range(3))
        hi = tuple(max(items[k][3 + a] for k in idxs) for a in range(3))
        if len(idxs) <= _OVERLAP_CHUNK:
            return (*lo, *hi, tuple(idxs), [None])
        ax = max(range(3), key=lambda a: max(items[k][6 + a] for k in idxs) - min(items[k][6 + a] for k in idxs))
        idxs.sort(key=lambda k: items[k][6 + ax])
        half = len(idxs) // 2
        return (*lo, *hi, _split(idxs[:half]), _split(idxs[half:]))

    return _split(list(range(len(comp_tris))))


def _has_bounded_overlap(tris_i, tris_j, bvh_i, bvh_j, chunk_cache, i, j, origin, charge_tri):
    """Check shell intersection via dual-tree <=64-tri spatial BVH traversal (<=4096 pairs/native overlap)."""
    charge_tri(len(tris_i) + len(tris_j))
    if len(tris_i) <= _OVERLAP_CHUNK and len(tris_j) <= _OVERLAP_CHUNK:
        hits = bvh_j.overlap(bvh_i)
        if hits:
            charge_tri(len(hits))
            return True
        return False
    if i not in chunk_cache:
        chunk_cache[i] = _build_tri_chunk_bvh(tris_i)
    if j not in chunk_cache:
        chunk_cache[j] = _build_tri_chunk_bvh(tris_j)
    tree_i, tree_j = chunk_cache[i], chunk_cache[j]
    if tree_i is None or tree_j is None:
        return False
    stack = [(tree_i, tree_j)]
    while stack:
        na, nb = stack.pop()
        if (na[3] < nb[0] or na[0] > nb[3] or na[4] < nb[1]
                or na[1] > nb[4] or na[5] < nb[2] or na[2] > nb[5]):
            continue
        a_leaf, b_leaf = isinstance(na[7], list), isinstance(nb[7], list)
        if a_leaf and b_leaf:
            if na[7][0] is None:
                charge_tri(len(na[6]))
                na[7][0] = _build_tris_bvh([tris_i[k] for k in na[6]], origin)
            if nb[7][0] is None:
                charge_tri(len(nb[6]))
                nb[7][0] = _build_tris_bvh([tris_j[k] for k in nb[6]], origin)
            charge_tri(max(len(na[6]), len(nb[6])))
            hits = nb[7][0].overlap(na[7][0]) if (na[7][0] is not None and nb[7][0] is not None) else ()
            if hits:
                charge_tri(len(hits))
                return True
        elif a_leaf or (not b_leaf and (nb[3] - nb[0] + nb[4] - nb[1] + nb[5] - nb[2])
                        > (na[3] - na[0] + na[4] - na[1] + na[5] - na[2])):
            stack.extend(((na, nb[6]), (na, nb[7])))
        else:
            stack.extend(((na[6], nb), (na[7], nb)))
    return False


def _point_inside_bvh(bvh, point, origin, extent):
    """Majority-vote 3-ray Jordan parity check for whether ``point`` lies inside closed ``bvh``."""
    step = max(1e-9, 1e-5 * float(extent))
    ox, oy, oz = origin
    local_point = Vector((float(point.x) - ox, float(point.y) - oy, float(point.z) - oz))
    inside_votes = 0
    for direction in _PARITY_DIRS:
        ray_origin, hits = local_point.copy(), 0
        for _ in range(256):
            loc, _norm, _idx, _dist = bvh.ray_cast(ray_origin, direction)
            if loc is None:
                break
            hits += 1
            ray_origin = loc + direction * step
        inside_votes += hits & 1
    return inside_votes >= 2


def _shell_tri_probes(comp_tris, fallback):
    """Return centroids on actual tessellated triangles (largest-area + farthest) so concave n-gons stay on surface."""
    if not comp_tris:
        return (fallback,)
    best_area, primary, centers = -1.0, fallback, []
    for a, b, c in comp_tris:
        p0, p1, p2 = a.co, b.co, c.co
        cen = (p0 + p1 + p2) / 3.0
        centers.append(cen)
        area2 = (p1 - p0).cross(p2 - p0).length_squared
        if area2 > best_area:
            best_area, primary = area2, cen
    far, best_d2 = primary, -1.0
    for cen in centers:
        d2 = (cen - primary).length_squared
        if d2 > best_d2:
            best_d2, far = d2, cen
    return (primary, far) if best_d2 > 1e-18 else (primary,)


def _build_aabb_bvh(items, idxs):
    """Build a balanced 3D AABB BVH with subtree max-volume bounds for O(N log N) containment queries."""
    lo = tuple(min(items[k][1 + a] for k in idxs) for a in range(3))
    hi = tuple(max(items[k][4 + a] for k in idxs) for a in range(3))
    max_v = max(items[k][7] for k in idxs)
    if len(idxs) <= _AABB_LEAF_SIZE:
        return (*lo, *hi, max_v, tuple(idxs), None)
    ax = max(range(3), key=lambda a: (
        max(items[k][1 + a] + items[k][4 + a] for k in idxs) - min(items[k][1 + a] + items[k][4 + a] for k in idxs)
    ))
    idxs = sorted(idxs, key=lambda k: items[k][1 + ax] + items[k][4 + ax])
    half = len(idxs) // 2
    return (*lo, *hi, max_v, _build_aabb_bvh(items, idxs[:half]), _build_aabb_bvh(items, idxs[half:]))


def _query_aabb_containers(root, items, closed, i, budget):
    """Collect indices ``j != i`` whose padded AABB contains shell ``i`` and whose volume strictly exceeds ``i``."""
    ci = closed[i]
    vol_i, ext_i, bmin_i, bmax_i = abs(ci['volume']), ci['extent'], ci['bmin'], ci['bmax']
    tol_i = volume_tolerance(ext_i)
    candidates, stack = [], [root]
    while stack:
        budget[0] += 1
        if budget[0] > budget[1]:
            raise RefusalError('mesh winding nesting analysis exceeded bounded spatial work', code='LIMIT_EXCEEDED')
        node = stack.pop()
        if (node[6] <= vol_i + tol_i or node[0] > bmin_i[0] or node[3] < bmax_i[0]
                or node[1] > bmin_i[1] or node[4] < bmax_i[1] or node[2] > bmin_i[2] or node[5] < bmax_i[2]):
            continue
        if node[8] is None:
            for j in node[7]:
                if j == i:
                    continue
                budget[2] += 1
                if budget[2] > budget[3]:
                    raise RefusalError('mesh winding nesting analysis exceeded bounded candidate work', code='LIMIT_EXCEEDED')
                it = items[j]
                if (it[7] > vol_i + volume_tolerance(max(ext_i, closed[j]['extent']))
                        and it[1] <= bmin_i[0] and bmax_i[0] <= it[4]
                        and it[2] <= bmin_i[1] and bmax_i[1] <= it[5]
                        and it[3] <= bmin_i[2] and bmax_i[2] <= it[6]):
                    candidates.append(j)
        else:
            stack.extend((node[7], node[8]))
    return candidates


def _closed_shell_infos(bm, *, components=None, stats=None):
    """Collect closed manifold components, volumes, bounds and disjoint-shell nesting depths in O(N log N)."""
    comps = face_components(bm) if components is None else components
    closed = []
    for comp in comps:
        if not is_closed_component(comp):
            continue
        vol, bmin, bmax, extent, probe = component_volume_and_bounds(comp)
        closed.append({'faces': comp, 'volume': vol, 'bmin': bmin, 'bmax': bmax,
                       'extent': extent, 'probe': probe, 'depth': 0})
    n = len(closed)
    if stats is not None:
        stats.update(shells=n, tree_visits=0, leaf_checks=0, bvh_tests=0,
                     bvh_builds=0, tri_work=0, overlap_rejected=0)
    if n <= 1:
        return closed

    vols = [abs(c['volume']) for c in closed]
    if max(vols) <= min(vols) + volume_tolerance(min(c['extent'] for c in closed)):
        return closed

    items = [
        (idx, c['bmin'][0] - max(1e-6, 1e-4 * c['extent']), c['bmin'][1] - max(1e-6, 1e-4 * c['extent']),
         c['bmin'][2] - max(1e-6, 1e-4 * c['extent']), c['bmax'][0] + max(1e-6, 1e-4 * c['extent']),
         c['bmax'][1] + max(1e-6, 1e-4 * c['extent']), c['bmax'][2] + max(1e-6, 1e-4 * c['extent']), abs(c['volume']))
        for idx, c in enumerate(closed)
    ]
    root = _build_aabb_bvh(items, list(range(n)))
    budget = [0, max(65536, 48 * n), 0, max(65536, 32 * n)]
    bvh_limit = min(_MAX_NESTING_BVH_CAP, max(4096, 4 * n))
    cand_by_i, total_pairs = [], 0
    for i in range(n):
        cands = _query_aabb_containers(root, items, closed, i, budget)
        if not cands:
            continue
        total_pairs += len(cands)
        if total_pairs > bvh_limit:
            raise RefusalError('mesh winding nesting analysis exceeded bounded containment tests', code='LIMIT_EXCEEDED')
        cand_by_i.append((i, cands))

    # Group candidate pairs into shared-origin clusters so every shell's BVH is built at most once.
    uf = list(range(n))

    def _find(x):
        while uf[x] != x:
            uf[x] = uf[uf[x]]
            x = uf[x]
        return x

    for i, cands in cand_by_i:
        ri = _find(i)
        for j in cands:
            uf[_find(j)] = ri
    cluster_origin = {}
    for i, cands in cand_by_i:
        for k in (i, *cands):
            rk, bmin = _find(k), closed[k]['bmin']
            cur = cluster_origin.get(rk)
            cluster_origin[rk] = bmin if cur is None else tuple(min(a, b) for a, b in zip(cur, bmin))

    # Use Blender's actual face tessellation for both containment probes and overlap BVHs (concave n-gon safe).
    face_to_comp = {f: idx for idx, c in enumerate(closed) for f in c['faces']}
    comp_tris = [[] for _ in range(n)]
    for l0, l1, l2 in bm.calc_loop_triangles():
        idx = face_to_comp.get(l0.face)
        if idx is not None:
            comp_tris[idx].append((l0.vert, l1.vert, l2.vert))

    tri_counts = [len(ts) for ts in comp_tris]
    bvhs, chunk_cache, bvh_tests, bvh_builds, tri_work, overlap_rejected = {}, {}, 0, 0, 0, 0

    def _charge_tri(amount):
        nonlocal tri_work
        tri_work += amount
        if tri_work > _MAX_NESTING_TRI_WORK:
            raise RefusalError('mesh winding nesting analysis exceeded bounded triangle work', code='LIMIT_EXCEEDED')

    def _get_bvh(k, origin):
        nonlocal bvh_builds
        tree = bvhs.get(k)
        if tree is None:
            _charge_tri(tri_counts[k])
            tree = _build_tris_bvh(comp_tris[k], origin)
            bvhs[k] = tree
            bvh_builds += 1
        return tree

    for i, cands in cand_by_i:
        ci = closed[i]
        origin = cluster_origin[_find(i)]
        probes_i = _shell_tri_probes(comp_tris[i], ci['probe'])
        for j in cands:
            bvh_tests += 1
            cj = closed[j]
            bvh_j = _get_bvh(j, origin)
            if bvh_j is None:
                continue
            # Cheap point-in-shell probe rejects non-contained shells before triangle-overlap tests.
            if not all(_point_inside_bvh(bvh_j, p, origin, cj['extent']) for p in probes_i):
                continue
            if not comp_tris[i]:
                continue
            small_pair = tri_counts[i] <= _OVERLAP_CHUNK and tri_counts[j] <= _OVERLAP_CHUNK
            bvh_i = _get_bvh(i, origin) if small_pair else None
            if small_pair and bvh_i is None:
                continue
            if _has_bounded_overlap(comp_tris[i], comp_tris[j], bvh_i, bvh_j, chunk_cache, i, j, origin, _charge_tri):
                overlap_rejected += 1
                continue
            ci['depth'] += 1

    if stats is not None:
        stats.update(shells=n, tree_visits=budget[0], leaf_checks=budget[2], bvh_tests=bvh_tests,
                     bvh_builds=bvh_builds, tri_work=tri_work, overlap_rejected=overlap_rejected)
    return closed


def _any_wrong_sign(infos, *, orig_vols=None):
    for info in infos:
        vol = orig_vols[id(info['faces'])] if orig_vols is not None else info['volume']
        tol = volume_tolerance(info['extent'])
        expect_positive = (info['depth'] % 2 == 0)
        if expect_positive and vol < -tol:
            return True
        if not expect_positive and vol > tol:
            return True
    return False


def has_inward_closed_shell(bm, *, stats=None):
    """True when any closed manifold component disagrees with its nesting-required winding sign."""
    return _any_wrong_sign(_closed_shell_infos(bm, stats=stats))


def repair_closed_shell_windings(bm, *, recalc_per_component=False, stats=None, return_inward=False):
    """Ensure outer closed shells have positive volume and nested inner cavities have negative volume.

    When ``recalc_per_component`` is True, each edge-connected component is first
    made internally consistent via ``bmesh.ops.recalc_face_normals`` before running
    the bounded nesting pass once (retaining original pre-recalc signed volumes for
    ``return_inward`` readback so mixed outer winding never corrupts container volume).
    """
    if not bm.faces:
        return (False, False) if return_inward else False
    comps = face_components(bm)
    orig_vols = (
        {id(c): component_volume_and_bounds(c)[0] for c in comps}
        if (return_inward and recalc_per_component) else None
    )
    if recalc_per_component:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.normal_update()
    infos = _closed_shell_infos(bm, components=comps, stats=stats)
    was_inward = _any_wrong_sign(infos, orig_vols=orig_vols) if return_inward else False
    to_flip = []
    for info in infos:
        tol = volume_tolerance(info['extent'])
        expect_positive = (info['depth'] % 2 == 0)
        wrong_sign = (info['volume'] < -tol) if expect_positive else (info['volume'] > tol)
        if wrong_sign:
            to_flip.extend(info['faces'])
    changed = bool(to_flip)
    if changed:
        bmesh.ops.reverse_faces(bm, faces=to_flip)
        bm.normal_update()
    return (changed, was_inward) if return_inward else changed


def delete_internal_cap_faces(bm, cap_faces):
    """Delete internal cap faces plus any cap-only interior edges (e.g. diagonals) and interior vertices."""
    if not cap_faces:
        return
    cap_set = set(cap_faces)
    cap_edges = [
        e for e in {e for f in cap_set for e in f.edges}
        if e.link_faces and all(f in cap_set for f in e.link_faces)
    ]
    cap_edge_set = set(cap_edges)
    cap_verts = [
        v for v in {v for f in cap_set for v in f.verts}
        if v.link_faces and all(f in cap_set for f in v.link_faces)
        and all(e in cap_edge_set for e in v.link_edges)
    ]
    bmesh.ops.delete(bm, geom=list(cap_set), context='FACES_ONLY')
    alive_edges = [e for e in cap_edges if e.is_valid]
    if alive_edges:
        bmesh.ops.delete(bm, geom=alive_edges, context='EDGES')
    alive_verts = [v for v in cap_verts if v.is_valid and not v.link_edges and not v.link_faces]
    if alive_verts:
        bmesh.ops.delete(bm, geom=alive_verts, context='VERTS')


def internal_cap_faces(plane_faces):
    """Return subset of ``plane_faces`` forming internal cap patches bounded entirely by non-plane faces.

    Exterior coplanar flanges (having any perimeter edge not shared by an off-plane face)
    are excluded so mirroring or symmetrizing never deletes real exterior sheet geometry.
    """
    if not plane_faces:
        return set()
    plane_set, visited, internal = set(plane_faces), set(), set()
    for seed in plane_faces:
        if seed in visited:
            continue
        patch, stack = [], [seed]
        visited.add(seed)
        while stack:
            cur = stack.pop()
            patch.append(cur)
            for edge in cur.edges:
                for neighbor in edge.link_faces:
                    if neighbor in plane_set and neighbor not in visited:
                        visited.add(neighbor)
                        stack.append(neighbor)
        edge_use = {}
        for face in patch:
            for edge in face.edges:
                edge_use[edge] = edge_use.get(edge, 0) + 1
        perimeter = [edge for edge, cnt in edge_use.items() if cnt == 1]
        if perimeter and all(any(nf not in plane_set for nf in edge.link_faces) for edge in perimeter):
            internal.update(patch)
    return internal
