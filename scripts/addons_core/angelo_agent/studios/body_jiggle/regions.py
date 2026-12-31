# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy anatomical breast & glute region detection on upright humanoids (no bpy)."""

import math
import numpy as np

from ...cloth_refit_frame import infer_body_frame
from .spec import REGION_KEYS, REGION_SPECS, match_existing_jiggle_bones

# Frozen dimensionless thresholds for anatomical protrusion classification.
_GRID_X = 64
_GRID_Z = 48
_BREAST_HR_MIN = 0.30
_PEC_HR_MIN = 0.12
_GLUTE_HR_MIN = 0.20


def _rolling_ball_baseline_1d(profile, valid, radius_px):
    """Lower-envelope morphological opening baseline (rolling ball) along 1D depth profile."""
    n = len(profile)
    if n == 0 or not np.any(valid):
        return profile.copy()
    r = max(2, int(round(radius_px)))
    # Fill invalid entries smoothly by nearest/linear interpolation for baseline estimation
    idx = np.arange(n)
    filled = np.interp(idx, idx[valid], profile[valid])
    # Erosion (min filter) followed by dilation (max filter) suppresses convex forward/backward lobes
    eroded = np.empty(n, dtype=np.float64)
    for i in range(n):
        lo, hi = max(0, i - r), min(n, i + r + 1)
        eroded[i] = float(np.min(filled[lo:hi]))
    opened = np.empty(n, dtype=np.float64)
    for i in range(n):
        lo, hi = max(0, i - r), min(n, i + r + 1)
        opened[i] = float(np.max(eroded[lo:hi]))
    return opened


def _rasterize_depth_map(pts, x_lo, x_hi, z_lo, z_hi, *, front=True, center_y=None):
    """Rasterize canonical body points onto a 64x48 (z, x) depth map.

    In canonical frame (-Y forward, +Y back):
      front=True measures forward protrusion as ``-y`` (larger = further forward),
        restricted to the front half-space ``y <= center_y`` so rear vertices never pollute empty cells.
      front=False measures rearward protrusion as ``+y`` (larger = further back),
        restricted to the rear half-space ``y >= center_y`` so front pelvis/thigh vertices never pull the baseline forward.
    """
    grid = np.full((_GRID_Z, _GRID_X), -np.inf, dtype=np.float64)
    if len(pts) == 0 or x_hi <= x_lo + 1e-6 or z_hi <= z_lo + 1e-6:
        return grid, np.zeros((_GRID_Z, _GRID_X), dtype=bool)
    mask = (pts[:, 0] >= x_lo) & (pts[:, 0] <= x_hi) & (pts[:, 2] >= z_lo) & (pts[:, 2] <= z_hi)
    if center_y is not None:
        cy = float(center_y)
        margin = 0.012
        if front:
            mask &= pts[:, 1] <= cy + margin
        else:
            mask &= pts[:, 1] >= cy - margin
    sub = pts[mask]
    if len(sub) == 0:
        return grid, np.zeros((_GRID_Z, _GRID_X), dtype=bool)
    depth = -sub[:, 1] if front else sub[:, 1]
    ix = np.clip(((sub[:, 0] - x_lo) / (x_hi - x_lo) * (_GRID_X - 1)).astype(np.int64), 0, _GRID_X - 1)
    iz = np.clip(((sub[:, 2] - z_lo) / (z_hi - z_lo) * (_GRID_Z - 1)).astype(np.int64), 0, _GRID_Z - 1)
    np.maximum.at(grid, (iz, ix), depth)
    valid = np.isfinite(grid)
    return grid, valid


