# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Isometric edge-by-edge surface unfolding for Conform decals (pure NumPy, Blender-free).

Unfolds connected host triangles from a seed point/triangle into a 2D chart ordered by
geodesic chart distance. Exact (zero stretch) on developable surfaces (cylinders, pipes,
cones, corrugated metal, box folds), cut-locus safe on 180-360 deg wraps, double-sided
sheet safe via oriented half-edge adjacency (``decal_unfold_adj``), and smoothly relaxed
on doubly-curved surfaces (spheres, domes, saddles) via 2D Procrustes relaxation
(``decal_unfold_relax``).

Uses the native C++ accelerator ``_bpy._angelo_decal_unfold`` when available and falls back
transparently to the reference Python/NumPy implementation here.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import numpy as np

from .decal_unfold_adj import (  # noqa: F401  Re-exported for compatibility.
    LOCAL_ADJ_THRESHOLD,
    MeshAdjacency,
    _closest_on_triangle,
    _find_seed_triangle,
    _seed_frame,
    build_adjacency,
    build_local_adjacency,
)
from .decal_unfold_relax import chart_stretches, reframe_chart, relax_chart  # noqa: F401

DEFAULT_CREASE_DEG = 75.0
DEFAULT_MARGIN = 0.15
CACHE_MARGIN = 0.50
MAX_REGION_TRIANGLES = 65536
_BRANCH_COHERENCE = 0.35
_MAX_STRETCH = 2.0


@dataclass(frozen=True)
class UnfoldChart:
    """Local 2D unfolded chart around a seed triangle."""

    tri_indices: np.ndarray
    tri_uv: np.ndarray
    seed_tri: int
    seed_point: np.ndarray
    seed_normal: np.ndarray
    frame_u: np.ndarray
    frame_w: np.ndarray
    radius: float
    expected_sign: int
    report: dict


def _native_module():
    """Return ``_bpy._angelo_decal_unfold`` if compiled into this Angelo build, else None."""
    try:
        import _bpy  # type: ignore[import-not-found]
        return getattr(_bpy, "_angelo_decal_unfold", None)
    except Exception:
        return None


def _triangle_stretch(p0, p1, p2, q0, q1, q2):
    """Return ``(signed_area_2d, max_stretch, min_stretch)`` of the 3D->2D affine triangle map."""
    e1, e2 = p1 - p0, p2 - p0
    l1 = float(np.linalg.norm(e1))
    if l1 < 1e-18:
        return 0.0, 1e9, 0.0
    u1 = e1 / l1
    x2 = float(e2 @ u1)
    perp = e2 - x2 * u1
    y2 = float(np.linalg.norm(perp))
    if y2 < 1e-18:
        return 0.0, 1e9, 0.0

    du1, du2 = q1 - q0, q2 - q0
    area2 = 0.5 * float(du1[0] * du2[1] - du1[1] * du2[0])
    j00 = float(du1[0]) / l1
    j10 = float(du1[1]) / l1
    j01 = (float(du2[0]) - j00 * x2) / y2
    j11 = (float(du2[1]) - j10 * x2) / y2
    frob = j00 * j00 + j01 * j01 + j10 * j10 + j11 * j11
    det = abs(j00 * j11 - j01 * j10)
    disc = math.sqrt(max(frob * frob - 4.0 * det * det, 0.0))
    return area2, math.sqrt(max(0.5 * (frob + disc), 0.0)), math.sqrt(max(0.5 * (frob - disc), 0.0))


def _seg_origin_dist(a, b):
    """Exact 2D Euclidean distance from the origin (0, 0) to segment a--b."""
    dx, dy = float(b[0] - a[0]), float(b[1] - a[1])
    l2 = dx * dx + dy * dy
    if l2 < 1e-24:
        return math.hypot(float(a[0]), float(a[1]))
    t = max(0.0, min(1.0, -(float(a[0]) * dx + float(a[1]) * dy) / l2))
    return math.hypot(float(a[0]) + t * dx, float(a[1]) + t * dy)


