# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy mathematical core for Dynamic Flex Folds & Stretch Shading (zero ``bpy``).

Provides:
1. Exact 2D Cauchy-Green surface deformation tensor -> principal compression, stretch & buckling axis.
2. Dual-gated activation across all 6 Flex Folds behaviors.
3. Metric-scaled, bone-aligned, skin-weight-isolated per-zone weighting & rest-space fold coordinates
   (zero crease swimming, zero Z-axis singularity, strict per-zone dominance slot assignment).
4. Wavelength-calibrated procedural Pinch-Points, Rolls, Arcs, Zigzag & Stack creases with recessed
   valley relief, DARKEN/MULTIPLY/REPLACE lighting, Sheen, Sheer-Stretch & Denser-Folds alpha.
5. Bounding-box-accelerated drawn crease rasterizer (LINE / ARC / PINCH / V_CREASE + stamp rotation).
6. Resting-Wrinkle Laplacian hotspot detector & non-destructive smooth-swatch synthesizer (single-pass
   mask without double-applying ``hide_when_straight``).
"""

from __future__ import annotations

import math
import numpy as np

from .spec import DEFAULT_REPLACE_COLOR, fold_angular_freq_rad_per_m


def _smoothstep(edge0, edge1, x):
    span = np.maximum(np.asarray(edge1, dtype=np.float64) - np.asarray(edge0, dtype=np.float64), 1e-6)
    t = np.clip((np.asarray(x, dtype=np.float64) - edge0) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def compute_anisotropic_surface_strain(verts_rest, verts_deformed, tris):
    """Compute exact per-vertex anisotropic principal compression, stretch & buckling axis."""
    v0 = np.asarray(verts_rest, dtype=np.float64)
    v1 = np.asarray(verts_deformed, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    n_v = len(v0)
    if n_v == 0 or len(t) == 0 or v1.shape != v0.shape:
        return {
            "compression_pct": np.zeros(n_v, dtype=np.float64),
            "stretch_pct": np.zeros(n_v, dtype=np.float64),
            "compression_axis_3d": np.tile(np.array([0.0, 0.0, 1.0]), (n_v, 1)),
            "anisotropy": np.zeros(n_v, dtype=np.float64),
        }

    a0, b0, c0 = v0[t[:, 0]], v0[t[:, 1]], v0[t[:, 2]]
    e1_0 = b0 - a0
    e2_0 = c0 - a0
    len1 = np.linalg.norm(e1_0, axis=1)
    nrm0 = np.cross(e1_0, e2_0)
    area2 = np.linalg.norm(nrm0, axis=1)
    valid = (len1 > 1e-8) & (area2 > 1e-10)

    u_hat = np.zeros_like(e1_0)
    u_hat[valid] = e1_0[valid] / len1[valid, None]
    n_hat = np.zeros_like(nrm0)
    n_hat[valid] = nrm0[valid] / area2[valid, None]
    v_hat = np.cross(n_hat, u_hat)

    x1 = np.where(valid, len1, 1.0)
    x2 = np.einsum("ij,ij->i", e2_0, u_hat)
    y2 = np.where(valid, np.einsum("ij,ij->i", e2_0, v_hat), 1.0)
    y2_safe = np.where(np.abs(y2) > 1e-8, y2, 1.0)

    a1, b1, c1 = v1[t[:, 0]], v1[t[:, 1]], v1[t[:, 2]]
    d1 = b1 - a1
    d2 = c1 - a1
    f_u = np.where(valid[:, None], d1 / x1[:, None], 0.0)
    f_v = np.where(valid[:, None], (d2 - f_u * x2[:, None]) / y2_safe[:, None], 0.0)

    c00 = np.einsum("ij,ij->i", f_u, f_u)
    c01 = np.einsum("ij,ij->i", f_u, f_v)
    c11 = np.einsum("ij,ij->i", f_v, f_v)

    tr = c00 + c11
    diff = c00 - c11
    disc = np.sqrt(np.maximum(0.0, diff * diff + 4.0 * c01 * c01))
    lam_max = np.where(valid, np.maximum(1e-8, 0.5 * (tr + disc)), 1.0)
    lam_min = np.where(valid, np.maximum(1e-8, 0.5 * (tr - disc)), 1.0)
    s_max = np.sqrt(lam_max)
    s_min = np.sqrt(lam_min)

    tri_comp = np.where(valid, np.clip((1.0 - s_min) * 100.0, 0.0, 100.0), 0.0)
    tri_str = np.where(valid, np.clip((s_max - 1.0) * 100.0, 0.0, 200.0), 0.0)
    tri_aniso = np.where(valid, np.clip((s_max - s_min) / np.maximum(s_max + s_min, 1e-6), 0.0, 1.0), 0.0)

    theta_min = 0.5 * np.arctan2(-2.0 * c01, -diff)
    dir_3d = np.cos(theta_min)[:, None] * u_hat + np.sin(theta_min)[:, None] * v_hat
    flip = (dir_3d[:, 2] < -1e-6) | ((np.abs(dir_3d[:, 2]) <= 1e-6) & (dir_3d[:, 1] < -1e-6)) | (
        (np.abs(dir_3d[:, 2]) <= 1e-6) & (np.abs(dir_3d[:, 1]) <= 1e-6) & (dir_3d[:, 0] < 0.0)
    )
    dir_3d = np.where(flip[:, None], -dir_3d, dir_3d)

    w_area = np.where(valid, 0.5 * area2, 0.0)
    w_sum = np.zeros(n_v, dtype=np.float64)
    v_comp = np.zeros(n_v, dtype=np.float64)
    v_str = np.zeros(n_v, dtype=np.float64)
    v_aniso = np.zeros(n_v, dtype=np.float64)
    v_axis = np.zeros((n_v, 3), dtype=np.float64)
    axis_weight = w_area * (0.05 + tri_aniso)

    for col in range(3):
        idx = t[:, col]
        np.add.at(w_sum, idx, w_area)
        np.add.at(v_comp, idx, w_area * tri_comp)
        np.add.at(v_str, idx, w_area * tri_str)
        np.add.at(v_aniso, idx, w_area * tri_aniso)
        np.add.at(v_axis, idx, axis_weight[:, None] * dir_3d)

    ok = w_sum > 1e-12
    v_comp[ok] /= w_sum[ok]
    v_str[ok] /= w_sum[ok]
    v_aniso[ok] /= w_sum[ok]

    ax_len = np.linalg.norm(v_axis, axis=1, keepdims=True)
    ax_ok = ax_len[:, 0] > 1e-10
    v_axis[ax_ok] /= ax_len[ax_ok]
    v_axis[~ax_ok] = np.array([0.0, 0.0, 1.0])

    return {
        "compression_pct": v_comp,
        "stretch_pct": v_str,
        "compression_axis_3d": v_axis,
        "anisotropy": v_aniso,
    }


def evaluate_fold_gate(
    compression_pct,
    stretch_pct,
    bend_deg,
    *,
    behavior="DYNAMIC_CREASES",
    compress_start_pct=3.5,
    compress_full_pct=30.0,
    rest_tension_pct=2.0,
    response_curve=0.0,
    start_deg=10.0,
    full_deg=95.0,
    sensitivity_pct=100.0,
    fx_value=None,
):
    """Evaluate dual-gated fold activation ``[0..1]`` across all 6 Flex Folds behaviors."""
    beh = str(behavior or "DYNAMIC_CREASES").upper()
    comp = np.asarray(compression_pct, dtype=np.float64)
    stre = np.asarray(stretch_pct, dtype=np.float64)
    sens = max(0.25, min(2.0, float(sensitivity_pct) / 100.0))

    eff_comp = np.maximum(0.0, comp - float(rest_tension_pct)) * sens
    c_gate = _smoothstep(float(compress_start_pct), max(float(compress_start_pct) + 0.5, float(compress_full_pct)), eff_comp)

    rc = max(-1.0, min(1.0, float(response_curve)))
    gamma = math.pow(2.0, -rc)
    c_gate = np.power(np.clip(c_gate, 0.0, 1.0), gamma)

    if fx_value is not None:
        j_gate = np.full_like(c_gate, max(0.0, min(1.0, float(fx_value))))
    else:
        j_gate = _smoothstep(float(start_deg), max(float(start_deg) + 1.0, float(full_deg)), float(bend_deg))

    if beh == "BEND_ANGLE_ONLY":
        return np.broadcast_to(j_gate, comp.shape).copy()
    if beh == "SOFT_TISSUE":
        return np.clip(c_gate * (0.35 + 0.65 * j_gate), 0.0, 1.0)
    if beh == "SKIN_CREASES":
        return np.clip(c_gate * (0.25 + 0.75 * j_gate), 0.0, 1.0)
    if beh == "STRETCHED_AREA":
        s_gate = _smoothstep(2.0, 35.0, stre * sens)
        return np.clip(np.maximum(s_gate, 0.6 * j_gate) * (0.3 + 0.7 * j_gate), 0.0, 1.0)
    return np.clip(c_gate * j_gate, 0.0, 1.0)


def _euler_xyz_matrix(rot_deg):
    rx, ry, rz = [math.radians(float(a)) for a in (rot_deg or (0.0, 0.0, 0.0))[:3]]
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    mx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float64)
    my = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float64)
    mz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    return mz @ my @ mx


def evaluate_zones_detailed(
    verts_rest,
    zones,
    *,
    scale_xyz=(1.0, 1.0, 1.0),
    bend_factor=1.0,
    lean_dir_xy=(0.0, -1.0),
    skin_masks=None,
    default_density=8.0,
    default_strength_mm=3.0,
):
    """Evaluate per-vertex spatial zone weights, dominant zone slot, and rest-space metric fold coords.

    Operates in metre-scaled rest space (``verts_rest * scale_xyz``) so centimetre-scale FBX imports
    (``scale=0.01``) get exact metre-calibrated zones. Uses optional ``skin_masks`` (dict keyed by
    ``zone_id``) so waist zones do not bleed onto hanging arms and left legs do not bleed onto right.

    Returns dict with:
      - ``fold_mask``: ``(V,)`` float64 in ``[0..1]``
      - ``stretch_mask``: ``(V,)`` float64 in ``[0..1]``
      - ``zone_slot``: ``(V,)`` int32 dominant enabled zone index ``0..N-1`` (``-1`` if none)
      - ``zone_bend_only``: ``(V,)`` float64 in ``[0..1]`` (1.0 only on vertices dominated by BEND_ANGLE_ONLY)
      - ``zone_density``: ``(V,)`` float64 per-vertex density
      - ``zone_strength``: ``(V,)`` float64 per-vertex strength_mm
      - ``fold_coord``: ``(V, 3)`` float64 rest-space bone-aligned metric coords ``(along_m, around_m, radial_m)``
      - ``per_zone_coverage_pct``: dict ``{zone_id: pct}``
    """
    pts_raw = np.asarray(verts_rest, dtype=np.float64)
    n_v = len(pts_raw)
    sc = np.maximum(np.abs(np.asarray(scale_xyz[:3], dtype=np.float64)), 1e-6)
    pts_m = pts_raw * sc[None, :]

    fold_mask = np.zeros(n_v, dtype=np.float64)
    stretch_mask = np.zeros(n_v, dtype=np.float64)
    zone_slot = np.full(n_v, -1, dtype=np.int32)
    zone_best_w = np.zeros(n_v, dtype=np.float64)
    zone_bend_only = np.zeros(n_v, dtype=np.float64)
    zone_density = np.full(n_v, float(default_density), dtype=np.float64)
    zone_strength = np.full(n_v, float(default_strength_mm), dtype=np.float64)
    # Default metric rest coord falls back to metre-scaled object position when outside all zones.
    fold_coord = pts_m.copy()
    per_zone_cov = {}

    if n_v == 0 or not zones:
        return {
            "fold_mask": fold_mask,
            "stretch_mask": stretch_mask,
            "zone_slot": zone_slot,
            "zone_bend_only": zone_bend_only,
            "zone_density": zone_density,
            "zone_strength": zone_strength,
            "fold_coord": fold_coord,
            "per_zone_coverage_pct": per_zone_cov,
        }

    bf = max(0.0, min(1.0, float(bend_factor)))
    ld = np.asarray(lean_dir_xy[:2], dtype=np.float64)
    ld_n = np.linalg.norm(ld)
    ld = (ld / ld_n) if ld_n > 1e-6 else np.array([0.0, -1.0])
    smap = skin_masks or {}

    for z_idx, z in enumerate(zones):
        zid = str(z.get("zone_id") or f"zone_{z_idx}")
        if not z.get("enabled", True):
            per_zone_cov[zid] = 0.0
            continue
        beh = str(z.get("behavior") or "DYNAMIC_CREASES").upper()
        c_raw = np.asarray(z.get("center") or (0.0, 0.0, 0.5), dtype=np.float64)[:3]
        c_m = c_raw * sc
        rot = z.get("rotation_deg") or (0.0, 0.0, 0.0)
        grow = (0.55 + 0.45 * bf) if z.get("grow_from_bend", True) else 1.0
        half_along = max(0.01, 0.5 * float(z.get("along_cm") or 12.0) * 0.01 * grow)
        half_across = max(0.005, 0.5 * float(z.get("across_cm") or 9.0) * 0.01 * grow)
        wrap = bool(z.get("wrap", True))
        all_round = bool(z.get("all_round", False))
        mirror = bool(z.get("mirror", False))

        centers = [c_m]
        rots = [rot]
        if mirror and abs(float(c_m[0])) > 1e-3:
            centers.append(np.array([-c_m[0], c_m[1], c_m[2]], dtype=np.float64))
            rots.append((rot[0], -rot[1], -rot[2]))

        z_w = np.zeros(n_v, dtype=np.float64)
        z_coord = np.zeros((n_v, 3), dtype=np.float64)
        for c_vec, r_deg in zip(centers, rots):
            rmat = _euler_xyz_matrix(r_deg)
            # Local frame: X = circumferential/along crease, Y = depth/front-back, Z = limb/compression axis.
            loc = (pts_m - c_vec[None, :]) @ rmat
            w_across = 1.0 - _smoothstep(0.55 * half_across, 1.15 * half_across, np.abs(loc[:, 2]))
            rad_xy = np.hypot(loc[:, 0], loc[:, 1])
            if all_round:
                w_rad = 1.0 - _smoothstep(0.35 * half_along, 1.35 * half_along, np.abs(rad_xy - 0.65 * half_along))
                ang_dot = (loc[:, 0] * ld[0] + loc[:, 1] * ld[1]) / np.maximum(rad_xy, 1e-5)
                lean_bias = 0.45 + 0.55 * np.clip(0.5 + 0.5 * ang_dot, 0.0, 1.0)
                w = w_across * np.maximum(w_rad, 0.35) * lean_bias
            elif wrap:
                rad_cyl = np.hypot(loc[:, 0] / half_along, loc[:, 1] / (half_along * 0.95))
                w_cyl = 1.0 - _smoothstep(0.65, 1.30, rad_cyl)
                w = w_across * w_cyl
            else:
                w_along = 1.0 - _smoothstep(0.55 * half_along, 1.15 * half_along, np.abs(loc[:, 0]))
                w_depth = 1.0 - _smoothstep(0.45 * half_along, 1.25 * half_along, np.abs(loc[:, 1]))
                w = w_along * w_across * w_depth

            # Cylindrical arc-length around the limb + metric axial coordinate: zero Z-singularity, zero swimming!
            mean_r = max(0.025, float(np.median(rad_xy[w > 0.1])) if np.any(w > 0.1) else 0.06)
            theta = np.arctan2(loc[:, 1], loc[:, 0])
            # Coordinate convention: X = compression/limb axis (waves run perpendicular to limb!),
            # Y = circumferential arc-length along crease ridge (in metres), Z = radial depth.
            cand_coord = np.column_stack([loc[:, 2], theta * mean_r, rad_xy - mean_r])
            take = w > z_w
            z_w = np.where(take, w, z_w)
            z_coord = np.where(take[:, None], cand_coord, z_coord)

        # Multiply by bone skin-weight isolation mask when provided (prevents waist -> arm bleed).
        if zid in smap:
            sm_arr = np.asarray(smap[zid], dtype=np.float64)
            if len(sm_arr) == n_v and float(sm_arr.max()) > 1e-4:
                z_w *= np.clip(sm_arr, 0.0, 1.0)

        per_zone_cov[zid] = round(float(np.mean(z_w > 0.05) * 100.0), 2)

        if beh == "STRETCHED_AREA":
            stretch_mask = np.maximum(stretch_mask, z_w)
            # Stretched areas can also bind a slot if no fold zone owns those vertices yet.
            claim = (z_w > 0.05) & (z_w > zone_best_w)
            zone_slot = np.where(claim, z_idx, zone_slot)
            zone_best_w = np.where(claim, z_w, zone_best_w)
        else:
            fold_mask = np.maximum(fold_mask, z_w)
            claim = (z_w > 0.01) & (z_w >= zone_best_w)
            zone_slot = np.where(claim, z_idx, zone_slot)
            zone_best_w = np.where(claim, z_w, zone_best_w)
            zone_bend_only = np.where(claim, 1.0 if beh == "BEND_ANGLE_ONLY" else 0.0, zone_bend_only)
            z_den = float(z.get("density") if z.get("density") is not None else default_density)
            z_str = float(z.get("strength_mm") if z.get("strength_mm") is not None else default_strength_mm)
            zone_density = np.where(claim, z_den, zone_density)
            zone_strength = np.where(claim, z_str, zone_strength)
            fold_coord = np.where(claim[:, None], z_coord, fold_coord)

    return {
        "fold_mask": np.clip(fold_mask, 0.0, 1.0),
        "stretch_mask": np.clip(stretch_mask, 0.0, 1.0),
        "zone_slot": zone_slot,
        "zone_bend_only": zone_bend_only,
        "zone_density": zone_density,
        "zone_strength": zone_strength,
        "fold_coord": fold_coord,
        "per_zone_coverage_pct": per_zone_cov,
    }


def evaluate_zone_weights(verts_rest, zones, *, scale_xyz=(1.0, 1.0, 1.0), bend_factor=1.0, lean_dir_xy=(0.0, -1.0)):
    """Backward-compatible wrapper returning ``(fold_mask, stretch_mask)`` float64 arrays."""
    res = evaluate_zones_detailed(
        verts_rest, zones, scale_xyz=scale_xyz, bend_factor=bend_factor, lean_dir_xy=lean_dir_xy,
    )
    return res["fold_mask"], res["stretch_mask"]


def evaluate_procedural_creases(
    coords_uv,
    gate,
    *,
    shape="PINCH_POINTS",
    density=8.0,
    min_spacing_mm=None,
    max_spacing_mm=None,
    pinch=0.75,
    uneven_height=0.70,
    softness=0.50,
    thin_lines=0.0,
    grain_angle_deg=0.0,
    grain_influence=0.25,
    irregularity=0.50,
    branching=0.30,
    strength_mm=3.0,
    shadow=0.60,
    shadow_blend="DARKEN",
    sheen=0.10,
    base_color=(0.75, 0.75, 0.78),
    custom_colors=False,
    shadow_color=None,
    highlight_color=(0.95, 0.96, 1.0),
    base_alpha=1.0,
    denser_folds=1.0,
    stretch_gate=0.0,
    stretch_transparency=0.0,
    distance_m=2.0,
    distance_cull_enabled=False,
    distance_cull_m=8.0,
):
    """Evaluate wavelength-calibrated procedural crease height, recessed relief, lighting & alpha.

    Matches both ``shader_graph.py`` and ``emitters.py``:
      - ``crease_depth`` in ``[0..1]`` is 1 inside crease valleys, 0 on crests.
      - ``height_mm`` is ``-crease_depth * strength_mm`` (valleys recess inward; crests stay raised).
      - Spatial frequency derives from ``fold_angular_freq_rad_per_m`` so wavelength matches identically.
    """
    uv = np.asarray(coords_uv, dtype=np.float64).reshape(-1, 2)
    g = np.broadcast_to(np.asarray(gate, dtype=np.float64), (len(uv),)).copy()
    sg = np.broadcast_to(np.asarray(stretch_gate, dtype=np.float64), (len(uv),)).copy()

    if distance_cull_enabled:
        d_max = max(1.0, float(distance_cull_m))
        cull = 1.0 - _smoothstep((2.0 / 3.0) * d_max, d_max, float(distance_m))
        g *= float(cull)
        sg *= float(cull)

    ang = math.radians(float(grain_angle_deg) * max(0.0, min(1.0, float(grain_influence))))
    ca, sa = math.cos(ang), math.sin(ang)
    # Coords: x = compression axis (primary wave phase), y = along crease ridge.
    x = uv[:, 0] * ca - uv[:, 1] * sa
    y = uv[:, 0] * sa + uv[:, 1] * ca

    freq = fold_angular_freq_rad_per_m(density, min_spacing_mm, max_spacing_mm)
    irreg = max(0.0, min(1.0, float(irregularity)))
    warp = (0.22 * irreg * np.sin(y * freq * 0.43 + 1.3) + 0.14 * irreg * np.cos(x * freq * 0.37 - 0.7)) / max(freq, 1.0)

    sh = str(shape or "PINCH_POINTS").upper()
    if sh == "ROLLS":
        primary = np.sin((x + warp) * freq)
        branch = np.sin((x + 0.5 * y + warp * 1.4) * freq * 1.618) * float(branching) * 0.45
        raw = primary + branch
        sharp = 1.0 + 2.5 * max(0.0, min(1.0, float(thin_lines))) * (1.0 - 0.5 * float(softness))
        valley = np.power(np.clip(0.5 - 0.5 * np.tanh(raw * sharp), 0.0, 1.0), 1.0 + 1.5 * float(thin_lines))
        crest = np.clip(0.5 + 0.5 * np.tanh(raw * (1.5 - 0.7 * float(softness))), 0.0, 1.0)
    elif sh == "ARCS":
        r = np.hypot(x, y)
        raw = np.sin((r + warp * 0.4) * freq)
        valley = np.clip(0.5 - 0.5 * raw, 0.0, 1.0)
        crest = 0.5 + 0.5 * raw
    elif sh == "ZIGZAG":
        zig = np.abs(((y * freq * 0.15) % 2.0) - 1.0)
        raw = np.sin((x + 0.08 * zig + warp * 0.3) * freq)
        valley = np.clip(0.5 - 0.5 * raw, 0.0, 1.0)
        crest = 0.5 + 0.5 * raw
    elif sh == "STACK":
        raw = np.sin((x + 0.015 * np.sin(y * freq * 0.25) + warp * 0.25) * freq)
        valley = np.clip(0.5 - 0.5 * raw, 0.0, 1.0)
        crest = 0.5 + 0.5 * raw
    else:  # PINCH_POINTS (normalized interlocking staggered pinch packets)
        p1 = np.sin((x + warp) * freq) * np.cos((y * 0.55 + 0.02 * np.sin(x * freq * 0.5)) * freq)
        p2 = np.sin((x + warp * 1.3) * freq + math.pi * 0.5) * np.sin(y * freq * 0.55)
        pinch_w = max(0.0, min(1.0, float(pinch)))
        raw = (1.0 - 0.55 * pinch_w) * np.sin((x + warp) * freq) + (0.55 * pinch_w) * (0.65 * p1 + 0.35 * p2)
        valley = np.power(np.clip(0.5 - 0.5 * np.tanh(raw * (1.8 - 0.8 * float(softness))), 0.0, 1.0), 1.0 + 0.8 * pinch_w)
        crest = np.clip(0.5 + 0.5 * np.tanh(raw * (1.6 - 0.7 * float(softness))), 0.0, 1.0)

    uneven = 1.0 - 0.45 * float(uneven_height) * (0.5 + 0.5 * np.sin(y * freq * 0.31 + x * freq * 0.23))
    crease_depth = np.clip(valley * g * uneven, 0.0, 1.0)
    ridge_hi = np.clip((crest - 0.50) * 2.0 * g * uneven, 0.0, 1.0)
    # Recessed valleys: negative height_mm inside creases!
    height_mm = -crease_depth * float(strength_mm)

    base = np.broadcast_to(np.asarray(base_color, dtype=np.float64)[:3], (len(uv), 3)).copy()
    blend = str(shadow_blend or "DARKEN").upper()
    if shadow_color is not None and (custom_colors or blend == "REPLACE"):
        sh_col = np.asarray(shadow_color, dtype=np.float64)[:3]
    elif blend == "REPLACE":
        sh_col = np.asarray(DEFAULT_REPLACE_COLOR, dtype=np.float64)
    else:
        sh_col = np.array([0.04, 0.04, 0.05], dtype=np.float64)
    hi_col = np.asarray(highlight_color if custom_colors else (0.96, 0.97, 1.0), dtype=np.float64)[:3]
    sh_fac = np.clip(crease_depth * float(shadow), 0.0, 1.0)[:, None]

    if blend == "REPLACE":
        lit = base * (1.0 - sh_fac) + sh_col[None, :] * sh_fac
    elif blend == "MULTIPLY":
        lit = base * (1.0 - sh_fac) + (base * sh_col[None, :]) * sh_fac
    else:  # DARKEN (multiplicative crevice darkening works even on dark charcoal/navy cloth!)
        lit = base * (1.0 - 0.72 * sh_fac)

    lit = np.clip(lit + hi_col[None, :] * (ridge_hi * float(sheen) * 0.45)[:, None], 0.0, 1.0)

    a0 = float(base_alpha)
    df_boost = max(0.0, float(denser_folds) - 1.0) * crease_depth * 0.45
    st_thin = max(0.0, float(stretch_transparency)) * sg * 0.28
    alpha = np.clip(a0 + df_boost - st_thin, 0.08, 1.0)

    return {
        "height_mm": height_mm,
        "crease_depth": crease_depth,
        "ridge_highlight": ridge_hi,
        "color": lit,
        "alpha": alpha,
    }


def rasterize_drawn_creases(strokes, *, picture_size=256, domain_size_cm=24.0):
    """Bounding-box-accelerated drawn crease & stamp rasterizer -> recessed depth + OpenGL tangent normals."""
    res = 256 if int(picture_size) <= 256 else (512 if int(picture_size) <= 512 else 1024)
    depth = np.zeros((res, res), dtype=np.float64)
    dom_mm = max(20.0, float(domain_size_cm) * 10.0)

    for st in strokes or ():
        pts_raw = np.asarray(st.get("points") or (), dtype=np.float64)
        if len(pts_raw) < 2:
            continue
        pts2 = pts_raw[:, :2].copy()
        thick_uv = max(0.004, (float(st.get("thickness_mm", 10.0)) / dom_mm) * 0.5)
        strength = max(0.1, min(1.0, float(st.get("strength", 1.0))))
        stamp = str(st.get("stamp_shape", "LINE")).upper()
        rot_deg = float(st.get("stamp_rotation_deg", 0.0))

        # Apply optional stamp rotation around stroke centroid.
        if abs(rot_deg) > 1e-4:
            ctr = pts2.mean(axis=0)
            rad = math.radians(rot_deg)
            ca, sa = math.cos(rad), math.sin(rad)
            rel = pts2 - ctr
            pts2 = ctr + np.column_stack([rel[:, 0] * ca - rel[:, 1] * sa, rel[:, 0] * sa + rel[:, 1] * ca])

        # Expand ARC stamp into a smooth quadratic arch polyline if only 2 points were supplied.
        if stamp == "ARC" and len(pts2) == 2:
            p0, p1 = pts2[0], pts2[1]
            d = p1 - p0
            perp = np.array([-d[1], d[0]], dtype=np.float64) * 0.25
            ts = np.linspace(0.0, 1.0, 9)
            pts2 = np.array([(1.0 - t) * p0 + t * p1 + 4.0 * t * (1.0 - t) * perp for t in ts], dtype=np.float64)

        pad = thick_uv * 3.5
        u_lo = max(0.0, float(pts2[:, 0].min()) - pad)
        u_hi = min(1.0, float(pts2[:, 0].max()) + pad)
        v_lo = max(0.0, float(pts2[:, 1].min()) - pad)
        v_hi = min(1.0, float(pts2[:, 1].max()) + pad)
        x0, x1 = max(0, int(math.floor(u_lo * res))), min(res, int(math.ceil(u_hi * res)))
        y0, y1 = max(0, int(math.floor(v_lo * res))), min(res, int(math.ceil(v_hi * res)))
        if x1 <= x0 or y1 <= y0:
            continue

        ys, xs = np.mgrid[y0:y1, x0:x1].astype(np.float64)
        u = (xs + 0.5) / float(res)
        v = (ys + 0.5) / float(res)

        min_d2 = np.full(u.shape, 1e9, dtype=np.float64)
        for i in range(len(pts2) - 1):
            ax, ay = float(pts2[i, 0]), float(pts2[i, 1])
            bx, by = float(pts2[i + 1, 0]), float(pts2[i + 1, 1])
            dx, dy = bx - ax, by - ay
            seg_len2 = max(dx * dx + dy * dy, 1e-10)
            proj = np.clip(((u - ax) * dx + (v - ay) * dy) / seg_len2, 0.0, 1.0)
            d2 = (u - (ax + proj * dx)) ** 2 + (v - (ay + proj * dy)) ** 2
            min_d2 = np.minimum(min_d2, d2)

        dist = np.sqrt(min_d2)
        if stamp == "PINCH":
            val = strength * (
                np.exp(-0.5 * (dist / (thick_uv * 0.55)) ** 2)
                - 0.35 * np.exp(-0.5 * ((dist - thick_uv * 1.1) / (thick_uv * 0.6)) ** 2)
            )
            depth[y0:y1, x0:x1] = np.clip(depth[y0:y1, x0:x1] + np.maximum(0.0, val), 0.0, 1.0)
        elif stamp == "V_CREASE":
            val = strength * np.maximum(0.0, 1.0 - dist / (thick_uv * 1.6))
            depth[y0:y1, x0:x1] = np.maximum(depth[y0:y1, x0:x1], val)
        else:
            profile = np.exp(-0.5 * (dist / thick_uv) ** 2)
            depth[y0:y1, x0:x1] = np.maximum(depth[y0:y1, x0:x1], strength * profile)

    # Recessed crease relief: height = -depth -> OpenGL (+Y up) tangent-space normal.
    gy, gx = np.gradient(-depth)
    scale = float(res) * 0.035
    nx = -gx * scale
    ny = -gy * scale
    nz = np.ones_like(depth)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz)
    normal_rgba = np.ones((res, res, 4), dtype=np.float32)
    normal_rgba[..., 0] = (0.5 * (nx / nlen) + 0.5).astype(np.float32)
    normal_rgba[..., 1] = (0.5 * (ny / nlen) + 0.5).astype(np.float32)
    normal_rgba[..., 2] = (0.5 * (nz / nlen) + 0.5).astype(np.float32)
    normal_rgba[..., 3] = depth.astype(np.float32)
    return depth.astype(np.float32), normal_rgba


def detect_resting_wrinkle_spots(image_rgba, *, max_patches=4, grid=8):
    """Auto-scan an outfit texture for high-frequency painted wrinkle patches & smooth source swatches."""
    img = np.asarray(image_rgba, dtype=np.float64)
    if img.ndim != 3 or img.shape[0] < 16 or img.shape[1] < 16:
        return []
    h, w = img.shape[0], img.shape[1]
    lum = 0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]
    lap = np.zeros_like(lum)
    lap[1:-1, 1:-1] = np.abs(
        4.0 * lum[1:-1, 1:-1] - lum[:-2, 1:-1] - lum[2:, 1:-1] - lum[1:-1, :-2] - lum[1:-1, 2:]
    )

    g = max(4, min(16, int(grid)))
    th, tw = max(2, h // g), max(2, w // g)
    tiles = []
    for ty in range(g):
        y0, y1 = ty * th, h if ty == g - 1 else (ty + 1) * th
        for tx in range(g):
            x0, x1 = tx * tw, w if tx == g - 1 else (tx + 1) * tw
            tiles.append({
                "tx": tx, "ty": ty,
                "uv_box": [round(x0 / w, 4), round(y0 / h, 4), round(x1 / w, 4), round(y1 / h, 4)],
                "energy": float(np.mean(lap[y0:y1, x0:x1])),
                "mean_rgb": np.mean(img[y0:y1, x0:x1, :3], axis=(0, 1)),
            })

    energies = np.array([t["energy"] for t in tiles], dtype=np.float64)
    med_e = float(np.median(energies))
    hi_tiles = sorted([t for t in tiles if t["energy"] > max(med_e * 1.35, 1e-3)], key=lambda x: x["energy"], reverse=True)
    smooth_tiles = sorted(tiles, key=lambda x: x["energy"])[: max(4, len(tiles) // 3)]

    patches = []
    for idx, ht in enumerate(hi_tiles[: max(1, min(8, int(max_patches)))]):
        best_src, best_score = None, 1e9
        for st in smooth_tiles:
            if st["tx"] == ht["tx"] and st["ty"] == ht["ty"]:
                continue
            col_dist = float(np.linalg.norm(st["mean_rgb"] - ht["mean_rgb"]))
            sp_dist = math.hypot(st["tx"] - ht["tx"], st["ty"] - ht["ty"]) / float(g)
            score = col_dist * 3.0 + sp_dist * 0.4 + st["energy"] * 5.0
            if score < best_score:
                best_score, best_src = score, st
        if best_src is None:
            continue
        patches.append({
            "patch_id": f"auto_wrinkle_{idx + 1}",
            "target_uv_box": ht["uv_box"],
            "source_uv_box": best_src["uv_box"],
            "wrinkle_energy": round(ht["energy"], 5),
            "hide_when_straight": 1.0,
            "show_when_bent": 0.65,
            "keep_stitch_size": True,
            "green_box_scale": 0.75,
        })
    return patches


def synthesize_resting_wrinkle_suppression(image_rgba, patches):
    """Non-destructively build a smooth-patched rest texture + feathered patch mask in Alpha.

    Stores the pure smooth-swatch RGB in channels 0..2 and the feathered patch mask ``[0..1]`` in
    channel 3 (Alpha) — without squaring ``hide_when_straight`` — so the shader applies exact
    ``mix(hide_when_straight, 1.0 - show_when_bent, raw_gate) * mask`` only inside patched spots,
    preserving every untouched region and downstream tint/mix node!
    """
    src = np.asarray(image_rgba, dtype=np.float32)
    out = src.copy()
    h, w = src.shape[0], src.shape[1]
    mask = np.zeros((h, w), dtype=np.float32)
    if not patches:
        out[..., 3] = 0.0
        return out, mask

    for p in patches[:8]:
        tb = p.get("target_uv_box") or [0.35, 0.35, 0.55, 0.55]
        sb = p.get("source_uv_box") or [0.10, 0.10, 0.25, 0.25]
        scale = max(0.1, min(1.0, float(p.get("green_box_scale", 0.75))))
        keep_stitch = bool(p.get("keep_stitch_size", True))

        tx0 = max(0, min(w - 1, int(round(tb[0] * w))))
        ty0 = max(0, min(h - 1, int(round(tb[1] * h))))
        tx1 = max(tx0 + 1, min(w, int(round(tb[2] * w))))
        ty1 = max(ty0 + 1, min(h, int(round(tb[3] * h))))

        scx, scy = 0.5 * (sb[0] + sb[2]), 0.5 * (sb[1] + sb[3])
        shw = 0.5 * max(0.01, (sb[2] - sb[0]) * scale)
        shh = 0.5 * max(0.01, (sb[3] - sb[1]) * scale)
        sx0 = max(0, min(w - 1, int(round((scx - shw) * w))))
        sy0 = max(0, min(h - 1, int(round((scy - shh) * h))))
        sx1 = max(sx0 + 1, min(w, int(round((scx + shw) * w))))
        sy1 = max(sy0 + 1, min(h, int(round((scy + shh) * h))))

        sw, sh = sx1 - sx0, sy1 - sy0
        tw, th = tx1 - tx0, ty1 - ty0
        yy, xx = np.mgrid[0:th, 0:tw]

        if keep_stitch:
            def _mirror_idx(idx_arr, span):
                if span <= 1:
                    return np.zeros_like(idx_arr)
                period = 2 * span - 2
                m = np.mod(idx_arr, period)
                return np.where(m < span, m, period - m)

            ry = sy0 + _mirror_idx(yy, sh)
            rx = sx0 + _mirror_idx(xx, sw)
        else:
            ry = sy0 + np.clip((yy * sh) // max(1, th), 0, sh - 1)
            rx = sx0 + np.clip((xx * sw) // max(1, tw), 0, sw - 1)

        patch_px = src[ry, rx, :3]
        fu = np.minimum((xx + 0.5) / max(1.0, tw * 0.18), (tw - xx - 0.5) / max(1.0, tw * 0.18))
        fv = np.minimum((yy + 0.5) / max(1.0, th * 0.18), (th - yy - 0.5) / max(1.0, th * 0.18))
        feather = np.clip(np.minimum(fu, fv), 0.0, 1.0).astype(np.float32)
        out[ty0:ty1, tx0:tx1, :3] = out[ty0:ty1, tx0:tx1, :3] * (1.0 - feather[..., None]) + patch_px * feather[..., None]
        mask[ty0:ty1, tx0:tx1] = np.maximum(mask[ty0:ty1, tx0:tx1], feather)

    # Pack exact feathered patch mask into Alpha channel for shader-side mix!
    out[..., 3] = mask
    return out, mask
