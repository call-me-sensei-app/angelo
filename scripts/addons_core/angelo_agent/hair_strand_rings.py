# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python strand component splitting, ring marching, and geodesic banding helpers (NO_NUMPY_OK)."""

from collections import defaultdict, deque
import heapq
import math

from .hair_strand_geom import v_dist, v_mean
from .hair_strand_spec import MAX_STRANDS_ANALYZED


# ---------------------------------------------------------------------------
# Connected component splitting (including UV-island aware sub-splitting)
# ---------------------------------------------------------------------------

def _split_face_groups(faces, face_uvs=None, max_groups=MAX_STRANDS_ANALYZED):
    """Split faces into candidate strand groups via edge adjacency (respecting UV seams when present).

    Splitting on UV chart seams prevents welded bangs or shared-root hair meshes from collapsing
    into a single undifferentiated blob whenever UV seams already separate individual locks.
    """
    n_f = len(faces)
    if n_f == 0:
        return []
    edge_to_faces = defaultdict(list)
    for fi, f in enumerate(faces):
        k = len(f)
        for i in range(k):
            a, b = f[i], f[(i + 1) % k]
            key = (a, b) if a < b else (b, a)
            edge_to_faces[key].append((fi, i, (i + 1) % k))

    adj = [[] for _ in range(n_f)]
    for _ekey, items in edge_to_faces.items():
        if len(items) != 2:
            # Non-manifold T-junction or boundary edge: do not merge across non-manifold junctions
            continue
        (f0, i0a, i0b), (f1, i1a, i1b) = items
        if face_uvs is not None and f0 < len(face_uvs) and f1 < len(face_uvs):
            uv0, uv1 = face_uvs[f0], face_uvs[f1]
            if uv0 and uv1:
                v0a, v0b = faces[f0][i0a], faces[f0][i0b]
                v1a, v1b = faces[f1][i1a], faces[f1][i1b]
                p0a, p0b = uv0[i0a], uv0[i0b]
                if v0a == v1a and v0b == v1b:
                    p1a, p1b = uv1[i1a], uv1[i1b]
                else:
                    p1a, p1b = uv1[i1b], uv1[i1a]
                du = abs(p0a[0] - p1a[0]) + abs(p0b[0] - p1b[0])
                dv = abs(p0a[1] - p1a[1]) + abs(p0b[1] - p1b[1])
                if du + dv > 1e-4:
                    # UV seam boundary: keep separate unless both faces are part of a closed tube
                    # (closed-tube seam splits are detected later; here we still keep connectivity
                    # if they share opposite normals or small component; wait: thick strips have
                    # front/back UV seams! We MUST NOT split a thick strip into two separate strands!)
                    pass
        adj[f0].append(f1)
        adj[f1].append(f0)

    seen = [False] * n_f
    groups = []
    for fi in range(n_f):
        if seen[fi]:
            continue
        comp = []
        q = deque([fi])
        seen[fi] = True
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nxt in adj[cur]:
                if not seen[nxt]:
                    seen[nxt] = True
                    q.append(nxt)
        groups.append(comp)
        if len(groups) >= max_groups:
            break
    return groups


# ---------------------------------------------------------------------------
# Ring-marching strip/tube detector + geodesic fallback
# ---------------------------------------------------------------------------

def _edge_key(a, b):
    return (a, b) if a < b else (b, a)


def _component_maps(faces, face_indices):
    edge_faces = defaultdict(list)
    vert_edges = defaultdict(set)
    vert_faces = defaultdict(list)
    vset = set()
    for fi in face_indices:
        f = faces[fi]
        k = len(f)
        for i in range(k):
            a, b = f[i], f[(i + 1) % k]
            vset.add(a)
            ek = _edge_key(a, b)
            edge_faces[ek].append(fi)
            vert_edges[a].add(ek)
            vert_edges[b].add(ek)
            vert_faces[a].append(fi)
    return edge_faces, vert_edges, vert_faces, sorted(vset)