def _tri_origin_dist(uv_t):
    """Exact 2D distance from origin (0, 0) to triangle ``uv_t`` ((3, 2)), 0 if origin lies inside."""
    a, b, c = uv_t[0], uv_t[1], uv_t[2]
    c0 = (b[0] - a[0]) * (-a[1]) - (b[1] - a[1]) * (-a[0])
    c1 = (c[0] - b[0]) * (-b[1]) - (c[1] - b[1]) * (-b[0])
    c2 = (a[0] - c[0]) * (-c[1]) - (a[1] - c[1]) * (-c[0])
    if (c0 >= 0.0 and c1 >= 0.0 and c2 >= 0.0) or (c0 <= 0.0 and c1 <= 0.0 and c2 <= 0.0):
        return 0.0
    return min(_seg_origin_dist(a, b), _seg_origin_dist(b, c), _seg_origin_dist(c, a))


def _unfold_python(triangles, adjacency, seed_tri, seed_point, frame_u, frame_w, expected_sign,
                   radius, max_angle_cos, crease_cos, max_region_tris):
    """Reference deterministic Dijkstra isometric triangle unfolding with cut-locus safety."""
    tri_normals = adjacency.tri_normals
    neighbor_tri = adjacency.neighbor_tri
    welded = adjacency.welded_vertices
    seed_normal = tri_normals[seed_tri]

    t0_rel = triangles[seed_tri] - seed_point
    t0_uv = np.column_stack((t0_rel @ frame_u, t0_rel @ frame_w))
    area0 = 0.5 * float(
        (t0_uv[1, 0] - t0_uv[0, 0]) * (t0_uv[2, 1] - t0_uv[0, 1])
        - (t0_uv[1, 1] - t0_uv[0, 1]) * (t0_uv[2, 0] - t0_uv[0, 0])
    )
    if not (math.isfinite(area0) and area0 * expected_sign > 1e-20):
        return (
            np.empty(0, dtype=np.int64),
            np.empty((0, 3, 2), dtype=np.float64),
            {"max_stretch": 1.0, "mean_stretch": 1.0, "stop_dist": 0.0, "flipped_dropped": 0, "seam_dropped": 0,
             "foldover": False, "chart_triangles": 0, "region_capped": False, "relaxed": False},
        )

    placed = {seed_tri: t0_uv}
    vertex_branches = {}
    for k in range(3):
        vid = int(welded[seed_tri, k])
        d = float(math.hypot(t0_uv[k, 0], t0_uv[k, 1]))
        w = 1.0 / ((d + 1e-6) ** 2)
        vertex_branches[vid] = [[float(t0_uv[k, 0]) * w, float(t0_uv[k, 1]) * w, w, d]]

    heap = []
    for e in range(3):
        nt = int(neighbor_tri[seed_tri, e])
        if 0 <= nt < len(triangles):
            sd = _seg_origin_dist(t0_uv[e], t0_uv[(e + 1) % 3])
            if math.isfinite(sd):
                heapq.heappush(heap, (sd, nt, seed_tri, e))

    flipped_dropped = seam_dropped = 0
    foldover = region_capped = False
    radius_limit = radius * 1.05
    stop_dist = radius_limit

    while heap:
        dist, tri, p_tri, p_edge = heapq.heappop(heap)
        if tri in placed:
            continue
        if len(placed) >= max_region_tris:
            region_capped = True
            stop_dist = min(stop_dist, dist)
            break

        n_parent, n_cur = tri_normals[p_tri], tri_normals[tri]
        if not (float(n_cur @ n_cur) >= 0.25):
            continue
        if not (float(n_parent @ n_cur) >= crease_cos):
            stop_dist = min(stop_dist, dist)
            continue
        if not (float(seed_normal @ n_cur) >= max_angle_cos):
            stop_dist = min(stop_dist, dist)
            continue

        pi_idx, pj_idx, po_idx = p_edge, (p_edge + 1) % 3, (p_edge + 2) % 3
        pi_3d, pj_3d = triangles[p_tri, pi_idx], triangles[p_tri, pj_idx]
        p_uv = placed[p_tri]
        qa, qb, qo = p_uv[pi_idx], p_uv[pj_idx], p_uv[po_idx]

        tri_pts = triangles[tri]
        ci = int(np.argmin(np.linalg.norm(tri_pts - pi_3d, axis=1)))
        cj = int(np.argmin(np.linalg.norm(tri_pts - pj_3d, axis=1)))
        if ci == cj:
            continue
        cc = 3 - ci - cj
        pc_3d = tri_pts[cc]

        e2d = qb - qa
        l_2d = float(math.hypot(float(e2d[0]), float(e2d[1])))
        l_3d = float(np.linalg.norm(pj_3d - pi_3d))
        if not (l_2d >= 1e-15 and l_3d >= 1e-15):
            continue
        e_hat = e2d / l_2d
        e_perp = np.array([-e_hat[1], e_hat[0]], dtype=np.float64)

        l_ac = float(np.linalg.norm(pc_3d - pi_3d))
        l_bc = float(np.linalg.norm(pc_3d - pj_3d))
        x = (l_3d * l_3d + l_ac * l_ac - l_bc * l_bc) / (2.0 * l_3d)
        h = math.sqrt(max(l_ac * l_ac - x * x, 0.0))
        scale_e = l_2d / l_3d
        side_p = 1.0 if float(e2d[0] * (qo[1] - qa[1]) - e2d[1] * (qo[0] - qa[0])) >= 0.0 else -1.0
        qc = qa + (x * scale_e) * e_hat - (side_p * h * scale_e) * e_perp
        if not (math.isfinite(float(qc[0])) and math.isfinite(float(qc[1]))):
            continue

        vid_c = int(welded[tri, cc])
        dc = math.hypot(float(qc[0]), float(qc[1]))
        tol = max(_BRANCH_COHERENCE * max(dc, max(l_3d, l_ac, l_bc, 1e-6)), 1e-4)
        branches = vertex_branches.get(vid_c)
        matched_branch = None
        pending_foldover = skip_new_branch = False
        if branches is not None:
            best_bd = float("inf")
            for br in branches:
                bd = math.hypot(float(qc[0]) - br[0] / br[2], float(qc[1]) - br[1] / br[2])
                if bd < best_bd:
                    best_bd, matched_branch = bd, br
            if best_bd <= tol and matched_branch is not None:
                w_new = 1.0 / ((dc + 1e-6) ** 2)
                qc_blend = np.array([
                    (matched_branch[0] + float(qc[0]) * w_new) / (matched_branch[2] + w_new),
                    (matched_branch[1] + float(qc[1]) * w_new) / (matched_branch[2] + w_new),
                ], dtype=np.float64)
                cand_uv = np.empty((3, 2), dtype=np.float64)
                cand_uv[ci], cand_uv[cj], cand_uv[cc] = qa, qb, qc_blend
                area_b, smax_b, smin_b = _triangle_stretch(
                    tri_pts[0], tri_pts[1], tri_pts[2], cand_uv[0], cand_uv[1], cand_uv[2]
                )
                if (math.isfinite(area_b) and area_b * expected_sign > 1e-20
                        and math.isfinite(smax_b) and math.isfinite(smin_b)
                        and smax_b <= _MAX_STRETCH and smin_b >= 1.0 / _MAX_STRETCH):
                    qc = qc_blend
                else:
                    matched_branch, skip_new_branch = None, True
            else:
                pending_foldover, matched_branch = True, None

        cur_uv = np.empty((3, 2), dtype=np.float64)
        cur_uv[ci], cur_uv[cj], cur_uv[cc] = qa, qb, qc
        area2, s_max, s_min = _triangle_stretch(tri_pts[0], tri_pts[1], tri_pts[2], cur_uv[0], cur_uv[1], cur_uv[2])
        if not (area2 * expected_sign > 1e-20):
            flipped_dropped += 1
            stop_dist = min(stop_dist, dist)
            continue
        if not (s_max <= _MAX_STRETCH and s_min >= 1.0 / _MAX_STRETCH):
            seam_dropped += 1
            stop_dist = min(stop_dist, dist)
            continue
        if not (_tri_origin_dist(cur_uv) <= radius_limit):
            continue

        w_new = 1.0 / ((dc + 1e-6) ** 2)
        if matched_branch is not None:
            matched_branch[0] += float(qc[0]) * w_new
            matched_branch[1] += float(qc[1]) * w_new
            matched_branch[2] += w_new
            matched_branch[3] = min(matched_branch[3], dc)
        elif not skip_new_branch:
            if pending_foldover:
                foldover = True
            entry = [float(qc[0]) * w_new, float(qc[1]) * w_new, w_new, dc]
            if branches is None:
                vertex_branches[vid_c] = [entry]
            else:
                branches.append(entry)

        placed[tri] = cur_uv
        for ne in range(3):
            nt = int(neighbor_tri[tri, ne])
            if 0 <= nt < len(triangles) and nt not in placed:
                sd = _seg_origin_dist(cur_uv[ne], cur_uv[(ne + 1) % 3])
                if math.isfinite(sd) and sd <= radius * 1.15:
                    heapq.heappush(heap, (sd, nt, tri, ne))

    tri_indices = np.array(sorted(placed.keys()), dtype=np.int64)
    tri_uv = np.array([placed[int(t)] for t in tri_indices], dtype=np.float64).reshape(-1, 3, 2)
    _a, smax, smin = chart_stretches(triangles[tri_indices], tri_uv)
    stretches = smax / np.maximum(smin, 1e-9) if len(tri_indices) else np.empty(0, dtype=np.float64)

    report = {
        "max_stretch": round(float(stretches.max()), 4) if len(stretches) else 1.0,
        "mean_stretch": round(float(stretches.mean()), 4) if len(stretches) else 1.0,
        "stop_dist": float(stop_dist),
        "flipped_dropped": int(flipped_dropped),
        "seam_dropped": int(seam_dropped),
        "foldover": bool(foldover),
        "chart_triangles": int(len(tri_indices)),
        "region_capped": bool(region_capped),
        "relaxed": False,
    }
    return tri_indices, tri_uv, report