def _detect_skirt_below_crotch(verts, z_crotch, height, center_x):
    """Slice below crotch: two separated left/right leg clusters -> legs; continuous front+back midline -> skirt."""
    z_lo = z_crotch - 0.14 * height
    z_hi = z_crotch - 0.03 * height
    sl = verts[(verts[:, 2] >= z_lo) & (verts[:, 2] <= z_hi)]
    if len(sl) < 16:
        return False
    dx = sl[:, 0] - center_x
    cy = float(np.median(sl[:, 1]))
    left = np.count_nonzero(dx > 0.016 * height)
    right = np.count_nonzero(dx < -0.016 * height)
    mid_mask = np.abs(dx) <= 0.011 * height
    mid = int(np.count_nonzero(mid_mask))
    if left < 4 or right < 4:
        return True
    # Separated legs leave an empty gap across the midline below crotch; any skirt spans both front and back midline.
    mid_front = int(np.count_nonzero(mid_mask & (sl[:, 1] < cy)))
    mid_back = int(np.count_nonzero(mid_mask & (sl[:, 1] > cy)))
    mid_ratio = mid / float(len(sl))
    return (mid_front >= 2 and mid_back >= 2) or (mid_ratio > 0.14)


def _orthonormal_frame(outward, up_hint=(0.0, 0.0, 1.0)):
    """Build right-handed basis (x_lat, y_out, z_up) with +Y = outward and +Z ~= up_hint."""
    y = np.asarray(outward, dtype=np.float64)
    ny = float(np.linalg.norm(y))
    y = y / ny if ny > 1e-8 else np.array([0.0, -1.0, 0.0], dtype=np.float64)
    u = np.asarray(up_hint, dtype=np.float64)
    u = u - np.dot(u, y) * y
    nu = float(np.linalg.norm(u))
    if nu < 1e-6:
        fallback = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        u = fallback - np.dot(fallback, y) * y
        nu = float(np.linalg.norm(u))
    z = u / max(nu, 1e-8)
    x = np.cross(y, z)
    nx = float(np.linalg.norm(x))
    x = x / max(nx, 1e-8)
    z = np.cross(x, y)
    return x, y, z


