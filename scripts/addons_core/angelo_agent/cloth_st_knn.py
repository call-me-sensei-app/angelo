# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform Spatio-Temporal Top-K (ST-kNN) Vertex-Triangle & Edge-Edge Collision Detector.

Pure-NumPy vectorized implementation (no ``bpy``, no GPU vendor lock-in) for fast deformable cloth
and soft-body self-collision + multi-layer contact detection:
1. Exact Ericson Voronoi-region Point-to-Triangle (VT) distance & closest point.
2. Exact parallel-safe Segment-to-Segment (EE) closest distance & contact parameters.
3. Fixed Top-K (K=4) candidate caches per vertex and per edge (bounded memory, zero pair bloat).
4. All 5 spatio-temporal proposal operators:
   - Temporal reuse from previous substep (C_{t-1})
   - Query-mesh Graph-JFA neighbor propagation (vertGraph8 / edgeAdj8)
   - Amortized face-only spatial hash (zero edge hash; EE derived from endpoint VT faces!)
   - Target-mesh adjacency frontier expansion (faceAdj4 / edgeAdj8)
   - Diversity-preserving reverse-neighbor feedback (non-local slots 0..2, crease slot 3)
5. CFL self-healing trigger: forces an immediate hash refresh whenever max vertex displacement
   since the last hash build exceeds ``0.5 * query_radius``.