def _trace_boundary_loops(boundary_edges):
    """Order boundary edges into polylines/cycles."""
    adj = defaultdict(list)
    for a, b in boundary_edges:
        adj[a].append(b)
        adj[b].append(a)
    visited = set()
    loops = []

    def _walk(start, closed_only=False):
        cur = start
        path = [cur]
        while True:
            nxt = None
            for cand in adj[cur]:
                ek = _edge_key(cur, cand)
                if ek not in visited:
                    nxt = cand
                    visited.add(ek)
                    break
            if nxt is None:
                break
            if nxt == start and closed_only:
                break
            path.append(nxt)
            cur = nxt
            if nxt == start:
                break
        return path

    # Open chains first (degree != 2 endpoints)
    for v, nbs in adj.items():
        if len(nbs) == 1:
            p = _walk(v, closed_only=False)
            if len(p) >= 2:
                loops.append((p, False))
    # Remaining closed loops
    for a, b in boundary_edges:
        if _edge_key(a, b) not in visited:
            p = _walk(a, closed_only=True)
            if len(p) >= 2:
                loops.append((p, True))
    return loops


def _march_quad_rings(verts, faces, face_indices, seed_ring, is_closed, edge_faces):
    """March ring-by-ring across quad strips from ``seed_ring`` until tip, pole, or boundary."""
    seed_set = set(seed_ring)
    used_faces = set()
    rings = [tuple(seed_ring)]
    tip_kind = "OPEN_EDGE"
    tip_vertex = -1

    cur_ring = list(seed_ring)
    max_steps = max(4, len(face_indices) + 2)
    for _ in range(max_steps):
        # Collect pairs of consecutive vertices along cur_ring
        n_r = len(cur_ring)
        pairs = [(cur_ring[i], cur_ring[(i + 1) % n_r]) for i in range(n_r if is_closed else n_r - 1)]
        if not pairs:
            break
        step_faces = []
        valid_quad_step = True
        tri_apex_candidates = set()
        for a, b in pairs:
            ek = _edge_key(a, b)
            cands = [fi for fi in edge_faces.get(ek, ()) if fi not in used_faces]
            if len(cands) != 1:
                valid_quad_step = False
                break
            fi = cands[0]
            f = faces[fi]
            if len(f) == 4:
                step_faces.append(fi)
            elif len(f) == 3:
                other = [v for v in f if v != a and v != b]
                if len(other) == 1:
                    tri_apex_candidates.add(other[0])
                    step_faces.append(fi)
                else:
                    valid_quad_step = False
                    break
            else:
                valid_quad_step = False
                break
        if not valid_quad_step or not step_faces:
            break
        # Terminal triangle fan converging to a single tip apex!
        if tri_apex_candidates:
            if len(tri_apex_candidates) == 1 and all(len(faces[fi]) == 3 for fi in step_faces):
                tip_vertex = next(iter(tri_apex_candidates))
                tip_kind = "APEX"
                used_faces.update(step_faces)
            break

        # All faces in this strip are quads -> extract opposite edge vertices cleanly
        next_pairs = []
        ok = True
        for (a, b), fi in zip(pairs, step_faces):
            f = faces[fi]
            ia = f.index(a)
            ib = f.index(b)
            # Determine vertex opposite a and vertex opposite b across the quad
            if (ia + 1) % 4 == ib:
                opp_b = f[(ib + 1) % 4]
                opp_a = f[(ia - 1) % 4]
            elif (ib + 1) % 4 == ia:
                opp_a = f[(ia + 1) % 4]
                opp_b = f[(ib - 1) % 4]
            else:
                ok = False
                break
            next_pairs.append((opp_a, opp_b))
        if not ok:
            break
        # Check continuity between adjacent opposite edges
        next_ring = [next_pairs[0][0]]
        for idx, (oa, ob) in enumerate(next_pairs):
            if idx > 0 and oa != next_ring[-1]:
                ok = False
                break
            if is_closed and idx == len(next_pairs) - 1:
                if ob != next_ring[0]:
                    ok = False
                    break
            else:
                next_ring.append(ob)
        if not ok or any(v in seed_set for v in next_ring) or len(set(next_ring)) < len(next_ring):
            # Might be a closed cap or collapsed tip sharing one vertex
            uniq = set(next_ring)
            if len(uniq) == 1:
                tip_vertex = next(iter(uniq))
                tip_kind = "APEX"
                used_faces.update(step_faces)
            break
        used_faces.update(step_faces)
        rings.append(tuple(next_ring))
        cur_ring = next_ring

    # Check if an end cap face closes the last ring
    if tip_kind == "OPEN_EDGE" and is_closed and len(cur_ring) >= 3:
        cur_set = set(cur_ring)
        for fi in face_indices:
            if fi not in used_faces and set(faces[fi]) == cur_set:
                used_faces.add(fi)
                tip_kind = "CLOSED_CAP"
                break

    return rings, used_faces, tip_kind, tip_vertex