def _analyze_bilateral_band(
    trunk_pts,
    x_lo,
    x_hi,
    z_lo,
    z_hi,
    center_x,
    half_width,
    *,
    front=True,
    is_skirt=False,
    center_y=None,
):
    """Detect bilateral lobes in a front (breast) or back (glute) torso/pelvis depth band."""
    # Pad the rasterized vertical band slightly so upper/lower ribcage or back/thigh walls anchor cleanly.
    z_span = max(1e-4, float(z_hi - z_lo))
    z_pad = 0.22 * z_span
    z_lo_p, z_hi_p = z_lo - z_pad, z_hi + z_pad
    grid, valid = _rasterize_depth_map(trunk_pts, x_lo, x_hi, z_lo_p, z_hi_p, front=front, center_y=center_y)
    if int(np.count_nonzero(valid)) < 24:
        return {"classification": "FLAT", "lobes": {}, "medial_gap": 0.05, "needs_check": True}

    xs = np.linspace(x_lo, x_hi, _GRID_X)
    zs = np.linspace(z_lo_p, z_hi_p, _GRID_Z)
    dz_cell = (z_hi_p - z_lo_p) / max(1, _GRID_Z - 1)

    # Estimate smooth torso/pelvis wall baseline along vertical columns (preserving elliptical X curvature!).
    # Guard against inter-thigh crotch holes / flank voids by capping any anomalous bot_margin drop relative
    # to the solid upper margin (upper ribcage / sacrum) and keeping baseline >= torso midline (min_wall).
    r_z = max(3, int(round(0.45 * z_span / max(dz_cell, 1e-6))))
    core_rows = (zs >= z_lo) & (zs <= z_hi)
    top_margin = zs >= z_hi - 0.05 * z_span
    bot_margin = zs <= z_lo + 0.05 * z_span
    min_wall = (-float(center_y) if front else float(center_y)) if center_y is not None else -np.inf
    baseline = np.zeros_like(grid)
    for cx in range(_GRID_X):
        col_v = valid[:, cx]
        if not np.any(col_v):
            continue
        col_g = grid[:, cx]
        open_v = _rolling_ball_baseline_1d(col_g, col_v, r_z)
        tm = col_v & top_margin
        bm = col_v & bot_margin
        if np.any(tm) and np.any(bm):
            z_t = float(np.median(zs[tm]))
            d_t = float(np.percentile(col_g[tm], 30))
            z_b = float(np.median(zs[bm]))
            d_b = float(np.percentile(col_g[bm], 30))
            # Prevent crotch/armpit recesses from pulling the lower wall anchor far behind the upper torso wall
            d_b = max(d_b, d_t - 0.35 * half_width)
            if z_t > z_b + 1e-5:
                t_col = np.clip((zs - z_b) / (z_t - z_b), 0.0, 1.0)
                lin_v = d_b + t_col * (d_t - d_b)
                base_col = np.minimum(col_g, np.maximum(open_v, lin_v))
            else:
                base_col = np.minimum(col_g, open_v)
        elif np.any(tm):
            d_t = float(np.percentile(col_g[tm], 30))
            base_col = np.minimum(col_g, np.maximum(open_v, d_t - 0.25 * half_width))
        else:
            base_col = np.minimum(col_g, open_v)
        if math.isfinite(min_wall):
            base_col = np.maximum(base_col, min_wall)
        baseline[:, cx] = np.where(col_v, base_col, 0.0)
    H = np.where(valid & core_rows[:, None], np.maximum(0.0, grid - baseline), 0.0)
    core_valid = valid & core_rows[:, None]

    # Check for single central amorphous lump (hoodie / loose garment) vs bilateral valley
    mid_band = np.abs(xs - center_x) <= 0.14 * half_width
    side_l_band = xs >= center_x + 0.15 * half_width
    side_r_band = xs <= center_x - 0.15 * half_width
    mid_valid = core_valid & mid_band[None, :]
    mid_grid_peak = float(grid[mid_valid].max()) if np.any(mid_valid) else -np.inf
    mid_h_peak = float(H[:, mid_band].max()) if np.any(mid_band) else 0.0

    lobes = {}
    side_peaks = []
    for side, s_mask in (("L", side_l_band), ("R", side_r_band)):
        sub_h = np.where(s_mask[None, :] & core_valid, H, -1.0)
        flat_idx = int(np.argmax(sub_h))
        iz_h, ix_h = divmod(flat_idx, _GRID_X)
        h_peak_max = float(sub_h[iz_h, ix_h])
        if h_peak_max <= 1e-5:
            continue
        # Rim mask: H > 0.15 * h_peak_max on this side
        rim = (H > 0.15 * h_peak_max) & s_mask[None, :] & core_valid
        r_iz, r_ix = np.nonzero(rim)
        if len(r_iz) < 3:
            continue
        # Locate true anatomical apex as maximum surface protrusion depth inside the prominent core of the lobe
        # (prevents flank/cleft baseline dips from dragging apex off the real breast/glute mound).
        core_lobe = (H >= 0.35 * h_peak_max) & rim
        if np.any(core_lobe):
            sub_g = np.where(core_lobe, grid, -np.inf)
            a_flat = int(np.argmax(sub_g))
            iz_a, ix_a = divmod(a_flat, _GRID_X)
        else:
            iz_a, ix_a = iz_h, ix_h

        rx_vals = xs[r_ix]
        rz_vals = zs[r_iz]
        b_depth = float(np.median(baseline[r_iz, r_ix]))
        a_x = float(xs[ix_a])
        a_z = float(zs[iz_a])
        a_depth = float(grid[iz_a, ix_a])
        h_apex = max(float(H[iz_a, ix_a]), a_depth - b_depth)
        if h_apex <= 1e-5:
            continue
        side_peaks.append(h_apex)

        # Anchor base X/Z close to the anatomical apex (blended with rim centroid for stability)
        b_x = 0.65 * a_x + 0.35 * float(np.mean(rx_vals))
        b_z = 0.55 * a_z + 0.45 * float(np.mean(rz_vals))

        # Radii capped at 0.62 * half_width (with X >= 0.85 * Z so inner cleavage clipping by side_l/r_band
        # never narrows breast ellipsoids into tall slivers, and Y depth capped so sparse meshes never blow up).
        rad_z = min(0.60 * half_width, max(0.24 * half_width, 0.58 * float(rz_vals.max() - rz_vals.min())))
        rad_x = min(0.62 * half_width, max(0.24 * half_width, 0.58 * float(rx_vals.max() - rx_vals.min()), 0.85 * rad_z))
        rad_y = min(0.75 * half_width, max(0.018, h_apex * 1.15))
        r_mean = 0.5 * (rad_x + rad_z)
        hr = h_apex / max(r_mean, 1e-5)

        # Lower-pole steepness: gradient below apex vs above apex (distinguishes breasts from flat pectorals)
        below_rows = max(0, iz_a - 4)
        lower_drop = max(0.0, float(H[iz_a, ix_a]) - float(H[below_rows, ix_a])) if below_rows < iz_a else 0.0
        lower_steep = lower_drop / max(float(H[iz_a, ix_a]), 1e-5)

        # Convert back to canonical y: front -> y = -depth; back -> y = +depth
        base_y = -b_depth if front else b_depth
        apex_y = -a_depth if front else a_depth
        lobes[side] = {
            "base": np.array([b_x, base_y, b_z], dtype=np.float64),
            "apex": np.array([a_x, apex_y, a_z], dtype=np.float64),
            "radii": np.array([rad_x, rad_y, rad_z], dtype=np.float64),
            "h_apex": h_apex,
            "b_depth": b_depth,
            "a_depth": a_depth,
            "hr": hr,
            "lower_steep": lower_steep,
            "inner_x": float(rx_vals.min()) if side == "L" else float(rx_vals.max()),
        }

    if is_skirt and not front:
        return {"classification": "AMBIGUOUS", "lobes": lobes, "medial_gap": 0.02, "needs_check": True}

    if len(lobes) < 2:
        return {"classification": "FLAT", "lobes": lobes, "medial_gap": 0.03 * half_width, "needs_check": True}

    mean_peak = 0.5 * (lobes["L"]["h_apex"] + lobes["R"]["h_apex"])
    mean_b_depth = 0.5 * (lobes["L"]["b_depth"] + lobes["R"]["b_depth"])
    mean_a_depth = 0.5 * (lobes["L"]["a_depth"] + lobes["R"]["a_depth"])
    mean_hr = 0.5 * (lobes["L"]["hr"] + lobes["R"]["hr"])
    mean_steep = 0.5 * (lobes["L"]["lower_steep"] + lobes["R"]["lower_steep"])
    # Compare midline depth against the SAME wall baseline as the lobes so crotch/sternum baseline dips never spoof a lump
    if math.isfinite(mid_grid_peak) and mean_a_depth > mean_b_depth + 1e-5:
        valley_ratio = max(0.0, mid_grid_peak - mean_b_depth) / max(mean_a_depth - mean_b_depth, 1e-6)
    else:
        valley_ratio = mid_h_peak / max(mean_peak, 1e-6)
    medial_gap = max(0.005, float(lobes["L"]["inner_x"] - lobes["R"]["inner_x"]))

    if front:
        if valley_ratio > 0.88 and mean_hr >= _PEC_HR_MIN:
            cls = "AMBIGUOUS"
        elif mean_hr >= _BREAST_HR_MIN and mean_steep >= 0.25 and valley_ratio <= 0.82:
            cls = "BREAST"
        elif mean_hr >= _PEC_HR_MIN:
            cls = "PECTORAL"
        else:
            cls = "FLAT"
    else:
        if valley_ratio > 0.92 and mean_hr >= _GLUTE_HR_MIN:
            cls = "AMBIGUOUS"
        elif mean_hr >= _GLUTE_HR_MIN:
            cls = "GLUTE"
        else:
            cls = "FLAT"

    return {
        "classification": cls,
        "lobes": lobes,
        "medial_gap": medial_gap,
        "valley_ratio": round(valley_ratio, 4),
        "mean_hr": round(mean_hr, 4),
        "needs_check": cls not in ("BREAST", "GLUTE"),
    }