6. 2.4 mm 1-ring local crease guard preventing false adjacent-triangle hits while resolving tight folds.
"""

import math
from collections import defaultdict

LOCAL_CREASE_R2 = 0.0024 * 0.0024
TOP_K = 4


def point_triangle_closest(p, a, b, c):
    """Exact Ericson Voronoi-region closest point & squared distance from 3D point ``p`` to triangle ``(a, b, c)``."""
    import numpy as np

    ab = b - a
    ac = c - a
    ap = p - a
    d1 = float(np.dot(ab, ap))
    d2 = float(np.dot(ac, ap))
    if d1 <= 0.0 and d2 <= 0.0:
        d = p - a
        return float(np.dot(d, d)), a, (1.0, 0.0, 0.0)

    bp = p - b
    d3 = float(np.dot(ab, bp))
    d4 = float(np.dot(ac, bp))
    if d3 >= 0.0 and d4 <= d3:
        d = p - b
        return float(np.dot(d, d)), b, (0.0, 1.0, 0.0)

    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(d1 - d3, 1e-12)
        q = a + v * ab
        d = p - q
        return float(np.dot(d, d)), q, (1.0 - v, v, 0.0)

    cp = p - c
    d5 = float(np.dot(ab, cp))
    d6 = float(np.dot(ac, cp))
    if d6 >= 0.0 and d5 <= d6:
        d = p - c
        return float(np.dot(d, d)), c, (0.0, 0.0, 1.0)

    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(d2 - d6, 1e-12)
        q = a + w * ac
        d = p - q
        return float(np.dot(d, d)), q, (1.0 - w, 0.0, w)

    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-12)
        q = b + w * (c - b)
        d = p - q
        return float(np.dot(d, d)), q, (0.0, 1.0 - w, w)

    denom = 1.0 / max(va + vb + vc, 1e-12)
    v = vb * denom
    w = vc * denom
    q = a + ab * v + ac * w
    d = p - q
    return float(np.dot(d, d)), q, (1.0 - v - w, v, w)


def segment_segment_closest(p1, q1, p2, q2):
    """Exact parallel-safe closest points (s, t) & squared distance between 3D segments ``(p1,q1)`` and ``(p2,q2)``."""
    import numpy as np

    d1 = q1 - p1
    d2 = q2 - p2
    r = p1 - p2
    a = float(np.dot(d1, d1))
    e = float(np.dot(d2, d2))
    f = float(np.dot(d2, r))

    if a <= 1e-12 and e <= 1e-12:
        return float(np.dot(r, r)), 0.0, 0.0, p1, p2
    if a <= 1e-12:
        s, t = 0.0, max(0.0, min(1.0, f / max(e, 1e-12)))
    else:
        c = float(np.dot(d1, r))
        if e <= 1e-12:
            t, s = 0.0, max(0.0, min(1.0, -c / max(a, 1e-12)))
        else:
            b = float(np.dot(d1, d2))
            denom = a * e - b * b
            # Cross-product parallel cutoff: 1e-12 * a * e prevents catastrophic cancellation.
            if denom > 1e-12 * a * e:
                s = max(0.0, min(1.0, (b * f - c * e) / denom))
            else:
                s = 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t, s = 0.0, max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t, s = 1.0, max(0.0, min(1.0, (b - c) / a))
    c1 = p1 + d1 * s
    c2 = p2 + d2 * t
    diff = c1 - c2
    return float(np.dot(diff, diff)), s, t, c1, c2


class SpatioTemporalKnnDetector:
    """Stateful Spatio-Temporal Top-K (ST-kNN) VT & EE collision detector with CFL self-healing."""

    def __init__(self, rest_positions, faces, *, query_radius=0.0075, hash_stride=2, stitch_pairs=()):
        import numpy as np

        self.rest_pos = np.asarray(rest_positions, dtype=np.float64)
        self.faces = np.asarray(faces, dtype=np.int32).reshape(-1, 3) if len(faces) else np.zeros((0, 3), dtype=np.int32)
        self.nv = len(self.rest_pos)
        self.nf = len(self.faces)
        self.query_radius = max(0.001, float(query_radius))
        self.hash_stride = max(1, int(hash_stride))
        self.stitch_set = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in stitch_pairs}

        # Build canonical unique edges, vert->adj, face->adj, vert->faces, face->edges, and edge->adj.
        edge_map = {}
        edges = []
        self.face_edges = np.zeros((self.nf, 3), dtype=np.int32)
        self.vert_adj = [set() for _ in range(self.nv)]
        self.vert_faces = [[] for _ in range(self.nv)]
        edge_faces = defaultdict(list)

        for fi, (a, b, c) in enumerate(self.faces):
            a, b, c = int(a), int(b), int(c)
            for v in (a, b, c):
                self.vert_faces[v].append(fi)
            for slot, (u, w) in enumerate(((a, b), (b, c), (c, a))):
                key = (u, w) if u < w else (w, u)
                ei = edge_map.get(key)
                if ei is None:
                    ei = len(edges)
                    edge_map[key] = ei
                    edges.append(key)
                self.face_edges[fi, slot] = ei
                edge_faces[ei].append(fi)
                self.vert_adj[u].add(w)
                self.vert_adj[w].add(u)

        self.edges = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if edges else np.zeros((0, 2), dtype=np.int32)
        self.ne = len(self.edges)

        # Graph-JFA vertGraph8: up to 6 1-ring + 2 2-hop jump neighbors per vertex.
        self.vert_graph8 = []
        for v in range(self.nv):
            ring1 = sorted(self.vert_adj[v])
            ring2 = []
            for nb in ring1[:6]:
                for nb2 in self.vert_adj[nb]:
                    if nb2 != v and nb2 not in self.vert_adj[v]:
                        ring2.append(nb2)
                        if len(ring2) >= 2:
                            break
                if len(ring2) >= 2:
                    break
            self.vert_graph8.append((ring1[:6] + ring2[:2])[:8])

        # Target-mesh adjacency: faceAdj4 (up to 4 adjacent faces) & edgeAdj8 (up to 6 1-ring + 2 2-hop edges).
        self.face_adj4 = []
        for fi in range(self.nf):
            nbrs = []
            for slot in range(3):
                for nf_i in edge_faces[int(self.face_edges[fi, slot])]:
                    if nf_i != fi and nf_i not in nbrs:
                        nbrs.append(nf_i)
            self.face_adj4.append(nbrs[:4])

        vert_edges = [[] for _ in range(self.nv)]
        for ei, (u, w) in enumerate(self.edges):
            vert_edges[int(u)].append(ei)
            vert_edges[int(w)].append(ei)
        self.edge_adj8 = []
        for ei, (u, w) in enumerate(self.edges):
            adj1 = [oe for oe in (vert_edges[int(u)] + vert_edges[int(w)]) if oe != ei]
            adj1 = list(dict.fromkeys(adj1))[:6]
            adj2 = []
            for ae in adj1[:3]:
                for vv in self.edges[ae]:
                    for oe in vert_edges[int(vv)]:
                        if oe != ei and oe not in adj1 and oe not in adj2:
                            adj2.append(oe)
                            if len(adj2) >= 2:
                                break
            self.edge_adj8.append((adj1 + adj2)[:8])

        # Persistent ping-pong Top-4 candidate & reverse-feedback tables.
        self.reset()

    def reset(self):
        import numpy as np

        self.step_count = 0
        self.last_hash_pos = None
        self.vt_cand = np.full((self.nv, TOP_K), -1, dtype=np.int32)
        self.ee_cand = np.full((self.ne, TOP_K), -1, dtype=np.int32)
        self.vt_rev = np.full((self.nv, TOP_K), -1, dtype=np.int32)
        self.ee_rev = np.full((self.ne, TOP_K), -1, dtype=np.int32)
        self._face_hash = {}
        self._hash_refreshes = 0
        self._cfl_triggers = 0

    def _is_vt_excluded(self, vi, fi, d2):
        fa, fb, fc = int(self.faces[fi, 0]), int(self.faces[fi, 1]), int(self.faces[fi, 2])
        if vi == fa or vi == fb or vi == fc:
            return True
        for fv in (fa, fb, fc):
            if (min(vi, fv), max(vi, fv)) in self.stitch_set:
                return True
        # 2.4 mm 1-ring crease guard: ignore 1-ring neighboring triangles unless tightly folded (< 2.4 mm).
        if (fa in self.vert_adj[vi] or fb in self.vert_adj[vi] or fc in self.vert_adj[vi]) and d2 > LOCAL_CREASE_R2:
            return True
        return False

    def _is_ee_excluded(self, e0, e1):
        if e0 == e1:
            return True
        a, b = int(self.edges[e0, 0]), int(self.edges[e0, 1])
        c, d = int(self.edges[e1, 0]), int(self.edges[e1, 1])
        if a == c or a == d or b == c or b == d:
            return True
        for u in (a, b):
            for w in (c, d):
                if (min(u, w), max(u, w)) in self.stitch_set:
                    return True
        return False

    def _rebuild_face_hash(self, pos, radius):
        import numpy as np

        if self.nf > 0:
            f_pts = pos[self.faces]
            p90_span = float(np.percentile(np.max(np.ptp(f_pts, axis=1), axis=1), 90))
        else:
            p90_span = 0.0
        cell = max(float(radius) * 1.15, 0.004, p90_span * 0.5)
        inv = 1.0 / cell
        grid = defaultdict(list)
        bucket_cap = 64 if p90_span > float(radius) * 4.0 else 16
        for fi in range(self.nf):
            fa, fb, fc = pos[self.faces[fi, 0]], pos[self.faces[fi, 1]], pos[self.faces[fi, 2]]
            lo = np.minimum(np.minimum(fa, fb), fc)
            hi = np.maximum(np.maximum(fa, fb), fc)
            x0, y0, z0 = int(math.floor(lo[0] * inv)), int(math.floor(lo[1] * inv)), int(math.floor(lo[2] * inv))
            x1, y1, z1 = int(math.floor(hi[0] * inv)), int(math.floor(hi[1] * inv)), int(math.floor(hi[2] * inv))
            if (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1) > 512:
                pts = (fa, fb, fc, 0.5 * (fa + fb), 0.5 * (fb + fc), 0.5 * (fc + fa), (fa + fb + fc) / 3.0)
                for pt in pts:
                    key = (int(math.floor(pt[0] * inv)), int(math.floor(pt[1] * inv)), int(math.floor(pt[2] * inv)))
                    if fi not in grid[key]:
                        grid[key].append(fi)
            else:
                for ix in range(x0, x1 + 1):
                    for iy in range(y0, y1 + 1):
                        for iz in range(z0, z1 + 1):
                            bucket = grid[(ix, iy, iz)]
                            if len(bucket) < bucket_cap:
                                bucket.append(fi)
        self._face_hash = grid
        self._hash_inv = inv
        self.last_hash_pos = pos.copy()
        self._hash_refreshes += 1

    def _probe_face_hash(self, pt):
        inv = self._hash_inv
        cx, cy, cz = int(math.floor(pt[0] * inv)), int(math.floor(pt[1] * inv)), int(math.floor(pt[2] * inv))
        out = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    b = self._face_hash.get((cx + dx, cy + dy, cz + dz))
                    if b:
                        out.extend(b)
        return out

    def detect(self, positions, *, query_radius=None):
        """Run 1 spatio-temporal Top-K VT + EE detection step with CFL self-healing."""
        import numpy as np

        pos = np.asarray(positions, dtype=np.float64)
        r = max(0.001, float(query_radius if query_radius is not None else self.query_radius))
        r2 = r * r

        # GPU-style CFL self-healing check: force immediate hash refresh if max disp > 0.5 * r.
        cfl_hit = False
        if self.last_hash_pos is None:
            do_hash = True
        else:
            max_disp2 = float(np.max(np.sum((pos - self.last_hash_pos) ** 2, axis=1))) if self.nv else 0.0
            cfl_hit = max_disp2 > (0.25 * r2)
            do_hash = cfl_hit or (self.step_count % self.hash_stride == 0)
            if cfl_hit:
                self._cfl_triggers += 1
        if do_hash:
            self._rebuild_face_hash(pos, r)

        next_vt = np.full((self.nv, TOP_K), -1, dtype=np.int32)
        next_vt_rev = np.full((self.nv, TOP_K), -1, dtype=np.int32)
        vt_pairs = []

        # 1. Vertex-Triangle (VT) propagation: 5 proposal operators + Top-4 insertion sort.
        for vi in range(self.nv):
            cands = set()
            # (1) Temporal reuse + (5) Reverse-neighbor feedback
            for fi in self.vt_cand[vi]:
                if fi >= 0:
                    cands.add(int(fi))
            for fi in self.vt_rev[vi]:
                if fi >= 0:
                    cands.add(int(fi))
            # (2) Query-mesh Graph-JFA propagation (vertGraph8 top-2 seeds)
            for nb in self.vert_graph8[vi]:
                for fi in self.vt_cand[nb][:2]:
                    if fi >= 0:
                        cands.add(int(fi))
            # (3) Amortized rotating spatial face hash probe
            if do_hash or not cands:
                cands.update(self._probe_face_hash(pos[vi]))
            # (4) Target-mesh adjacency frontier around best temporal hit
            top0 = int(self.vt_cand[vi, 0])
            if top0 >= 0:
                cands.update(self.face_adj4[top0])

            # Score unique candidates with exact Ericson Voronoi point-triangle distance.
            p = pos[vi]
            scored = []
            for fi in cands:
                fa, fb, fc = int(self.faces[fi, 0]), int(self.faces[fi, 1]), int(self.faces[fi, 2])
                if vi == fa or vi == fb or vi == fc:
                    continue
                d2, q_pt, bary = point_triangle_closest(p, pos[fa], pos[fb], pos[fc])
                if d2 <= r2 and not self._is_vt_excluded(vi, fi, d2):
                    scored.append((d2, fi, q_pt, bary))
            scored.sort(key=lambda item: item[0])
            top = scored[:TOP_K]
            for slot, (d2, fi, q_pt, bary) in enumerate(top):
                next_vt[vi, slot] = fi
                vt_pairs.append((vi, fi, d2, q_pt, bary))
                # Diversity-preserving reverse-neighbor feedback scatter back to face vertices.
                if self.vert_faces[vi]:
                    my_f = self.vert_faces[vi][0]
                    for fv in self.faces[fi]:
                        fv = int(fv)
                        is_local = (fv in self.vert_adj[vi])
                        rev_slot = 3 if is_local else (slot % 3)
                        if next_vt_rev[fv, rev_slot] < 0:
                            next_vt_rev[fv, rev_slot] = my_f

        # 2. Edge-Edge (EE) propagation: ZERO edge hash — derived from endpoint VT faces!
        next_ee = np.full((self.ne, TOP_K), -1, dtype=np.int32)
        next_ee_rev = np.full((self.ne, TOP_K), -1, dtype=np.int32)
        ee_pairs = []
        for ei in range(self.ne):
            u0, u1 = int(self.edges[ei, 0]), int(self.edges[ei, 1])
            cands = set()
            for oe in self.ee_cand[ei]:
                if oe >= 0:
                    cands.add(int(oe))
            for oe in self.ee_rev[ei]:
                if oe >= 0:
                    cands.add(int(oe))
            # Derive EE candidates directly from endpoint VT top-4 faces (zero edge hash!).
            for fi in next_vt[u0]:
                if fi >= 0:
                    cands.update(int(x) for x in self.face_edges[fi])
            for fi in next_vt[u1]:
                if fi >= 0:
                    cands.update(int(x) for x in self.face_edges[fi])
            for ae in self.edge_adj8[ei][:4]:
                if self.ee_cand[ae, 0] >= 0:
                    cands.add(int(self.ee_cand[ae, 0]))
            top_e = int(self.ee_cand[ei, 0])
            if top_e >= 0:
                cands.update(self.edge_adj8[top_e][:4])

            p1, q1 = pos[u0], pos[u1]
            scored = []
            for oe in cands:
                if oe <= ei or self._is_ee_excluded(ei, oe):
                    continue
                v0, v1 = int(self.edges[oe, 0]), int(self.edges[oe, 1])
                d2, s, t, c1, c2 = segment_segment_closest(p1, q1, pos[v0], pos[v1])
                if d2 <= r2:
                    scored.append((d2, oe, s, t, c1, c2))
            scored.sort(key=lambda item: item[0])
            for slot, (d2, oe, s, t, c1, c2) in enumerate(scored[:TOP_K]):
                next_ee[ei, slot] = oe
                ee_pairs.append((ei, oe, d2, s, t, c1, c2))
                if next_ee_rev[oe, slot % TOP_K] < 0:
                    next_ee_rev[oe, slot % TOP_K] = ei

        self.vt_cand, self.ee_cand = next_vt, next_ee
        self.vt_rev, self.ee_rev = next_vt_rev, next_ee_rev
        self.step_count += 1
        return {
            "vt_pairs": vt_pairs,
            "ee_pairs": ee_pairs,
            "hash_refreshed": do_hash,
            "cfl_triggered": cfl_hit,
            "total_hash_refreshes": self._hash_refreshes,
            "total_cfl_triggers": self._cfl_triggers,
        }