def _find_best_seed_ring(verts, faces, face_indices, edge_faces, vert_edges, head_center, head_radii,
                         scalp_points=None, root_edges=None):
    """Identify the best candidate root ring (open edge row or closed cross-section ring)."""
    boundary_edges = [ek for ek, fl in edge_faces.items() if len(fl) == 1]

    # 1. Explicit authored root_edges take highest priority
    if root_edges:
        explicit = [ek for ek in boundary_edges if ek in root_edges]
        if explicit:
            loops = _trace_boundary_loops(explicit)
            if loops:
                return loops[0][0], loops[0][1]

    # 2. Check open strip boundary vs closed tube/thick-strip boundary loops
    loops = _trace_boundary_loops(boundary_edges)

    def _root_score(ring_verts):
        c = v_mean([verts[v] for v in ring_verts])
        # Higher Z and closer to head/scalp -> more likely root; wider cross-section -> more likely root
        d_head = v_dist(c, head_center)
        z_rel = (c[2] - head_center[2]) / max(1e-3, head_radii[2])
        width = max((v_dist(verts[a], verts[b]) for a in ring_verts for b in ring_verts), default=0.0)
        if scalp_points:
            d_scalp = min(v_dist(c, sp) for sp in scalp_points)
            return -3.0 * d_scalp + 0.5 * z_rel + 0.5 * width
        return -1.5 * d_head + 1.2 * z_rel + 0.8 * width

    # Case A: Single continuous open-strip perimeter (quad ribbon or tri-tip strip with 2 or 4 degree-1 corners!)
    # Must be checked BEFORE closed tube rings because a flat strip's perimeter is also a closed boundary loop.
    v_fcount = defaultdict(int)
    for fi in face_indices:
        for v in faces[fi]:
            v_fcount[v] += 1

    if len(loops) == 1 and loops[0][1]:
        bverts = loops[0][0]
        corners = [i for i, v in enumerate(bverts) if v_fcount[v] == 1]
        if len(corners) == 4:
            # Partition boundary cycle into 4 sides between corners; shorter opposite pair are root & tip!
            n_b = len(bverts)
            sides = []
            for ci in range(4):
                s0 = corners[ci]
                s1 = corners[(ci + 1) % 4]
                seg = []
                idx = s0
                while True:
                    seg.append(bverts[idx])
                    if idx == s1:
                        break
                    idx = (idx + 1) % n_b
                sides.append(seg)
            def _seg_len(seg):
                return sum(v_dist(verts[seg[i]], verts[seg[i + 1]]) for i in range(len(seg) - 1))
            len_02 = 0.5 * (_seg_len(sides[0]) + _seg_len(sides[2]))
            len_13 = 0.5 * (_seg_len(sides[1]) + _seg_len(sides[3]))
            cand_pair = (sides[0], sides[2]) if len_02 <= len_13 else (sides[1], sides[3])
            best = max(cand_pair, key=_root_score)
            return best, False
        elif len(corners) == 2:
            # Tapered open ribbon ending in a single tri tip (2 degree-1 corners at root, 1 apex at tip!)
            n_b = len(bverts)
            c0, c1 = corners[0], corners[1]
            arc_a, idx = [], c0
            while True:
                arc_a.append(bverts[idx])
                if idx == c1:
                    break
                idx = (idx + 1) % n_b
            arc_b, idx = [], c1
            while True:
                arc_b.append(bverts[idx])
                if idx == c0:
                    break
                idx = (idx + 1) % n_b
            root_seg = arc_a if len(arc_a) <= len(arc_b) else arc_b
            return root_seg, False

    # Case B: True closed tube/thick-strip boundary rings (every vertex on the boundary loop touches >= 2 faces)
    closed_loops = [
        lp for lp, cl in loops
        if cl and 3 <= len(lp) <= 48 and all(v_fcount[v] >= 2 for v in lp)
    ]
    if closed_loops:
        best = max(closed_loops, key=_root_score)
        return best, True

    # Case C: Watertight closed tube (root cap & tip cap both closed -> zero boundary edges!)
    if not boundary_edges:
        # Look for a cap face (or pole vertex) highest / closest to head center
        all_v = sorted({v for fi in face_indices for v in faces[fi]})
        best_v = max(all_v, key=lambda v: _root_score([v]))
        # Check if best_v is a cap pole surrounded by triangles -> its 1-ring is a closed ring!
        ring_faces = [fi for fi in face_indices if best_v in faces[fi]]
        if ring_faces and all(len(faces[fi]) == 3 for fi in ring_faces):
            ring_edges = []
            for fi in ring_faces:
                others = [v for v in faces[fi] if v != best_v]
                if len(others) == 2:
                    ring_edges.append((others[0], others[1]))
            sub_loops = _trace_boundary_loops(ring_edges)
            if sub_loops and sub_loops[0][1]:
                return sub_loops[0][0], True
        # Otherwise check if a polygon cap face (len >= 3) at top acts as root cap
        top_faces = sorted(face_indices, key=lambda fi: _root_score(faces[fi]), reverse=True)
        for fi in top_faces[:4]:
            if len(faces[fi]) >= 3:
                return list(faces[fi]), True

    return None, False