def unfold_chart(triangles, box_to_world, max_angle=math.pi, crease_angle=math.radians(DEFAULT_CREASE_DEG),
                 margin=DEFAULT_MARGIN, adjacency=None, tri_vertices=None, seed_hint=None,
                 max_region_tris=MAX_REGION_TRIANGLES, force_python=False, relax=True, bounds=None):
    """Build a local unfolded 2D chart around ``box_to_world`` on ``triangles`` ((T, 3, 3) world).

    Returns an ``UnfoldChart`` or ``None`` if no valid seed surface is found under the box.
    """
    triangles = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    box_to_world = np.asarray(box_to_world, dtype=np.float64)
    if len(triangles) == 0 or not np.all(np.isfinite(box_to_world)):
        return None
    width = float(np.linalg.norm(box_to_world[:3, 0]))
    height = float(np.linalg.norm(box_to_world[:3, 1]))
    depth = float(np.linalg.norm(box_to_world[:3, 2]))
    if not (width > 1e-12 and height > 1e-12):
        return None
    radius = 0.5 * math.hypot(width, height) * (1.0 + max(0.0, float(margin)))
    if not (math.isfinite(radius) and radius > 0.0):
        return None

    # O(footprint) local subset adjacency for massive (>50k tri) meshes when no adjacency is cached.
    subset = None
    work_tris = triangles
    work_seed_hint = seed_hint
    if adjacency is None:
        if len(triangles) > LOCAL_ADJ_THRESHOLD:
            search_r = max(radius * 2.2, max(width, height, depth) * 2.5, 1e-3)
            subset, work_tris, adjacency = build_local_adjacency(
                triangles, tri_vertices, box_to_world[:3, 3], search_r, bounds=bounds
            )
            if len(work_tris) == 0:
                return None
            if work_seed_hint is not None:
                pos = np.nonzero(subset == int(work_seed_hint[0]))[0]
                work_seed_hint = (int(pos[0]), work_seed_hint[1]) if len(pos) else None
        else:
            adjacency = build_adjacency(triangles, tri_vertices=tri_vertices)

    max_angle_rad = min(max(float(max_angle), 0.0), math.pi)
    crease_rad = min(max(float(crease_angle), 0.0), math.pi)
    max_angle_cos = -2.0 if max_angle_rad >= math.pi - 1e-6 else (math.cos(max_angle_rad) - 1e-9)
    crease_cos = -2.0 if crease_rad >= math.pi - 1e-6 else (math.cos(crease_rad) - 1e-9)

    found = _find_seed_triangle(work_tris, adjacency.tri_normals, box_to_world, max_angle_cos, seed_hint=work_seed_hint)
    if found is None:
        return None
    seed_tri, seed_point = found
    seed_normal = adjacency.tri_normals[seed_tri]
    frame_u, frame_w, expected_sign = _seed_frame(box_to_world, seed_normal)

    native = None if force_python else _native_module()
    if native is not None and hasattr(native, "unfold"):
        try:
            idx_raw, uv_raw, report = native.unfold(
                np.ascontiguousarray(work_tris, dtype=np.float64),
                np.ascontiguousarray(adjacency.neighbor_tri, dtype=np.int64),
                np.ascontiguousarray(adjacency.tri_normals, dtype=np.float64),
                np.ascontiguousarray(adjacency.welded_vertices, dtype=np.int64),
                int(seed_tri),
                tuple(float(v) for v in seed_point),
                tuple(float(v) for v in frame_u),
                tuple(float(v) for v in frame_w),
                int(expected_sign),
                float(radius),
                float(max_angle_cos),
                float(crease_cos),
                int(max_region_tris),
            )
            if isinstance(idx_raw, (bytes, bytearray, memoryview)):
                tri_indices = np.frombuffer(idx_raw, dtype=np.int64).copy()
                tri_uv = np.frombuffer(uv_raw, dtype=np.float64).reshape(-1, 3, 2).copy()
            else:
                tri_indices = np.asarray(idx_raw, dtype=np.int64)
                tri_uv = np.asarray(uv_raw, dtype=np.float64).reshape(-1, 3, 2)
            report = dict(report)
            report.setdefault("relaxed", False)
        except (TypeError, ValueError, RuntimeError):
            tri_indices, tri_uv, report = _unfold_python(
                work_tris, adjacency, seed_tri, seed_point, frame_u, frame_w, expected_sign,
                radius, max_angle_cos, crease_cos, max_region_tris,
            )
    else:
        tri_indices, tri_uv, report = _unfold_python(
            work_tris, adjacency, seed_tri, seed_point, frame_u, frame_w, expected_sign,
            radius, max_angle_cos, crease_cos, max_region_tris,
        )

    if relax and len(tri_indices) > 1 and report.get("max_stretch", 1.0) > 1.005:
        tri_uv, r_max, r_mean, did_relax = relax_chart(
            work_tris, tri_indices, tri_uv, adjacency.welded_vertices,
            seed_tri, seed_point, expected_sign, foldover=bool(report.get("foldover")),
        )
        if did_relax:
            report["max_stretch"] = round(float(r_max), 4)
            report["mean_stretch"] = round(float(r_mean), 4)
            report["relaxed"] = True

    out_indices = subset[tri_indices] if subset is not None else tri_indices
    out_seed = int(subset[seed_tri]) if subset is not None else int(seed_tri)

    return UnfoldChart(
        tri_indices=out_indices,
        tri_uv=tri_uv,
        seed_tri=out_seed,
        seed_point=np.asarray(seed_point, dtype=np.float64),
        seed_normal=np.asarray(seed_normal, dtype=np.float64),
        frame_u=frame_u,
        frame_w=frame_w,
        radius=float(radius),
        expected_sign=int(expected_sign),
        report=report,
    )
