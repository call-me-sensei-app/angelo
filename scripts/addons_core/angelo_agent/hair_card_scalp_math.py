# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Head-Unit (HU) Scalp Chart, 8-Control Hairline & Progressive Root Sampling (zero bpy).

Establishes an orientation/scale-invariant cranial coordinate system (HU = chin-to-crown height),
builds a 128x64 median-filtered radial cranial heightfield R(az, el) excluding ears/neck/jaw,
computes exact scalp barycentric bindings and ear/neck/shoulder collision proxies, and generates
density-stable progressive roots for all anatomical zones and fade contours.
"""

import base64
import json
import math

import numpy as np

from .mesh_to_hair_facial_math import estimate_head_frame
from .mesh_to_hair_field import _tri_geometry
from .mesh_to_hair_split import SpatialGrid3D

# Default hairline elevation curve (degrees in cranial frame, az=0 front/+forward, +-90 ears, 180 nape).
_BASE_HAIRLINE_KNOTS = (
    (0.0, 26.0, "forehead"),
    (44.0, 14.0, "temple_R"),
    (74.0, -8.0, "sideburn_R"),
    (112.0, -18.0, "ear_back_R"),
    (180.0, -34.0, "nape"),
    (248.0, -18.0, "ear_back_L"),
    (286.0, -8.0, "sideburn_L"),
    (316.0, 14.0, "temple_L"),
)

ZONE_AZ_RANGES = {
    "forehead": (-42.0, 42.0),
    "temple_R": (32.0, 74.0),
    "temple_L": (-74.0, -32.0),
    "sideburn_R": (60.0, 96.0),
    "sideburn_L": (-96.0, -60.0),
    "ear_back_R": (94.0, 136.0),
    "ear_back_L": (-136.0, -94.0),
    "nape": (132.0, 228.0),
    "crown": (-180.0, 180.0),
}


def _median_filter_periodic_2d(grid, k_az=3, k_el=3):
    """Pure-NumPy 2D median filter periodic along azimuth axis 1 and clamped along elevation axis 0."""
    n_el, n_az = grid.shape
    pad_el = k_el // 2
    pad_az = k_az // 2
    g = np.pad(grid, ((pad_el, pad_el), (0, 0)), mode="edge")
    g = np.pad(g, ((0, 0), (pad_az, pad_az)), mode="wrap")
    stack = []
    for dy in range(k_el):
        for dx in range(k_az):
            stack.append(g[dy:dy + n_el, dx:dx + n_az])
    return np.median(np.stack(stack, axis=0), axis=0).astype(np.float64)


def _dir_from_az_el(az_deg, el_deg):
    """Return unit direction(s) in head-local (right, forward, up) coords for az (0=front, 90=right) & el."""
    az = np.deg2rad(az_deg)
    el = np.deg2rad(el_deg)
    ce = np.cos(el)
    dx, dy, dz = np.broadcast_arrays(ce * np.sin(az), ce * np.cos(az), np.sin(el))
    return np.stack([dx, dy, dz], axis=-1)


def hairline_elevation_deg(az_deg, hairline_cfg=None, *, drop_behind_ear=0.0):
    """Evaluate smooth periodic 8-control hairline elevation curve ``el_min(az)`` in degrees."""
    cfg = dict(hairline_cfg or {})
    az_arr = np.asarray(az_deg, dtype=np.float64) % 360.0
    knot_az = np.array([k[0] for k in _BASE_HAIRLINE_KNOTS], dtype=np.float64)
    # Each hairline control shifts elevation in HU (~70 deg per 1.0 HU offset).
    knot_el = np.array(
        [k[1] + float(cfg.get(k[2], 0.0)) * 70.0 for k in _BASE_HAIRLINE_KNOTS],
        dtype=np.float64,
    )
    # Wrap endpoints for smooth C1 periodic cosine interpolation.
    k_az_ext = np.concatenate([[knot_az[-1] - 360.0], knot_az, [knot_az[0] + 360.0]])
    k_el_ext = np.concatenate([[knot_el[-1]], knot_el, [knot_el[0]]])
    idx = np.clip(np.searchsorted(k_az_ext, az_arr, side="right") - 1, 0, len(k_az_ext) - 2)
    t = (az_arr - k_az_ext[idx]) / np.maximum(k_az_ext[idx + 1] - k_az_ext[idx], 1e-6)
    s = 0.5 - 0.5 * np.cos(math.pi * np.clip(t, 0.0, 1.0))
    el_min = k_el_ext[idx] * (1.0 - s) + k_el_ext[idx + 1] * s

    # Optional realistic dropped behind-ear fade contour (taper fades drop lower behind the ears/occiput).
    drop = float(drop_behind_ear or 0.0)
    if abs(drop) > 1e-5:
        az_s = ((az_arr + 180.0) % 360.0) - 180.0  # [-180, 180]
        back_mask = np.clip((np.abs(az_s) - 70.0) / 55.0, 0.0, 1.0)
        back_w = back_mask * back_mask * (3.0 - 2.0 * back_mask)
        # Slight organic wave so taper fade contour never reads as a laser line.
        wave = 1.8 * np.sin(np.deg2rad(az_arr * 3.0 + 17.0))
        el_min = el_min - drop * 65.0 * back_w + wave * min(1.0, abs(drop) * 4.0)
    return el_min


def signed_hairline_distance(az_deg, el_deg, hairline_cfg=None, *, drop_behind_ear=0.0):
    """Signed distance ``h`` inside scalp in HU (~0 at hairline, ~0.7..1.0 at crown apex)."""
    el_min = hairline_elevation_deg(az_deg, hairline_cfg, drop_behind_ear=drop_behind_ear)
    # 1.0 HU corresponds roughly to 110 deg of cranial arc from hairline to crown.
    return (np.asarray(el_deg, dtype=np.float64) - el_min) / 110.0


def build_scalp_chart(head_verts, head_tris, *, facing_axis="AUTO", hairline_cfg=None, n_az=96, n_el=48):
    """Build orientation/scale-invariant HU cranial scalp chart + collision proxies from any head/body mesh."""
    hv = np.asarray(head_verts, dtype=np.float64)
    ht = np.asarray(head_tris, dtype=np.int32)
    if len(hv) < 4 or len(ht) < 2:
        raise ValueError("build_scalp_chart: head mesh must have at least 4 vertices and 2 triangles")

    frame = estimate_head_frame(hv, ht, facing_axis=facing_axis)
    origin = np.asarray(frame["origin"], dtype=np.float64)
    right = np.asarray(frame["right"], dtype=np.float64)
    fwd = np.asarray(frame["forward"], dtype=np.float64)
    up = np.asarray(frame["up"], dtype=np.float64)
    head_w = float(max(frame["head_w"], 1e-4))
    head_h = float(max(frame["head_h"], head_w * 1.05))
    hu = float(head_h)  # 1.0 HU = head height (chin-to-crown scale invariant unit!)

    # Project vertices + triangle centroids & edge midpoints into head-local basis so sparse
    # back-of-head quads populate every radial chart cell densely (never leaving holes at r_ell!).
    tri_v = hv[ht]
    surf_pts_w = np.vstack([
        hv,
        tri_v.mean(axis=1),
        0.5 * (tri_v[:, 0] + tri_v[:, 1]),
        0.5 * (tri_v[:, 1] + tri_v[:, 2]),
        0.5 * (tri_v[:, 2] + tri_v[:, 0]),
    ])
    rel_v = surf_pts_w - origin[None, :]
    loc_v = np.column_stack([rel_v @ right, rel_v @ fwd, rel_v @ up])
    # Restrict radial sampling strictly to the cranium (excludes neck/shoulders on full-body meshes!).
    cran_mask = (loc_v[:, 2] >= -0.58 * hu) & (np.hypot(loc_v[:, 0], loc_v[:, 1]) <= 0.72 * hu)
    cran_pts = loc_v[cran_mask] if np.count_nonzero(cran_mask) >= 16 else loc_v

    # Recenter cranial origin using the UPPER DOME midpoint (above brow), NEVER vertex median!
    # Realistic human heads pack 5x more vertices in eyes/nose/lips, which pulls raw median ~5cm into the face.
    z_top = float(np.percentile(cran_pts[:, 2], 99.5))
    dome_pts = cran_pts[cran_pts[:, 2] >= z_top - 0.36 * hu]
    if len(dome_pts) < 16:
        dome_pts = cran_pts
    cx_dome = 0.5 * (float(np.percentile(dome_pts[:, 0], 2.0)) + float(np.percentile(dome_pts[:, 0], 98.0)))
    cy_dome = 0.5 * (float(np.percentile(dome_pts[:, 1], 2.0)) + float(np.percentile(dome_pts[:, 1], 98.0)))
    z_mid = z_top - 0.38 * hu
    c_local = np.array([cx_dome, cy_dome, z_mid], dtype=np.float64)
    c_world = origin + c_local[0] * right + c_local[1] * fwd + c_local[2] * up
    pts_c = cran_pts - c_local[None, :]

    r_pts = np.linalg.norm(pts_c, axis=1)
    good_r = (r_pts > 0.12 * hu) & (r_pts < 0.78 * hu)
    pts_g = pts_c[good_r] if np.count_nonzero(good_r) >= 12 else pts_c
    r_g = np.linalg.norm(pts_g, axis=1)
    az_g = np.rad2deg(np.arctan2(pts_g[:, 0], pts_g[:, 1])) % 360.0
    el_g = np.rad2deg(np.arcsin(np.clip(pts_g[:, 2] / np.maximum(r_g, 1e-6), -1.0, 1.0)))

    # Bin cranial radii into (n_el, n_az) grid using outer skull envelope, rejecting only protruding ears.
    el_min_g, el_max_g = -50.0, 90.0
    el_edges = np.linspace(el_min_g, el_max_g, n_el + 1)
    az_edges = np.linspace(0.0, 360.0, n_az + 1)
    el_centers = 0.5 * (el_edges[:-1] + el_edges[1:])
    az_centers = 0.5 * (az_edges[:-1] + az_edges[1:])

    # Smooth ellipsoid fallback radius in HU measured from upper dome (immune to nose/jaw/face density).
    dome_c = dome_pts - c_local[None, :]
    rx_est = max(0.24 * hu, 0.5 * (float(np.percentile(dome_c[:, 0], 98.0)) - float(np.percentile(dome_c[:, 0], 2.0))))
    ry_est = max(0.26 * hu, 0.5 * (float(np.percentile(dome_c[:, 1], 98.0)) - float(np.percentile(dome_c[:, 1], 2.0))))
    rz_est = max(0.28 * hu, z_top - z_mid)
    ell_dirs = _dir_from_az_el(az_centers[None, :], el_centers[:, None])
    denom = np.sqrt(
        (ell_dirs[:, :, 0] / max(rx_est, 1e-4)) ** 2
        + (ell_dirs[:, :, 1] / max(ry_est, 1e-4)) ** 2
        + (ell_dirs[:, :, 2] / max(rz_est, 1e-4)) ** 2
    )
    r_ell = 1.0 / np.maximum(denom, 1e-6)
    r_grid = r_ell.copy()

    # Populate observed skull surface per cell using outer hull max; reject ONLY protruding ears in ear zone.
    iz = np.clip(np.floor((el_g - el_min_g) / (el_max_g - el_min_g) * n_el).astype(np.int32), 0, n_el - 1)
    ia = np.clip(np.floor(az_g / 360.0 * n_az).astype(np.int32), 0, n_az - 1)
    r_max = np.zeros((n_el, n_az), dtype=np.float64)
    r_cnt = np.zeros((n_el, n_az), dtype=np.float64)
    ell_at_pt = r_ell[iz, ia]
    az_signed = ((az_g + 180.0) % 360.0) - 180.0
    in_ear_zone = (np.abs(az_signed) >= 58.0) & (np.abs(az_signed) <= 124.0) & (el_g >= -26.0) & (el_g <= 22.0)
    no_ear = np.where(in_ear_zone, r_g <= ell_at_pt * 1.12, r_g <= ell_at_pt * 1.55)
    np.maximum.at(r_max, (iz[no_ear], ia[no_ear]), r_g[no_ear])
    np.add.at(r_cnt, (iz[no_ear], ia[no_ear]), 1.0)
    obs = r_cnt > 0.5
    r_grid[obs] = np.maximum(r_max[obs], r_ell[obs] * 0.90)
    # Propagate observed skull radii into any sparse unobserved cells before mild smoothing.
    filled = obs.copy()
    for _ in range(5):
        if np.all(filled):
            break
        num = np.zeros_like(r_grid)
        den = np.zeros_like(r_grid)
        for de in (-1, 0, 1):
            for da in (-1, 0, 1):
                if de == 0 and da == 0:
                    continue
                rg_s = np.roll(r_grid, shift=da, axis=1)
                fl_s = np.roll(filled, shift=da, axis=1)
                if de == -1:
                    rg_s = np.vstack([rg_s[:1], rg_s[:-1]])
                    fl_s = np.vstack([fl_s[:1], fl_s[:-1]])
                elif de == 1:
                    rg_s = np.vstack([rg_s[1:], rg_s[-1:]])
                    fl_s = np.vstack([fl_s[1:], fl_s[-1:]])
                num += np.where(fl_s, rg_s, 0.0)
                den += fl_s.astype(np.float64)
        upd = (~filled) & (den > 0.5)
        r_grid[upd] = num[upd] / den[upd]
        filled |= upd
    r_med = _median_filter_periodic_2d(r_grid, k_az=3, k_el=3)
    r_grid = np.maximum(r_med, r_grid * 0.995)
    r_grid[-1, :] = float(np.max(r_grid[-2:, :]))

    # Confidence heuristic: fraction of upper hemisphere cells backed by actual head geometry.
    upper_rows = el_centers >= 0.0
    obs_frac = float(np.mean(obs[upper_rows])) if np.any(upper_rows) else 0.0
    aspect_ok = 0.55 <= (rx_est / max(ry_est, 1e-4)) <= 1.55
    confidence = round(float(np.clip(0.55 + 0.45 * min(1.0, obs_frac * 2.4) - (0.0 if aspect_ok else 0.25), 0.2, 0.99)), 3)

    # Build ear, neck & shoulder collision proxies in head-local HU coordinates so hair drapes cleanly!
    ear_r = max(rx_est, 0.30 * hu)
    ear_proxies = [
        {"center": np.array([ear_r * 1.02, -0.02 * hu, -0.06 * hu]), "radii": np.array([0.09 * hu, 0.11 * hu, 0.14 * hu]), "label": "ear_right"},
        {"center": np.array([-ear_r * 1.02, -0.02 * hu, -0.06 * hu]), "radii": np.array([0.09 * hu, 0.11 * hu, 0.14 * hu]), "label": "ear_left"},
    ]
    neck_proxy = {"center": np.array([0.0, -0.05 * hu, -0.52 * hu]), "radii": np.array([0.23 * hu, 0.24 * hu, 0.28 * hu]), "label": "neck"}
    shoulder_proxy = {"center": np.array([0.0, -0.04 * hu, -0.92 * hu]), "radii": np.array([0.78 * hu, 0.34 * hu, 0.26 * hu]), "label": "shoulders"}

    # Precompute head collision points & outward normals (vote flip on cranial triangles ONLY so full-body meshes stay exact!).
    t_cent, t_nrm, _t_area = _tri_geometry(hv, ht)
    rad_t = t_cent - c_world[None, :]
    near_t = np.linalg.norm(rad_t, axis=1) <= 2.4 * hu
    if np.count_nonzero(near_t) < 12:
        near_t = np.ones(len(t_cent), dtype=bool)
    cran_t = np.linalg.norm(rad_t, axis=1) <= 0.85 * hu
    vote_mask = cran_t if np.count_nonzero(cran_t) >= 12 else near_t
    if float(np.mean(np.einsum("ij,ij->i", t_nrm[vote_mask], rad_t[vote_mask]))) < 0.0:
        t_nrm = -t_nrm
    col_pts = t_cent[near_t]
    col_nrms = t_nrm[near_t]
    col_grid = SpatialGrid3D(col_pts)

    return {
        "origin": c_world,
        "right": right,
        "forward": fwd,
        "up": up,
        "basis": np.stack([right, fwd, up], axis=1),  # columns = local axes in world space
        "hu": hu,
        "head_w": head_w,
        "ellipsoid_radii": np.array([rx_est, ry_est, rz_est], dtype=np.float64),
        "r_grid": r_grid,
        "az_centers": az_centers,
        "el_centers": el_centers,
        "el_min_g": el_min_g,
        "el_max_g": el_max_g,
        "hairline_cfg": dict(hairline_cfg or {}),
        "confidence": confidence,
        "ear_proxies": ear_proxies,
        "neck_proxy": neck_proxy,
        "shoulder_proxy": shoulder_proxy,
        "head_verts": hv,
        "head_tris": ht,
        "col_pts": col_pts,
        "col_nrms": col_nrms,
        "col_grid": col_grid,
    }


def eval_chart_radius(chart, az_deg, el_deg):
    """Bilinearly interpolate radial scalp heightfield ``R(az, el)`` in world units."""
    r_grid = chart["r_grid"]
    n_el, n_az = r_grid.shape
    az = ((np.asarray(az_deg, dtype=np.float64) % 360.0) / 360.0 * n_az - 0.5) % n_az
    el_step = (chart["el_max_g"] - chart["el_min_g"]) / float(n_el)
    el_n = (np.asarray(el_deg, dtype=np.float64) - (chart["el_min_g"] + 0.5 * el_step)) / max(el_step, 1e-6)
    el_c = np.clip(el_n, 0.0, n_el - 1.0001)
    ia0 = np.floor(az).astype(np.int32) % n_az
    ia1 = (ia0 + 1) % n_az
    fa = az - np.floor(az)
    ie0 = np.floor(el_c).astype(np.int32)
    ie1 = np.minimum(ie0 + 1, n_el - 1)
    fe = el_c - ie0
    r00 = r_grid[ie0, ia0]
    r01 = r_grid[ie0, ia1]
    r10 = r_grid[ie1, ia0]
    r11 = r_grid[ie1, ia1]
    return (r00 * (1.0 - fa) + r01 * fa) * (1.0 - fe) + (r10 * (1.0 - fa) + r11 * fa) * fe


def local_to_world(chart, pts_local):
    """Convert head-local coordinates (x=right, y=forward, z=up) to world-space XYZ."""
    return chart["origin"][None, :] + np.asarray(pts_local, dtype=np.float64) @ chart["basis"].T


def world_to_local(chart, pts_world):
    """Convert world-space XYZ into head-local coordinates (x=right, y=forward, z=up)."""
    return (np.asarray(pts_world, dtype=np.float64) - chart["origin"][None, :]) @ chart["basis"]


def chart_to_world(chart, az_deg, el_deg, offset_hu=0.0):
    """Map scalp chart ``(az_deg, el_deg, offset_hu)`` -> ``(world_pts, outward_world_normals)``."""
    d_loc = _dir_from_az_el(az_deg, el_deg)
    r = eval_chart_radius(chart, az_deg, el_deg) + np.asarray(offset_hu, dtype=np.float64) * chart["hu"]
    p_loc = d_loc * r[..., None]
    p_w = chart["origin"] + p_loc @ chart["basis"].T
    # Ellipsoid-weighted outward normal in world space
    rad = chart["ellipsoid_radii"]
    n_loc = p_loc / np.maximum(rad * rad, 1e-8)
    nl = np.linalg.norm(n_loc, axis=-1, keepdims=True)
    n_loc = n_loc / np.maximum(nl, 1e-8)
    n_w = n_loc @ chart["basis"].T
    return p_w, n_w


def _zone_az_mask(az_deg, zones):
    if not zones:
        return np.ones(len(az_deg), dtype=bool)
    az_s = ((np.asarray(az_deg, dtype=np.float64) + 180.0) % 360.0) - 180.0
    az_p = np.asarray(az_deg, dtype=np.float64) % 360.0
    mask = np.zeros(len(az_deg), dtype=bool)
    for z in zones:
        rng_pair = ZONE_AZ_RANGES.get(str(z))
        if rng_pair is None:
            raise ValueError(f"Unknown scalp zone '{z}'; allowed: {', '.join(sorted(ZONE_AZ_RANGES))}")
        lo, hi = rng_pair
        if hi > 180.0:
            mask |= (az_p >= lo) & (az_p <= hi)
        else:
            mask |= (az_s >= lo) & (az_s <= hi)
    return mask


def sample_scalp_roots(chart, region_cfg, count, seed, *, rows=0, asymmetry=0.28):
    """Density-stable progressive root sampling in scalp chart ``(az_deg, el_deg, h, row_frac)``.

    Uses deterministic golden-ratio quasi-random ordering keyed by ``(seed, card_idx)`` so
    raising/lowering ``count`` smoothly adds or removes cards without reshuffling existing locks.
    When ``rows >= 2``, arranges roots on shingled contour rows from hairline toward crown.
    """
    n = max(1, int(count))
    reg = dict(region_cfg or {})
    hl_cfg = chart["hairline_cfg"]
    drop = float(reg.get("drop_behind_ear", 0.0))
    band = reg.get("band") or [0.0, None]
    h_lo = float(band[0])
    h_hi = 1.05 if band[1] is None else float(band[1])
    zones = reg.get("zones")
    rng = np.random.default_rng(int(seed))
    asym = float(np.clip(asymmetry, 0.0, 1.0))

    # Golden-ratio progressive sequence gives stable card IDs as density changes!
    phi1 = 0.6180339887498949
    phi2 = 0.7548776662466927
    off1 = float(rng.random())
    off2 = float(rng.random())

    az_out, el_out, h_out, row_out = [], [], [], []
    # Oversample candidate pool when zone/band filters apply.
    cand_n = max(n * 8, 256)
    idx_seq = np.arange(cand_n, dtype=np.float64)

    if int(rows) >= 2:
        # Shingled contour rows: distribute progressively across rows from lower band to upper band.
        n_rows = int(rows)
        row_ids = (np.arange(cand_n, dtype=np.int32) % n_rows)
        row_u = (row_ids.astype(np.float64) + 0.5) / float(n_rows)
        # Mild jitter per row so shingle tiers stagger naturally.
        u_az = (off1 + idx_seq * phi1) % 1.0
        u_jit = ((off2 + idx_seq * phi2) % 1.0 - 0.5) * (0.45 / float(n_rows))
        cand_az = u_az * 360.0
        el_min = hairline_elevation_deg(cand_az, hl_cfg, drop_behind_ear=drop)
        # Max elevation for this azimuth is 86 deg (avoid exact 90-deg pole singularity!).
        h_max_az = np.maximum(0.08, (86.0 - el_min) / 110.0)
        eff_hi = np.minimum(h_hi, h_max_az)
        eff_lo = np.minimum(h_lo, eff_hi - 0.01)
        cand_h = eff_lo + np.clip(row_u + u_jit, 0.0, 1.0) * (eff_hi - eff_lo)
        cand_el = np.clip(el_min + cand_h * 110.0, -45.0, 86.0)
        cand_row = row_u
    else:
        u1 = (off1 + idx_seq * phi1) % 1.0
        u2 = (off2 + idx_seq * phi2) % 1.0
        cand_az = u1 * 360.0
        el_min = hairline_elevation_deg(cand_az, hl_cfg, drop_behind_ear=drop)
        h_max_az = np.maximum(0.08, (86.0 - el_min) / 110.0)
        eff_hi = np.minimum(h_hi, h_max_az)
        eff_lo = np.minimum(h_lo, eff_hi - 0.01)
        # Cosine-weighted elevation bias avoids bunching at the crown pole!
        cand_h = eff_lo + (u2 ** 0.85) * (eff_hi - eff_lo)
        cand_el = np.clip(el_min + cand_h * 110.0, -45.0, 86.0)
        cand_row = np.clip((cand_h - h_lo) / max(1e-4, h_hi - h_lo), 0.0, 1.0)

    # Subtle left/right asymmetry perturbation so left and right temples/rows never look mirrored!
    if asym > 1e-4:
        right_side = ((cand_az % 360.0) < 180.0).astype(np.float64) * 2.0 - 1.0
        cand_az = (cand_az + asym * 5.5 * right_side * np.sin(idx_seq * 1.7 + off1 * 6.28)) % 360.0

    keep = (cand_h >= h_lo - 1e-4) & (cand_h <= h_hi + 1e-4) & (cand_el <= 86.5)
    if zones:
        keep &= _zone_az_mask(cand_az, zones)
    if reg.get("az_range") is not None:
        a0, a1 = float(reg["az_range"][0]), float(reg["az_range"][1])
        az_s = ((cand_az + 180.0) % 360.0) - 180.0
        keep &= (az_s >= a0) & (az_s <= a1)
    if reg.get("el_range") is not None:
        e0, e1 = float(reg["el_range"][0]), float(reg["el_range"][1])
        keep &= (cand_el >= e0) & (cand_el <= e1)

    picked = np.flatnonzero(keep)[:n]
    has_explicit_filter = bool(zones) or reg.get("az_range") is not None or reg.get("el_range") is not None
    if len(picked) == 0 and not has_explicit_filter:
        picked = np.arange(min(n, len(cand_az)))
    az_out = cand_az[picked]
    el_out = cand_el[picked]
    h_out = cand_h[picked]
    row_out = cand_row[picked]
    world_pts, world_nrms = chart_to_world(chart, az_out, el_out, offset_hu=0.0)
    return {
        "az_deg": az_out,
        "el_deg": el_out,
        "h": h_out,
        "row_frac": row_out,
        "roots": world_pts,
        "normals": world_nrms,
    }


def pack_scalp_chart(chart, world_to_local=None):
    """Serialize cranial chart + subsampled collision surface in local space (~48 KB JSON) for isolated edits."""
    m = np.eye(4, dtype=np.float64) if world_to_local is None else np.asarray(world_to_local, dtype=np.float64)
    r3, t3 = m[:3, :3], m[:3, 3]
    c_loc = r3 @ chart["origin"] + t3
    cp = np.asarray(chart["col_pts"], dtype=np.float64)
    cn = np.asarray(chart["col_nrms"], dtype=np.float64)
    step = max(1, len(cp) // 1024)
    cp_s = (cp[::step] @ r3.T + t3[None, :]).astype(np.float32)
    cn_s = (cn[::step] @ np.linalg.inv(r3)).astype(np.float32)
    cn_s /= np.maximum(np.linalg.norm(cn_s, axis=1, keepdims=True), 1e-6)
    rg = np.asarray(chart["r_grid"], dtype=np.float32)
    return json.dumps({
        "o": c_loc.tolist(), "r": (r3 @ chart["right"]).tolist(), "f": (r3 @ chart["forward"]).tolist(),
        "u": (r3 @ chart["up"]).tolist(), "hu": float(chart["hu"]), "hw": float(chart["head_w"]),
        "ell": chart["ellipsoid_radii"].tolist(), "conf": float(chart["confidence"]),
        "rg_s": list(rg.shape), "rg": base64.b64encode(rg.tobytes()).decode("ascii"),
        "cp_n": int(len(cp_s)), "cp": base64.b64encode(cp_s.tobytes()).decode("ascii"),
        "cn": base64.b64encode(cn_s.tobytes()).decode("ascii"),
    }, separators=(",", ":"))


def unpack_scalp_chart(blob, world_matrix=None, hairline_cfg=None):
    """Restore a full collision-capable scalp chart in current world space from ``pack_scalp_chart``."""
    d = json.loads(str(blob))
    mw = np.eye(4, dtype=np.float64) if world_matrix is None else np.asarray(world_matrix, dtype=np.float64)
    r3, t3 = mw[:3, :3], mw[:3, 3]
    sc = float(np.mean(np.linalg.norm(r3, axis=0)))
    right = r3 @ np.asarray(d["r"], dtype=np.float64); right /= max(float(np.linalg.norm(right)), 1e-8)
    fwd = r3 @ np.asarray(d["f"], dtype=np.float64); fwd /= max(float(np.linalg.norm(fwd)), 1e-8)
    up = r3 @ np.asarray(d["u"], dtype=np.float64); up /= max(float(np.linalg.norm(up)), 1e-8)
    c_world = r3 @ np.asarray(d["o"], dtype=np.float64) + t3
    hu = float(d["hu"]) * sc
    ell = np.asarray(d["ell"], dtype=np.float64) * sc
    n_el, n_az = int(d["rg_s"][0]), int(d["rg_s"][1])
    r_grid = np.frombuffer(base64.b64decode(d["rg"]), dtype=np.float32).reshape(n_el, n_az).astype(np.float64) * sc
    cp_n = int(d["cp_n"])
    cp_l = np.frombuffer(base64.b64decode(d["cp"]), dtype=np.float32).reshape(cp_n, 3).astype(np.float64)
    cn_l = np.frombuffer(base64.b64decode(d["cn"]), dtype=np.float32).reshape(cp_n, 3).astype(np.float64)
    col_pts = cp_l @ r3.T + t3[None, :]
    col_nrms = cn_l @ np.linalg.inv(r3)
    col_nrms /= np.maximum(np.linalg.norm(col_nrms, axis=1, keepdims=True), 1e-8)
    el_min_g, el_max_g = -50.0, 90.0
    ear_r = max(float(ell[0]), 0.30 * hu)
    return {
        "origin": c_world, "right": right, "forward": fwd, "up": up,
        "basis": np.stack([right, fwd, up], axis=1), "hu": hu, "head_w": float(d["hw"]) * sc,
        "ellipsoid_radii": ell, "r_grid": r_grid,
        "az_centers": 0.5 * (np.linspace(0.0, 360.0, n_az + 1)[:-1] + np.linspace(0.0, 360.0, n_az + 1)[1:]),
        "el_centers": 0.5 * (np.linspace(el_min_g, el_max_g, n_el + 1)[:-1] + np.linspace(el_min_g, el_max_g, n_el + 1)[1:]),
        "el_min_g": el_min_g, "el_max_g": el_max_g, "hairline_cfg": dict(hairline_cfg or {}),
        "confidence": float(d.get("conf", 0.9)),
        "ear_proxies": [
            {"center": np.array([ear_r * 1.02, -0.02 * hu, -0.06 * hu]), "radii": np.array([0.09 * hu, 0.11 * hu, 0.14 * hu]), "label": "ear_right"},
            {"center": np.array([-ear_r * 1.02, -0.02 * hu, -0.06 * hu]), "radii": np.array([0.09 * hu, 0.11 * hu, 0.14 * hu]), "label": "ear_left"},
        ],
        "neck_proxy": {"center": np.array([0.0, -0.05 * hu, -0.52 * hu]), "radii": np.array([0.23 * hu, 0.24 * hu, 0.28 * hu]), "label": "neck"},
        "shoulder_proxy": {"center": np.array([0.0, -0.04 * hu, -0.92 * hu]), "radii": np.array([0.78 * hu, 0.34 * hu, 0.26 * hu]), "label": "shoulders"},
        "head_verts": col_pts, "head_tris": np.zeros((0, 3), dtype=np.int32),
        "col_pts": col_pts, "col_nrms": col_nrms, "col_grid": SpatialGrid3D(col_pts),
    }