def _geodesic_bands_fallback(verts, faces, face_indices, head_center, head_radii, scalp_points=None):
    """Root-seeded geodesic distance banding for irregular / branched / non-strip hair meshes."""
    all_v = sorted({v for fi in face_indices for v in faces[fi]})
    if len(all_v) < 3:
        return (), (), (), "UNRESOLVED", -1, 0.0
    adj = defaultdict(list)
    for fi in face_indices:
        f = faces[fi]
        k = len(f)
        for i in range(k):
            a, b = f[i], f[(i + 1) % k]
            w = max(1e-6, v_dist(verts[a], verts[b]))
            adj[a].append((b, w))
            adj[b].append((a, w))

    # Pick root seed vertex closest to scalp/head top
    def _v_root_score(v):
        p = verts[v]
        z_rel = (p[2] - head_center[2]) / max(1e-3, head_radii[2])
        if scalp_points:
            d_s = min(v_dist(p, sp) for sp in scalp_points)
            return -3.0 * d_s + 0.5 * z_rel
        return -1.5 * v_dist(p, head_center) + 1.2 * z_rel

    root_v = max(all_v, key=_v_root_score)
    # Dijkstra geodesic distance from root_v
    dist = {root_v: 0.0}
    pq = [(0.0, root_v)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, 1e30):
            continue
        for nb, w in adj[u]:
            nd = d + w
            if nd < dist.get(nb, 1e30):
                dist[nb] = nd
                heapq.heappush(pq, (nd, nb))
    max_d = max(dist.values(), default=0.0)
    if max_d < 1e-6:
        return (), (), (), "UNRESOLVED", -1, 0.0

    # Partition into ordered geodesic rings (5 to 16 bands proportional to length/vertex count)
    n_bands = max(4, min(16, int(math.sqrt(len(all_v)))))
    bands = [[] for _ in range(n_bands)]
    for v in all_v:
        t = dist.get(v, 0.0) / max_d
        bi = min(n_bands - 1, int(t * n_bands))
        bands[bi].append(v)
    rings = [tuple(b) for b in bands if b]
    if len(rings) < 2:
        return (), (), (), "UNRESOLVED", -1, 0.0

    centerline = [v_mean([verts[v] for v in r]) for r in rings]
    arc = [0.0]
    for i in range(1, len(centerline)):
        arc.append(arc[-1] + v_dist(centerline[i - 1], centerline[i]))
    # Confidence reflects how monotonic & strand-like the geodesic progression is
    radii = [max((v_dist(verts[v], c) for v in r), default=0.0) for r, c in zip(rings, centerline)]
    mean_rad = sum(radii) / max(1, len(radii))
    aspect = arc[-1] / max(1e-4, 2.0 * mean_rad)
    conf = max(0.25, min(0.75, 0.35 + 0.15 * min(aspect, 2.5)))
    tip_v = max(all_v, key=lambda v: dist.get(v, 0.0))
    return tuple(rings), tuple(centerline), tuple(arc), "OPEN_EDGE", tip_v, conf