def _proportional_fallback_lobe(frame, kind, side):
    """Graceful proportional region placement in canonical space when surface protrusion is flat/ambiguous."""
    h = frame.height
    sign = 1.0 if side == "L" else -1.0
    if kind == "BREAST":
        z = frame.z_min + 0.72 * h
        cx, cy, rx, ry = frame.sample_slice(z)
        rad = max(0.032 * h, min(0.055 * h, 0.42 * rx))
        base = np.array([cx + sign * 0.46 * rx, cy - 0.65 * ry, z], dtype=np.float64)
        apex = np.array([cx + sign * 0.48 * rx, cy - 1.08 * ry, z - 0.012 * h], dtype=np.float64)
        radii = np.array([rad, max(0.025 * h, rad * 0.85), rad], dtype=np.float64)
    else:
        z = frame.z_min + 0.50 * h
        cx, cy, rx, ry = frame.sample_slice(z)
        rad = max(0.042 * h, min(0.072 * h, 0.48 * rx))
        base = np.array([cx + sign * 0.44 * rx, cy + 0.50 * ry, z], dtype=np.float64)
        apex = np.array([cx + sign * 0.46 * rx, cy + 1.05 * ry, z - 0.010 * h], dtype=np.float64)
        radii = np.array([rad, max(0.030 * h, rad * 0.85), rad * 1.05], dtype=np.float64)
    return {"base": base, "apex": apex, "radii": radii}


