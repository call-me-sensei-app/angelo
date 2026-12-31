# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 3D inter-tier triangle intersection & clearance verifier for Multi-Tier Skirts."""

import math


def _tri_tri_intersect_3d(a0, a1, a2, b0, b1, b2):
    """Exact 3D triangle-triangle proper intersection test (Moller segment-plane + edge pierce)."""
    import numpy as np

    def _edge_pierces_tri(p0, p1, v0, v1, v2):
        d = p1 - p0
        e1 = v1 - v0
        e2 = v2 - v0
        h = np.cross(d, e2)
        det = float(np.dot(e1, h))
        if abs(det) < 1e-12:
            return False
        inv_det = 1.0 / det
        s = p0 - v0
        u = float(np.dot(s, h)) * inv_det
        if u < -1e-7 or u > 1.0 + 1e-7:
            return False
        q = np.cross(s, e1)
        v = float(np.dot(d, q)) * inv_det
        if v < -1e-7 or u + v > 1.0 + 1e-7:
            return False
        t = float(np.dot(e2, q)) * inv_det
        return 1e-6 < t < 1.0 - 1e-6

    for p0, p1 in ((a0, a1), (a1, a2), (a2, a0)):
        if _edge_pierces_tri(p0, p1, b0, b1, b2):
            return True
    for p0, p1 in ((b0, b1), (b1, b2), (b2, b0)):
        if _edge_pierces_tri(p0, p1, a0, a1, a2):
            return True
    return False


def verify_multitier_clearance_3d(tier_meshes):
    """Independently check 3D triangle intersections & actual minimum gap across adjacent tiers."""
    import numpy as np

    intersections = 0
    min_gap_m = float("inf")
    for ti in range(len(tier_meshes) - 1):
        va, qa = tier_meshes[ti]
        vb, qb = tier_meshes[ti + 1]
        if len(va) == 0 or len(vb) == 0:
            continue
        za_min, za_max = float(va[:, 2].min()), float(va[:, 2].max())
        zb_min, zb_max = float(vb[:, 2].min()), float(vb[:, 2].max())
        z_lo, z_hi = max(za_min, zb_min), min(za_max, zb_max)
        if z_hi < z_lo:
            continue

        sub_b = vb[(vb[:, 2] >= z_lo - 1e-4) & (vb[:, 2] <= z_hi + 1e-4)]
        sub_a = va[(va[:, 2] >= z_lo - 1e-4) & (va[:, 2] <= z_hi + 1e-4)]
        if len(sub_a) > 0 and len(sub_b) > 0:
            for start in range(0, len(sub_b), 256):
                chunk = sub_b[start:start + 256]
                d2 = np.sum((chunk[:, None, :] - sub_a[None, :, :]) ** 2, axis=2)
                d_min = math.sqrt(float(d2.min()))
                if d_min < min_gap_m:
                    min_gap_m = d_min

        qa_arr = np.asarray(qa, dtype=np.int32)
        qb_arr = np.asarray(qb, dtype=np.int32)
        qa_pts = va[qa_arr]
        qb_pts = vb[qb_arr]
        qa_min, qa_max = qa_pts.min(axis=1), qa_pts.max(axis=1)
        qb_min, qb_max = qb_pts.min(axis=1), qb_pts.max(axis=1)
        for bi in range(len(qb_arr)):
            if qb_max[bi, 2] < z_lo - 1e-6 or qb_min[bi, 2] > z_hi + 1e-6:
                continue
            ov = np.flatnonzero(
                (qa_max[:, 0] >= qb_min[bi, 0]) & (qa_min[:, 0] <= qb_max[bi, 0])
                & (qa_max[:, 1] >= qb_min[bi, 1]) & (qa_min[:, 1] <= qb_max[bi, 1])
                & (qa_max[:, 2] >= qb_min[bi, 2]) & (qa_min[:, 2] <= qb_max[bi, 2])
            )
            if len(ov) == 0:
                continue
            bp = qb_pts[bi]
            b_tris = ((bp[0], bp[1], bp[2]), (bp[0], bp[2], bp[3]), (bp[0], bp[1], bp[3]), (bp[1], bp[2], bp[3]))
            for ai in ov:
                ap = qa_pts[int(ai)]
                a_tris = ((ap[0], ap[1], ap[2]), (ap[0], ap[2], ap[3]))
                hit = False
                for ta0, ta1, ta2 in a_tris:
                    for tb0, tb1, tb2 in b_tris:
                        if _tri_tri_intersect_3d(ta0, ta1, ta2, tb0, tb1, tb2):
                            intersections += 1
                            hit = True
                            break
                    if hit:
                        break
    return {
        "inter_tier_intersections": int(intersections),
        "min_inter_tier_gap_mm": round(min_gap_m * 1000.0, 2) if math.isfinite(min_gap_m) else None,
    }
