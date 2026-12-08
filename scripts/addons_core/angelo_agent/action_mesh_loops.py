# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic, memory-bounded edge-loop tracing and pairing for ``mesh_bridge_fill``."""

from mathutils import Vector
from mathutils.kdtree import KDTree

from .refusal_codes import RefusalError

MAX_AUTO_BRIDGE_LOOPS = 4096
MAX_BRIDGE_LOOP_LEN = 2048
MAX_BRIDGE_ALIGNMENT_WORK = 256 * 256


def _next_fan_boundary_edge(cur_edge, cur_vert, edge_set, used):
    """At a non-manifold boundary vertex (degree > 2), pick the next boundary edge on the same face fan."""
    if len(cur_edge.link_faces) != 1:
        return None
    face = cur_edge.link_faces[0]
    visited_faces = {face}
    cur_e = cur_edge
    max_steps = min(len(cur_vert.link_faces) + 1, 512)
    for _ in range(max_steps):
        other_e = None
        for edge in face.edges:
            if edge != cur_e and cur_vert in edge.verts:
                other_e = edge
                break
        if other_e is None:
            return None
        if other_e in edge_set and other_e not in used:
            return other_e
        next_faces = [f for f in other_e.link_faces if f not in visited_faces]
        if len(next_faces) != 1:
            return None
        face = next_faces[0]
        visited_faces.add(face)
        cur_e = other_e
    return None


def trace_closed_edge_loops(edges, *, require_full_coverage=False, require_boundary=False, label='mesh_bridge_fill'):
    """Partition ``edges`` into deterministic ordered closed cycles ``[(loop_edges, loop_verts), ...]``.

    When ``require_boundary`` is True, interior edges with >= 2 incident faces are refused.
    When ``require_full_coverage`` is True, every selected edge must belong to a disjoint
    degree-2 closed cycle (no dangling chains, T-junctions or figure-8 branches).
    """
    unique_edges = sorted(set(edges), key=lambda e: e.index)
    if not unique_edges:
        return []
    if require_boundary and any(len(edge.link_faces) >= 2 for edge in unique_edges):
        raise RefusalError(
            f'{label} requires open boundary or wire edges; interior manifold edges cannot be bridged or grid-filled',
            code='VALIDATION',
        )
    edge_set = set(unique_edges)
    adj = {}
    for edge in unique_edges:
        v0, v1 = edge.verts[0], edge.verts[1]
        adj.setdefault(v0, []).append((edge, v1))
        adj.setdefault(v1, []).append((edge, v0))
    for v_adj in adj.values():
        v_adj.sort(key=lambda item: item[0].index)

    if require_full_coverage:
        bad_deg = [v for v, inc in adj.items() if len(inc) != 2]
        if bad_deg:
            raise RefusalError(
                f'{label} selected edges do not form clean disjoint closed loops (found vertices with degree != 2)',
                code='VALIDATION',
            )

    used = set()
    loops = []
    for seed in unique_edges:
        if seed in used:
            continue
        used.add(seed)
        v_start = seed.verts[0]
        cur_v = seed.verts[1]
        cur_e = seed
        loop_edges = [seed]
        loop_verts = [v_start]
        closed = False
        while cur_v != v_start:
            loop_verts.append(cur_v)
            inc = adj.get(cur_v, ())
            nxt = None
            if len(inc) == 2:
                for cand_e, cand_v in inc:
                    if cand_e not in used:
                        nxt = (cand_e, cand_v)
                        break
            elif len(inc) > 2:
                fan_e = _next_fan_boundary_edge(cur_e, cur_v, edge_set, used)
                if fan_e is not None:
                    nxt = (fan_e, fan_e.other_vert(cur_v))
            if nxt is None:
                break
            used.add(nxt[0])
            loop_edges.append(nxt[0])
            cur_e, cur_v = nxt
        if cur_v == v_start and len(loop_edges) >= 3:
            closed = True
        if closed:
            loops.append((loop_edges, loop_verts))
        elif require_full_coverage:
            raise RefusalError(f'{label} selected edges contain an open chain or degenerate loop', code='VALIDATION')

    if require_full_coverage and len(used) != len(unique_edges):
        raise RefusalError(f'{label} selected edges could not be partitioned completely into closed loops',
                           code='VALIDATION')
    loops.sort(key=lambda item: (min(v.index for v in item[1]), len(item[0])))
    return loops


def vertex_component_ids(bm):
    """Map each BMVert to its connected component integer ID in O(V + E)."""
    comp_id = {}
    cid = 0
    for seed in bm.verts:
        if seed in comp_id:
            continue
        stack = [seed]
        comp_id[seed] = cid
        while stack:
            cur = stack.pop()
            for edge in cur.link_edges:
                other = edge.other_vert(cur)
                if other not in comp_id:
                    comp_id[other] = cid
                    stack.append(other)
        cid += 1
    return comp_id


