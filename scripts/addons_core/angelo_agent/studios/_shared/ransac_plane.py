# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic orientation-constrained RANSAC plane fitting & 2D component splitting (NO_NUMPY_OK).

Shared by LiDAR Scan-to-BIM, 3DGS shadow-catcher extraction, and VFX Matchmove ground-plane fitting.
"""

from __future__ import annotations

from collections import deque
import math


def _normalize3(v):
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n < 1e-12:
        return (0.0, 0.0, 1.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def classify_plane_orientation(normal, up=(0.0, 0.0, 1.0), *, angle_tol_deg: float = 10.0) -> str:
    """Classify a unit plane normal as ``FLOOR_CEILING``, ``WALL``, or ``SLOPED``."""
    nx, ny, nz = _normalize3(normal)
    ux, uy, uz = _normalize3(up)
    dot = abs(nx * ux + ny * uy + nz * uz)
    cos_tol = math.cos(math.radians(float(angle_tol_deg)))
    sin_tol = math.sin(math.radians(float(angle_tol_deg)))
    if dot >= cos_tol:
        return "HORIZONTAL"
    if dot <= sin_tol:
        return "WALL"
    return "SLOPED"


def plane_basis(normal):
    """Return an orthonormal right-handed ``(u, v, n)`` basis for a plane with unit normal ``n``."""
    nx, ny, nz = _normalize3(normal)
    ref = (1.0, 0.0, 0.0) if abs(nx) < 0.85 else (0.0, 1.0, 0.0)
    # u = normalize(ref x n)
    ux = ref[1] * nz - ref[2] * ny
    uy = ref[2] * nx - ref[0] * nz
    uz = ref[0] * ny - ref[1] * nx
    u = _normalize3((ux, uy, uz))
    # v = n x u
    vx = ny * u[2] - nz * u[1]
    vy = nz * u[0] - nx * u[2]
    vz = nx * u[1] - ny * u[0]
    v = _normalize3((vx, vy, vz))
    return u, v, (nx, ny, nz)


def split_plane_2d_components(pts_3d, origin, normal, *, cell_m: float = 0.25, min_points: int = 20):
    """Split coplanar 3D points into spatially connected 2D occupancy components so disjoint walls stay separate."""
    import numpy as np

    pts = np.asarray(pts_3d, dtype=np.float64).reshape(-1, 3)
    if len(pts) < min_points:
        return []
    u, v, _n = plane_basis(normal)
    orig = np.asarray(origin, dtype=np.float64)
    u_arr = np.asarray(u, dtype=np.float64)
    v_arr = np.asarray(v, dtype=np.float64)
    rel = pts - orig[None, :]
    pu = rel @ u_arr
    pv = rel @ v_arr
    span_u = max(float(pu.max() - pu.min()), 1e-3)
    span_v = max(float(pv.max() - pv.min()), 1e-3)
    est_spacing = math.sqrt((span_u * span_v) / max(float(len(pts)), 1.0))
    step = min(max(float(cell_m), 1.8 * est_spacing), 0.75)
    cu = np.floor(pu / step).astype(np.int64)
    cv = np.floor(pv / step).astype(np.int64)

    cell_to_idx: dict[tuple[int, int], list[int]] = {}
    for idx, (gx, gy) in enumerate(zip(cu.tolist(), cv.tolist())):
        cell_to_idx.setdefault((gx, gy), []).append(idx)

    visited = set()
    components = []
    for cell in sorted(cell_to_idx.keys()):
        if cell in visited:
            continue
        q = deque([cell])
        visited.add(cell)
        comp_cells = []
        comp_indices = []
        while q:
            cx, cy = q.popleft()
            comp_cells.append((cx, cy))
            comp_indices.extend(cell_to_idx[(cx, cy)])
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nb = (cx + dx, cy + dy)
                    if nb in cell_to_idx and nb not in visited:
                        visited.add(nb)
                        q.append(nb)
        if len(comp_indices) >= int(min_points):
            idx_arr = np.asarray(sorted(comp_indices), dtype=np.int64)
            u_sub = pu[idx_arr]
            v_sub = pv[idx_arr]
            bbox_area = max(float(u_sub.max() - u_sub.min()), 1e-4) * max(float(v_sub.max() - v_sub.min()), 1e-4)
            area_m2 = min(bbox_area, float(len(comp_cells)) * step * step)
            components.append({
                "indices": idx_arr,
                "u_min": float(u_sub.min()),
                "u_max": float(u_sub.max()),
                "v_min": float(v_sub.min()),
                "v_max": float(v_sub.max()),
                "area_m2": area_m2,
                "point_count": int(len(idx_arr)),
            })
    components.sort(key=lambda c: (-c["area_m2"], -c["point_count"]))
    return components


def fit_plane_svd_np(pts_3d):
    """Exact total-least-squares plane fit via SVD on ``(N, 3)`` points -> ``(centroid, normal, rms)``."""
    import numpy as np

    pts = np.asarray(pts_3d, dtype=np.float64).reshape(-1, 3)
    if len(pts) < 3:
        raise ValueError("Need at least 3 points to fit a plane")
    centroid = pts.mean(axis=0)
    centered = pts - centroid[None, :]
    _u, _s, vt = np.linalg.svd(centered, full_matrices=False)
    normal = vt[-1]
    nrm = float(np.linalg.norm(normal))
    if nrm < 1e-12:
        normal = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        normal = normal / nrm
    if normal[2] < 0.0 or (abs(normal[2]) < 1e-6 and (normal[1] < 0.0 or (abs(normal[1]) < 1e-6 and normal[0] < 0.0))):
        normal = -normal
    dists = np.abs(centered @ normal)
    rms = float(np.sqrt(np.mean(dists * dists)))
    return centroid, normal, rms


def ransac_fit_plane_np(
    pts_3d,
    *,
    dist_thresh_m: float = 0.03,
    iterations: int = 200,
    seed: int = 7,
    orientation: str = "ANY",
    up=(0.0, 0.0, 1.0),
    angle_tol_deg: float = 8.0,
):
    """Deterministic RANSAC single-plane fitter with optional ``HORIZONTAL``/``WALL``/``ANY`` constraint."""
    import numpy as np

    pts = np.asarray(pts_3d, dtype=np.float64).reshape(-1, 3)
    n = len(pts)
    if n < 3:
        return None
    rng = np.random.default_rng(int(seed))
    orient = str(orientation or "ANY").upper()
    up_v = np.asarray(_normalize3(up), dtype=np.float64)
    cos_tol = math.cos(math.radians(float(angle_tol_deg)))
    sin_tol = math.sin(math.radians(float(angle_tol_deg)))
    thresh = max(float(dist_thresh_m), 1e-5)

    best_mask = None
    best_count = 0
    for _ in range(max(10, int(iterations))):
        idx = rng.choice(n, size=3, replace=False)
        p0, p1, p2 = pts[idx[0]], pts[idx[1]], pts[idx[2]]
        cross = np.cross(p1 - p0, p2 - p0)
        cn = float(np.linalg.norm(cross))
        if cn < 1e-9:
            continue
        nrm = cross / cn
        if orient == "HORIZONTAL" and abs(float(np.dot(nrm, up_v))) < cos_tol:
            continue
        if orient == "WALL" and abs(float(np.dot(nrm, up_v))) > sin_tol:
            continue
        dists = np.abs((pts - p0[None, :]) @ nrm)
        mask = dists <= thresh
        cnt = int(mask.sum())
        if cnt > best_count:
            best_count = cnt
            best_mask = mask

    if best_mask is None or best_count < 3:
        return None
    centroid, normal, rms = fit_plane_svd_np(pts[best_mask])
    # Re-evaluate inliers against SVD-refined plane
    dists = np.abs((pts - centroid[None, :]) @ normal)
    mask = dists <= thresh
    if int(mask.sum()) >= 3:
        centroid, normal, rms = fit_plane_svd_np(pts[mask])
    return {
        "centroid": centroid,
        "normal": normal,
        "rms_m": rms,
        "inlier_mask": mask,
        "inlier_count": int(mask.sum()),
        "inlier_ratio": float(mask.sum()) / float(n),
        "orientation": classify_plane_orientation(normal, up=up, angle_tol_deg=angle_tol_deg),
    }


def extract_multi_planes_np(
    pts_3d,
    *,
    max_planes: int = 8,
    dist_thresh_m: float = 0.035,
    min_inliers: int = 30,
    min_area_m2: float = 0.25,
    cell_m: float = 0.2,
    iterations: int = 180,
    seed: int = 7,
    constrain_arch: bool = True,
    angle_tol_deg: float = 8.0,
):
    """Iterative orientation-constrained RANSAC extracting separated Floor, Ceiling, and Wall planes."""
    import numpy as np

    pts = np.asarray(pts_3d, dtype=np.float64).reshape(-1, 3)
    n_total = len(pts)
    if n_total < min_inliers:
        return []

    z_min, z_max = float(pts[:, 2].min()), float(pts[:, 2].max())
    z_mid = 0.5 * (z_min + z_max)
    remaining = np.arange(n_total, dtype=np.int64)
    planes = []
    # Try horizontal first (floor/ceiling), then walls, then any remaining dominant planes.
    schedule = (
        ["HORIZONTAL", "HORIZONTAL"] + ["WALL"] * max(1, int(max_planes) - 2)
        if constrain_arch
        else ["ANY"] * int(max_planes)
    )

    for step_idx, orient in enumerate(schedule):
        if len(planes) >= int(max_planes) or len(remaining) < int(min_inliers):
            break
        fit = ransac_fit_plane_np(
            pts[remaining],
            dist_thresh_m=dist_thresh_m,
            iterations=iterations,
            seed=int(seed) + step_idx * 97,
            orientation=orient,
            angle_tol_deg=angle_tol_deg,
        )
        if fit is None or fit["inlier_count"] < int(min_inliers):
            continue
        inlier_local = np.flatnonzero(fit["inlier_mask"])
        inlier_global = remaining[inlier_local]
        comps = split_plane_2d_components(
            pts[inlier_global], fit["centroid"], fit["normal"],
            cell_m=cell_m, min_points=max(10, int(min_inliers) // 2),
        )
        accepted_global = []
        for comp in comps:
            if comp["area_m2"] < float(min_area_m2):
                continue
            g_idx = inlier_global[comp["indices"]]
            c_cent, c_nrm, c_rms = fit_plane_svd_np(pts[g_idx])
            raw_cls = classify_plane_orientation(c_nrm, angle_tol_deg=angle_tol_deg)
            if raw_cls == "HORIZONTAL":
                pclass = "FLOOR" if float(c_cent[2]) <= z_mid else "CEILING"
            else:
                pclass = raw_cls
            u, v, n = plane_basis(c_nrm)
            # Re-project component points onto refitted per-component (c_cent, u, v) frame so corners are exact!
            u_vec = np.asarray(u, dtype=np.float64)
            v_vec = np.asarray(v, dtype=np.float64)
            rel_c = pts[g_idx] - c_cent[None, :]
            cu_loc = rel_c @ u_vec
            cv_loc = rel_c @ v_vec
            u_lo, u_hi = float(cu_loc.min()), float(cu_loc.max())
            v_lo, v_hi = float(cv_loc.min()), float(cv_loc.max())
            corners = []
            for uu, vv in ((u_lo, v_lo), (u_hi, v_lo), (u_hi, v_hi), (u_lo, v_hi)):
                p = c_cent + uu * u_vec + vv * v_vec
                corners.append([round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5)])
            planes.append({
                "plane_id": f"plane_{len(planes) + 1:02d}",
                "class": pclass,
                "centroid": [round(float(x), 5) for x in c_cent],
                "normal": [round(float(x), 6) for x in n],
                "u_axis": [round(float(x), 6) for x in u],
                "v_axis": [round(float(x), 6) for x in v],
                "extent_u_m": round(u_hi - u_lo, 4),
                "extent_v_m": round(v_hi - v_lo, 4),
                "area_m2": round(float(comp["area_m2"]), 4),
                "rms_mm": round(float(c_rms) * 1000.0, 3),
                "point_count": int(comp["point_count"]),
                "corners": corners,
            })
            accepted_global.append(g_idx)
            if len(planes) >= int(max_planes):
                break
        if accepted_global:
            used = np.concatenate(accepted_global)
            keep_mask = np.ones(len(remaining), dtype=bool)
            # Mark accepted indices via sorted search
            used_sorted = np.sort(used)
            pos = np.searchsorted(used_sorted, remaining)
            in_used = (pos < len(used_sorted)) & (used_sorted[np.minimum(pos, len(used_sorted) - 1)] == remaining)
            keep_mask[in_used] = False
            remaining = remaining[keep_mask]
        else:
            # Drop the matched points anyway so we don't stall on tiny shards
            remaining = remaining[~fit["inlier_mask"]]

    return planes


__all__ = (
    "classify_plane_orientation",
    "extract_multi_planes_np",
    "fit_plane_svd_np",
    "plane_basis",
    "ransac_fit_plane_np",
    "split_plane_2d_components",
)