# Shared ellipsoid center interpolation factor along base -> apex (used by both weights and viewport gizmo).
ELLIPSOID_CENTER_T = 0.85


def region_ellipsoid_center(region):
    """Return the canonical ellipsoid center ``base + 0.85 * (apex - base)`` in world space."""
    base = np.asarray(region["base_world"], dtype=np.float64).reshape(3)
    apex = np.asarray(region["apex_world"], dtype=np.float64).reshape(3)
    return base + ELLIPSOID_CENTER_T * (apex - base)


def _resolve_anchor_bones(bones, bone_roles, deform_flags=None, z_breast_mid=None):
    """Resolve Chest (or UpperChest/Spine fallback) and Hips anchor bone names, preferring deform bones."""
    roles = bone_roles or {}
    dflags = dict(deform_flags or {})
    bmap = {b["name"]: b for b in (bones or ())}
    for b in (bones or ()):
        if "deform" in b and b["name"] not in dflags:
            dflags[b["name"]] = bool(b["deform"])

    def _prefer_deform(name):
        if not name or name not in bmap:
            return name
        if dflags.get(name, True):
            return name
        for cand in (f"DEF-{name}", f"DEF_{name}"):
            if cand in bmap and dflags.get(cand, True):
                return cand
        return name

    chest = _prefer_deform(roles.get("upper_chest") or roles.get("chest") or roles.get("spine"))
    hips = _prefer_deform(roles.get("hips") or roles.get("pelvis") or roles.get("spine"))
    # On multi-segment Rigify spines, roles['chest'] can land on mid-spine (DEF-spine.002) below the bust;
    # upgrade to a higher chest/spine deform bone if it actually spans z_breast_mid.
    if chest and chest in bmap and z_breast_mid is not None:
        cb = bmap[chest]
        c_hi = max(float(cb["head"][2]), float(cb["tail"][2]))
        if c_hi < float(z_breast_mid) + 0.015:
            spine_cands = [
                b for b in (bones or ())
                if dflags.get(b["name"], True)
                and any(tok in b["name"].lower() for tok in ("spine", "chest", "torso", "rib"))
                and min(float(b["head"][2]), float(b["tail"][2])) <= float(z_breast_mid) + 0.04
                and max(float(b["head"][2]), float(b["tail"][2])) >= float(z_breast_mid) + 0.03
            ]
            if spine_cands:
                # Pick the bone whose midpoint sits closest to z_breast_mid
                spine_cands.sort(key=lambda b: abs(0.5 * (float(b["head"][2]) + float(b["tail"][2])) - float(z_breast_mid)))
                chest = spine_cands[0]["name"]
    if (not chest or not hips) and bones:
        deform_bones = [b for b in bones if dflags.get(b["name"], True)] or list(bones)
        by_z = sorted(deform_bones, key=lambda b: float(b["head"][2]))
        if not hips:
            hips = by_z[len(by_z) // 2]["name"]
        if not chest:
            chest = by_z[min(len(by_z) - 1, int(0.7 * len(by_z)))]["name"]
    return chest or "", hips or ""


def detect_body_regions(
    body_verts,
    bones=None,
    *,
    enable_breast=True,
    enable_glute=True,
    force_enable=False,
    bone_roles_override=None,
    deform_flags=None,
):
    """Detect Breast L/R and Glute L/R anatomical regions on a rest-pose body mesh.

    Parameters
    ----------
    body_verts : (M, 3) array_like
        Rest-pose body vertices in world space.
    bones : list[dict] | None
        Optional bone descriptors ``{"name", "head", "tail"}`` in world space.
    Returns
    -------
    dict with ``body_height``, ``canonical_forward``, ``anchor_bones``, ``existing_jiggle_bones``,
    ``regions`` (mapping each of the 4 ``REGION_KEYS`` to world/canonical frames, radii, classification,
    ``enabled``, ``needs_check``), and ``warnings``.
    """
    verts_w = np.asarray(body_verts, dtype=np.float64).reshape(-1, 3)
    frame = infer_body_frame(verts_w, bones or [])
    h = float(frame.height)
    warnings = []
    if h < 0.5 or h > 3.0:
        warnings.append(f"Body height {h:.3f} scene units outside typical 0.5–3.0m range; solver normalizes gravity and displacement bounds to body scale.")

    # Transform vertices into canonical frame (-Y forward, +X left, +Z up)
    verts_c = frame.orient.to_canonical(verts_w)
    arm_mask = getattr(frame, "arm_vert_mask", None)
    trunk_pts = verts_c[~arm_mask] if (arm_mask is not None and np.count_nonzero(~arm_mask) >= 32) else verts_c

    # Check existing breast / glute bones in armature (compute canonical bones once)
    b_names = [b["name"] for b in (bones or ())]
    bones_by_name = {b["name"]: b for b in (bones or ())}
    bones_c = frame.orient.bones_to_canonical(bones) if bones else []
    bones_c_map = {b["name"]: b for b in bones_c}
    b_heads_c = {b["name"]: b["head"] for b in bones_c}
    existing_bones = match_existing_jiggle_bones(b_names, bone_heads=b_heads_c, deform_flags=deform_flags)

    # Vertical anatomical landmarks from BodyFrame (refined by Chest / Hips bones when present)
    z_waist = float(getattr(frame, "z_waist", frame.z_min + 0.60 * h))
    z_shoulder = float(getattr(frame, "z_shoulder", frame.z_min + 0.82 * h))
    z_crotch = float(getattr(frame, "z_crotch", frame.z_min + 0.46 * h))

    # Resolve anchor bones (preferring upper-chest deform bone matching breast band height)
    roles = dict(getattr(frame, "bone_roles", None) or {})
    if bone_roles_override:
        roles.update(bone_roles_override)
    z_breast_est = z_waist + 0.56 * max(0.12 * h, z_shoulder - z_waist)
    chest_bone, hips_bone = _resolve_anchor_bones(bones or [], roles, deform_flags=deform_flags, z_breast_mid=z_breast_est)

    if chest_bone and chest_bone in bones_c_map:
        cb = bones_c_map[chest_bone]
        z_sh_b = float(max(cb["head"][2], cb["tail"][2]))
        if z_sh_b > z_waist + 0.10 * h:
            z_shoulder = max(z_shoulder, z_sh_b)
    torso_span = max(0.12 * h, z_shoulder - z_waist)

    # Breast band: z_waist + 0.20 T .. z_shoulder - 0.08 T
    bz_lo = z_waist + 0.20 * torso_span
    bz_hi = z_shoulder - 0.08 * torso_span
    cx_b, cy_b, rx_b, _ry_b = frame.sample_slice(0.5 * (bz_lo + bz_hi))
    breast_hw = max(0.06 * h, min(0.16 * h, float(rx_b)))
    breast_res = _analyze_bilateral_band(
        trunk_pts, cx_b - 1.25 * breast_hw, cx_b + 1.25 * breast_hw,
        bz_lo, bz_hi, cx_b, breast_hw, front=True, center_y=cy_b,
    )

    # Glute band: just below crotch .. waist
    gz_lo = max(frame.z_min + 0.36 * h, z_crotch - 0.04 * h)
    gz_hi = min(z_waist, z_crotch + 0.14 * h)
    if gz_hi <= gz_lo + 0.02 * h:
        gz_lo = frame.z_min + 0.43 * h
        gz_hi = frame.z_min + 0.58 * h
    cx_g, cy_g, rx_g, _ry_g = frame.sample_slice(0.5 * (gz_lo + gz_hi))
    glute_hw = max(0.065 * h, min(0.18 * h, float(rx_g)))
    is_skirt = _detect_skirt_below_crotch(trunk_pts, z_crotch, h, cx_g)
    glute_res = _analyze_bilateral_band(
        trunk_pts, cx_g - 1.25 * glute_hw, cx_g + 1.25 * glute_hw,
        gz_lo, gz_hi, cx_g, glute_hw, front=False, is_skirt=is_skirt, center_y=cy_g,
    )

    regions = {}
    for rkey in REGION_KEYS:
        meta = REGION_SPECS[rkey]
        kind = meta["kind"]
        side = meta["side"]
        band_res = breast_res if kind == "BREAST" else glute_res
        cls = band_res["classification"]
        requested = bool(enable_breast) if kind == "BREAST" else bool(enable_glute)
        ex_bone = existing_bones.get(rkey)

        lobe = band_res["lobes"].get(side)
        used_fallback = False
        if lobe is None or cls in ("FLAT", "AMBIGUOUS"):
            lobe = _proportional_fallback_lobe(frame, kind, side)
            used_fallback = True

        # If existing bone is present, honor its head/tail when finite & non-degenerate
        if ex_bone and ex_bone in bones_c_map:
            b_match = bones_c_map[ex_bone]
            if b_match is not None:
                bh = np.asarray(b_match["head"], dtype=np.float64)
                bt = np.asarray(b_match["tail"], dtype=np.float64)
                if float(np.linalg.norm(bt - bh)) > 0.008 * h:
                    lobe = dict(lobe)
                    lobe["base"] = bh
                    lobe["apex"] = bt
                    used_fallback = False

        base_c = np.asarray(lobe["base"], dtype=np.float64)
        apex_c = np.asarray(lobe["apex"], dtype=np.float64)
        radii = np.asarray(lobe["radii"], dtype=np.float64)
        out_c = apex_c - base_c
        lever = float(np.linalg.norm(out_c))
        if lever < 0.012 * h:
            out_dir_c = np.array([0.0, -1.0 if kind == "BREAST" else 1.0, 0.0], dtype=np.float64)
            lever = max(0.025 * h, float(radii[1]) * 0.75)
            apex_c = base_c + out_dir_c * lever
        else:
            out_dir_c = out_c / lever
            # Guard auto-detected regions (without an explicit rig bone) against over-deep baselines
            max_lever = 0.12 * h if kind == "GLUTE" else 0.14 * h
            if ex_bone is None and lever > max_lever:
                base_c = apex_c - out_dir_c * max_lever
                lever = max_lever

        # Prefer the existing bone's actual parent bone (e.g. Rigify ORG-spine.003 for breast.L/R)
        # so Mesh-mode proxies & trajectory sampling track the exact driving ribcage/pelvis bone.
        reg_anchor = chest_bone if kind == "BREAST" else hips_bone
        if ex_bone and ex_bone in bones_by_name:
            ex_par = bones_by_name[ex_bone].get("parent")
            if ex_par and ex_par in bones_by_name and ex_par.lower() not in ("root", "master", "rig"):
                reg_anchor = ex_par

        # Convert base, apex & basis axes back to world space
        base_w = frame.orient.from_canonical(base_c[None, :])[0]
        apex_w = frame.orient.from_canonical(apex_c[None, :])[0]
        up_tip_w = frame.orient.from_canonical((base_c + np.array([0.0, 0.0, 0.1]))[None, :])[0]
        up_hint_w = up_tip_w - base_w
        x_w, y_w, z_w = _orthonormal_frame(apex_w - base_w, up_hint=up_hint_w)
        cx_mid = cx_b if kind == "BREAST" else cx_g
        midline_c = np.array([cx_mid, base_c[1], base_c[2]], dtype=np.float64)
        midline_w = frame.orient.from_canonical(midline_c[None, :])[0]
        inward_dot = float(np.dot(x_w, midline_w - base_w))
        if abs(inward_dot) > 1e-6:
            medial_sign = 1 if inward_dot > 0.0 else -1
        else:
            medial_sign = (1 if side == "L" else -1) if kind == "BREAST" else (-1 if side == "L" else 1)

        # Classification -> enablement rule:
        # Clear anatomical detection (BREAST / GLUTE) or existing bone enables automatically;
        # AMBIGUOUS / FLAT / PECTORAL fail safe (disabled unless force_enable=True) with needs_check=True.
        if not requested:
            enabled = False
        elif ex_bone is not None:
            enabled = True
        elif cls in ("BREAST", "GLUTE"):
            enabled = True
        else:
            enabled = bool(force_enable)

        needs_check = bool(used_fallback or (cls not in ("BREAST", "GLUTE") and ex_bone is None))
        regions[rkey] = {
            "region": rkey,
            "kind": kind,
            "side": side,
            "enabled": enabled,
            "classification": "EXISTING_BONE" if ex_bone else cls,
            "needs_check": needs_check,
            "anchor_bone": reg_anchor,
            "existing_bone": ex_bone,
            "base_world": [round(float(v), 6) for v in base_w],
            "apex_world": [round(float(v), 6) for v in apex_w],
            "axis_x_world": [round(float(v), 6) for v in x_w],
            "axis_y_world": [round(float(v), 6) for v in y_w],
            "axis_z_world": [round(float(v), 6) for v in z_w],
            "medial_sign": medial_sign,
            "radii": [round(float(v), 6) for v in radii],
            "radius_mean": round(float(0.5 * (radii[0] + radii[2])), 6),
            "prominence": round(float(lobe.get("h_apex", 0.0)), 6),
            "lever_length": round(float(np.linalg.norm(apex_w - base_w)), 6),
            "medial_gap": round(float(band_res.get("medial_gap", 0.02 * h)), 6),
        }

    return {
        "body_height": round(h, 5),
        "anchor_bones": {"Chest": chest_bone, "Hips": hips_bone},
        "existing_jiggle_bones": existing_bones,
        "skirt_detected": bool(is_skirt),
        "breast_classification": breast_res["classification"],
        "glute_classification": glute_res["classification"],
        "regions": regions,
        "warnings": warnings,
    }