def check_bridge_alignment_budget(loop_a, loop_b):
    """Bound native cyclic-offset bridge alignment CPU work before invoking bmesh.ops.bridge_loops."""
    la, lb = len(loop_a), len(loop_b)
    if max(la, lb) > MAX_BRIDGE_LOOP_LEN or la * lb > MAX_BRIDGE_ALIGNMENT_WORK:
        raise RefusalError(
            f'BRIDGE_LOOPS loop lengths ({la}, {lb}) exceed the native alignment budget',
            code='LIMIT_EXCEEDED',
        )


def _pair_key(meta, i, j):
    a, b = (i, j) if i < j else (j, i)
    ma, mb = meta[a], meta[b]
    dist = (ma[2] - mb[2]).length
    return (dist, abs(len(ma[0]) - len(mb[0])), ma[4], mb[4])


def auto_pair_boundary_loops(bm, *, stats=None):
    """Find the 2 closest open boundary loops (preferring cross-component) in O(N log N) / O(N) RAM."""
    boundary_edges = [e for e in bm.edges if e.is_boundary or len(e.link_faces) == 0]
    loops = trace_closed_edge_loops(
        boundary_edges, require_full_coverage=False, require_boundary=True, label='BRIDGE_LOOPS',
    )
    if len(loops) < 2:
        raise RefusalError('BRIDGE_LOOPS found fewer than 2 open boundary loops to bridge', code='VALIDATION')
    if len(loops) > MAX_AUTO_BRIDGE_LOOPS:
        raise RefusalError(
            f'BRIDGE_LOOPS automatic pairing exceeded {MAX_AUTO_BRIDGE_LOOPS} boundary loops; '
            f'pass explicit edge_indices or edge_selector',
            code='LIMIT_EXCEEDED',
        )

    comp_map = vertex_component_ids(bm)
    meta = []
    for loop_edges, loop_verts in loops:
        centroid = sum((v.co for v in loop_verts), Vector((0.0, 0.0, 0.0))) / len(loop_verts)
        cid = comp_map[loop_verts[0]]
        min_v = min(v.index for v in loop_verts)
        meta.append((loop_edges, loop_verts, centroid, cid, min_v))

    n = len(meta)
    distinct_cids = {m[3] for m in meta}
    want_cross = len(distinct_cids) > 1
    best_pair = None
    best_key = None
    pair_evals = 0
    first_pass_cross = 0
    fallback_comps = 0

    def _consider(i, j):
        nonlocal best_pair, best_key, pair_evals
        if i == j:
            return
        pair_evals += 1
        if want_cross and meta[i][3] == meta[j][3]:
            return
        key = _pair_key(meta, i, j)
        if best_key is None or key < best_key:
            best_key = key
            best_pair = (i, j) if i < j else (j, i)

    if n <= 256:
        for i in range(n):
            for j in range(i + 1, n):
                _consider(i, j)
    else:
        kd = KDTree(n)
        for idx, item in enumerate(meta):
            kd.insert(item[2], idx)
        kd.balance()
        k_query = min(32, n)
        missed_cids = set()
        for i in range(n):
            saw_cross = False
            for _co, j, _dist in kd.find_n(meta[i][2], k_query):
                if want_cross and meta[i][3] != meta[j][3]:
                    saw_cross = True
                    first_pass_cross += 1
                _consider(i, j)
            if want_cross and not saw_cross:
                missed_cids.add(meta[i][3])
        if want_cross and missed_cids:
            # Components with >= k_query tightly clustered loops can miss cross-component neighbors in k_query;
            # there are at most n // k_query <= 128 such components, so per-component other-KDTree search stays bounded.
            fallback_comps = len(missed_cids)
            for cid in sorted(missed_cids):
                own_idxs = [i for i in range(n) if meta[i][3] == cid]
                other_idxs = [i for i in range(n) if meta[i][3] != cid]
                if not other_idxs:
                    continue
                kd_other = KDTree(len(other_idxs))
                for orig_j in other_idxs:
                    kd_other.insert(meta[orig_j][2], orig_j)
                kd_other.balance()
                for orig_i in own_idxs:
                    _co, orig_j, _dist = kd_other.find(meta[orig_i][2])
                    _consider(orig_i, orig_j)

    if stats is not None:
        stats.update(
            loops=n, pair_evaluations=pair_evals,
            first_pass_cross_pairs=first_pass_cross, fallback_components=fallback_comps,
        )
    if best_pair is None:
        raise RefusalError('BRIDGE_LOOPS could not pair two open boundary loops', code='VALIDATION')
    i, j = best_pair
    check_bridge_alignment_budget(meta[i][0], meta[j][0])
    return meta[i][0], meta[j][0], meta[i][2], meta[j][2]
