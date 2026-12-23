# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy evaluated-pose triangle-level digit/nail/body overlap detector (zero bpy).

Detects real geometric self-intersections on a posed character mesh using a uniform spatial hash
over triangle AABBs + exact segment-vs-triangle piercing test, excluding vertex-sharing adjacent
triangles and immediate 1-ring attachment zones (such as fingernail beds) so clean rest poses
report zero false positives while posed finger-into-palm, nail-into-digit, or limb-into-torso
overlaps are accurately counted and localized.
"""

import numpy as np


def _segment_intersects_tri(p0, p1, v0, v1, v2, eps=1e-7):
    """Test whether open segment ``(p0, p1)`` strictly pierces triangle ``(v0, v1, v2)``."""
    d = p1 - p0
    e1 = v1 - v0
    e2 = v2 - v0
    h = np.cross(d, e2)
    a = float(np.dot(e1, h))
    if abs(a) < eps:
        return False, 0.0
    f = 1.0 / a
    s = p0 - v0
    u = f * float(np.dot(s, h))
    if u <= eps or u >= 1.0 - eps:
        return False, 0.0
    q = np.cross(s, e1)
    v = f * float(np.dot(d, q))
    if v <= eps or (u + v) >= 1.0 - eps:
        return False, 0.0
    t = f * float(np.dot(e2, q))
    if t <= eps or t >= 1.0 - eps:
        return False, 0.0
    # Estimate penetration depth from min distance to segment endpoints.
    seg_len = float(np.linalg.norm(d))
    return True, min(t, 1.0 - t) * seg_len


def _tri_tri_intersect(a0, a1, a2, b0, b1, b2):
    """Exact non-adjacent triangle-triangle intersection test via 6 edge-vs-triangle checks."""
    best = 0.0
    hit = False
    for p0, p1 in ((a0, a1), (a1, a2), (a2, a0)):
        ok, depth = _segment_intersects_tri(p0, p1, b0, b1, b2)
        if ok:
            hit = True
            if depth > best:
                best = depth
    for p0, p1 in ((b0, b1), (b1, b2), (b2, b0)):
        ok, depth = _segment_intersects_tri(p0, p1, a0, a1, a2)
        if ok:
            hit = True
            if depth > best:
                best = depth
    return hit, best


def audit_evaluated_pose_overlaps(verts, tris, *, extremity_vert_mask=None,
                                  exclude_one_ring=True, max_pairs=2000):
    """Detect non-adjacent triangle self-intersections on an evaluated posed character mesh.

    Args:
        verts: ``(V, 3)`` evaluated world-space vertex positions in meters.
        tris: ``(T, 3)`` triangle vertex indices.
        extremity_vert_mask: Optional ``(V,)`` bool mask marking hands/digits/nails/feet.
        exclude_one_ring: Exclude triangle pairs sharing a vertex or connected within 1 edge ring
            (prevents nail-bed / fold-crease false positives).
    Returns:
        Dict with ``intersecting_pairs``, ``extremity_overlap_pairs``, ``max_penetration_mm``,
        ``overlap_centroids``, and ``checked_candidate_pairs``.
    """
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    nt = len(t)
    if nt < 2 or len(v) < 4:
        return {
            "intersecting_pairs": 0,
            "extremity_overlap_pairs": 0,
            "max_penetration_mm": 0.0,
            "overlap_centroids": [],
            "checked_candidate_pairs": 0,
        }

    p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    tmin = np.minimum(np.minimum(p0, p1), p2)
    tmax = np.maximum(np.maximum(p0, p1), p2)
    extents = tmax - tmin
    # Pick cell size around 2.5x median triangle diagonal for compact spatial hash.
    diag = np.linalg.norm(extents, axis=1)
    med_d = float(np.median(diag[diag > 1e-7])) if np.any(diag > 1e-7) else 0.02
    cell = max(med_d * 2.5, 0.006)

    # Optional 1-ring vertex adjacency for fast exclusion of neighboring skin / nail-bed triangles.
    v_nbrs = None
    if exclude_one_ring:
        v_nbrs = [set() for _ in range(len(v))]
        for ti in range(nt):
            a, b, c = int(t[ti, 0]), int(t[ti, 1]), int(t[ti, 2])
            v_nbrs[a].add(b); v_nbrs[a].add(c)
            v_nbrs[b].add(a); v_nbrs[b].add(c)
            v_nbrs[c].add(a); v_nbrs[c].add(b)

    tri_ext = None
    if extremity_vert_mask is not None and len(extremity_vert_mask) == len(v):
        em = np.asarray(extremity_vert_mask, dtype=bool)
        tri_ext = em[t[:, 0]] | em[t[:, 1]] | em[t[:, 2]]

    grid = {}
    cmin = np.floor(tmin / cell).astype(np.int32)
    cmax = np.floor(tmax / cell).astype(np.int32)
    # Clamp degenerate giant triangles to <= 64 cells per axis to stay bounded O(T).
    cmax = np.minimum(cmax, cmin + 3)
    for ti in range(nt):
        x0, y0, z0 = int(cmin[ti, 0]), int(cmin[ti, 1]), int(cmin[ti, 2])
        x1, y1, z1 = int(cmax[ti, 0]), int(cmax[ti, 1]), int(cmax[ti, 2])
        for ix in range(x0, x1 + 1):
            for iy in range(y0, y1 + 1):
                for iz in range(z0, z1 + 1):
                    grid.setdefault((ix, iy, iz), []).append(ti)

    seen_pairs = set()
    hits = 0
    ext_hits = 0
    max_depth = 0.0
    centroids = []
    checked = 0

    for bucket in grid.values():
        nb = len(bucket)
        if nb < 2 or nb > 96:
            continue
        for i in range(nb):
            ta = bucket[i]
            va0, va1, va2 = int(t[ta, 0]), int(t[ta, 1]), int(t[ta, 2])
            for j in range(i + 1, nb):
                tb = bucket[j]
                pair = (ta, tb) if ta < tb else (tb, ta)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                vb0, vb1, vb2 = int(t[tb, 0]), int(t[tb, 1]), int(t[tb, 2])
                # Skip shared vertices.
                if (va0 == vb0 or va0 == vb1 or va0 == vb2 or
                        va1 == vb0 or va1 == vb1 or va1 == vb2 or
                        va2 == vb0 or va2 == vb1 or va2 == vb2):
                    continue
                # Fast AABB overlap reject.
                if (tmax[ta, 0] < tmin[tb, 0] or tmax[tb, 0] < tmin[ta, 0] or
                        tmax[ta, 1] < tmin[tb, 1] or tmax[tb, 1] < tmin[ta, 1] or
                        tmax[ta, 2] < tmin[tb, 2] or tmax[tb, 2] < tmin[ta, 2]):
                    continue
                # Skip 1-ring edge-adjacent triangles (prevents crease/nail-bed false positives).
                if v_nbrs is not None:
                    nb_a = v_nbrs[va0] | v_nbrs[va1] | v_nbrs[va2]
                    if vb0 in nb_a or vb1 in nb_a or vb2 in nb_a:
                        continue
                checked += 1
                ok, depth = _tri_tri_intersect(p0[ta], p1[ta], p2[ta], p0[tb], p1[tb], p2[tb])
                if ok:
                    hits += 1
                    if depth > max_depth:
                        max_depth = depth
                    if tri_ext is not None and (tri_ext[ta] or tri_ext[tb]):
                        ext_hits += 1
                    if len(centroids) < 24:
                        c_pt = ((p0[ta] + p1[ta] + p2[ta] + p0[tb] + p1[tb] + p2[tb]) / 6.0).tolist()
                        centroids.append([round(float(x), 4) for x in c_pt])
                    if hits >= max_pairs:
                        break
            if hits >= max_pairs:
                break
        if hits >= max_pairs:
            break

    return {
        "intersecting_pairs": int(hits),
        "extremity_overlap_pairs": int(ext_hits),
        "max_penetration_mm": round(float(max_depth * 1000.0), 3),
        "overlap_centroids": centroids,
        "checked_candidate_pairs": int(checked),
    }
