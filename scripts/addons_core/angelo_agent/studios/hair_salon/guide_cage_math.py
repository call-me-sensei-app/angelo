# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Coupled 6-Group Hair Guide Cage Generator & SalonGuide IR Bridge (zero bpy).

Evaluates 6 anatomical, layer-ordered hair guide groups (Sideburns, Back L1, Side L1, Back L2,
Side L2, Bangs) from bounded coupled macro parameters on any character's cranial ``HeadFrame``,
runs the visibility-invariant curve-level overlap-order solver + swept-surface audit, and emits
canonical ``SalonGuide`` IR strands.
"""

from dataclasses import dataclass
import math

import numpy as np

from .compiler import SalonGuide, default_head_frame
from .guide_cage_overlap import (
    audit_swept_geometry,
    compute_baseline_delta_rms_mm,
    local_to_world,
    measure_overlap_violations,
    push_outside_head_and_neck,
    solve_overlap_order,
)
from .guide_cage_spec import (
    GUIDE_CAGE_GROUP_ORDER,
    GUIDE_CAGE_GROUPS,
    default_guide_cage_config,
    validate_guide_cage_config,
)


@dataclass
class CageGuide:
    """Single evaluated 3D guide curve belonging to one of the 6 anatomical groups."""

    lock_id: str
    group_id: str
    lane: int
    side: int               # -1 left, 0 center, +1 right
    overlap_rank: int
    is_inner: bool
    color_hex: str
    points: np.ndarray      # [N, 3] world xyz
    widths_m: np.ndarray    # [N] meters
    thickness_m: float
    az_deg: float
    el_deg: float
    root_xyz: np.ndarray    # [3] world root origin
    visible: bool = True
    profile: str = "CRESCENT"
    twist_rad: object = None


def _unit(v):
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-10 else np.array([0.0, 0.0, 1.0], dtype=np.float64)


def _parting_root_local(head, part_x_m, y_frac, front_edge_m):
    """Sample a cranial dome root point along the shifted crown parting arc."""
    rx, ry, rz = float(head.radii[0]), float(head.radii[1]), float(head.radii[2])
    px = max(-0.62 * rx, min(0.62 * rx, float(part_x_m)))
    py = float(y_frac) * (0.58 * ry) + max(0.0, float(y_frac) + 0.14) * float(front_edge_m) * 0.45
    py = max(-0.68 * ry, min(0.74 * ry, py))
    rem = max(0.16, 1.0 - (px / max(rx, 1e-5)) ** 2 - (py / max(ry, 1e-5)) ** 2)
    return np.array([px, py, rz * math.sqrt(rem)], dtype=np.float64)


def _build_curved_drape(
    head, root_loc, target_az_deg, length_m, *,
    lift_m, shell_offset_m, curl_factor, sweep_rad, volume_scale,
    n_pts, is_bangs=False, back_flatten=0.0, width_m=0.025,
):
    """Integrate a smooth C2 kink-free anime hair guide curve from a cranial root around the head."""
    rx, ry, rz = float(head.radii[0]), float(head.radii[1]), float(head.radii[2])
    hu_s = float(head.hu) / 0.23
    u = np.linspace(0.0, 1.0, int(n_pts))
    pts_loc = np.zeros((int(n_pts), 3), dtype=np.float64)

    az_r = math.radians(float(target_az_deg))
    dir_x, dir_y = math.sin(az_r), math.cos(az_r)
    tang_x, tang_y = math.cos(az_r), -math.sin(az_r)

    rn = _unit(root_loc / np.maximum(head.radii * head.radii, 1e-8))
    crown_f = max(0.0, min(1.0, (float(root_loc[2]) / max(rz, 1e-5) - 0.45) / 0.45))
    # Smooth dome-tangent crown cushion (tightly anchored <= 9 mm off skull; zero floating roots!)
    cushion_m = 0.0 if is_bangs else min(0.0060 * hu_s, max(0.0, (float(lift_m) - 0.013 * head.hu) * 0.65 * crown_f))
    p0 = root_loc + rn * (0.0030 * hu_s + 0.09 * max(0.0, float(shell_offset_m))) + np.array([0.0, 0.0, cushion_m], dtype=np.float64)
    r0_xy = math.hypot(p0[0], p0[1])

    r_horiz = 1.0 / math.sqrt((dir_x / max(rx, 1e-5)) ** 2 + (dir_y / max(ry, 1e-5)) ** 2)
    r_shell = max(r0_xy + 0.004 * hu_s, r_horiz * float(volume_scale) + float(shell_offset_m))
    belly_scale = (1.0 - 0.35 * float(back_flatten)) * (0.82 if is_bangs else 1.0)

    for k, uk in enumerate(u):
        s_az = (1.0 - ((1.0 - uk) ** 1.45)) if is_bangs else (1.0 - ((1.0 - uk) ** 2.35))
        sweep_off = math.sin(min(math.pi * 0.65, uk * 1.4)) * float(sweep_rad) * (0.34 * length_m)

        expand = math.sin(min(math.pi * 0.5, uk * 1.65))
        belly = math.sin(math.pi * min(1.0, uk * 1.05)) * (0.036 * head.hu) * float(volume_scale) * belly_scale
        side_takeoff = (1.0 - crown_f) * float(lift_m) * 0.45 * math.sin(min(math.pi, uk * 1.8))
        r_target = r0_xy + (r_shell - r0_xy) * expand + belly + side_takeoff

        curl_env = max(0.0, (uk - 0.42) / 0.58) ** 1.65
        len_ratio = min(1.28, max(0.55, length_m / max(0.85 * head.hu, 1e-4)))
        eff_curl = max(-0.65, min(1.35, float(curl_factor)))
        curl_delta = -eff_curl * curl_env * (0.20 * head.hu) * len_ratio
        r_cur = max(0.45 * rx, r_target + curl_delta)

        merid_x = dir_x * r_cur + tang_x * sweep_off
        merid_y = dir_y * r_cur + tang_y * sweep_off
        x = p0[0] * (1.0 - s_az) + merid_x * s_az
        y = p0[1] * (1.0 - s_az) + merid_y * s_az

        if is_bangs:
            arch = uk * ((1.0 - uk) ** 2.4) * 2.4
            lift_z = float(lift_m) * 0.35 * arch
            z = p0[2] + lift_z - (0.38 * uk + 0.62 * (uk ** 1.55)) * float(length_m)
        elif crown_f > 0.25:
            arch = (uk ** 1.25) * ((1.0 - uk) ** 1.95) * 6.5
            len_lift = min(1.04, max(0.65, float(length_m) / max(0.84 * head.hu, 1e-4)))
            lift_z = float(lift_m) * len_lift * (2.72 * crown_f) * arch
            pillow_z = cushion_m * ((1.0 - uk) ** 1.45)
            drop = float(length_m) * (0.14 * (1.0 - crown_f) * uk + (1.0 - 0.14 * (1.0 - crown_f)) * (uk ** 2.15))
            z = (p0[2] - cushion_m) + pillow_z + lift_z - drop
            if eff_curl > 0.15 and uk > 0.70:
                z += 0.012 * head.hu * eff_curl * (((uk - 0.70) / 0.30) ** 2)
        else:
            drop = float(length_m) * (0.34 * uk + 0.66 * (uk ** 1.65))
            z = p0[2] - drop
            if eff_curl > 0.15 and uk > 0.70:
                z += 0.010 * head.hu * eff_curl * (((uk - 0.70) / 0.30) ** 2)

        pts_loc[k] = (x, y, z)

    pts_loc[0] = p0
    # Uniform arc-length resampling eliminates tiny 1-2 mm root-clumped segments that amplify k=1 kinks!
    seg_l = np.linalg.norm(np.diff(pts_loc, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg_l)])
    if cum[-1] > 1e-5:
        u_uni = np.linspace(0.0, float(cum[-1]), int(n_pts))
        pts_loc = np.column_stack([np.interp(u_uni, cum, pts_loc[:, c]) for c in range(3)])
    pts_w = local_to_world(head, pts_loc)
    return push_outside_head_and_neck(head, pts_w, 0.0030 * hu_s, width_m=width_m)


def _width_profile(base_w_m, n_pts, taper_pct):
    u = np.linspace(0.0, 1.0, int(n_pts))
    taper = float(np.clip(taper_pct, 15.0, 100.0)) / 100.0
    root_emerge = 0.34 + 0.66 * np.sin(0.5 * np.pi * np.minimum(1.0, u / 0.25))
    env = root_emerge * (0.88 + 0.28 * np.sin(np.pi * np.clip(u, 0.0, 1.0)) * (1.0 - 0.42 * (u ** 1.35)))
    tip_scale = max(0.08, 1.0 - 0.88 * taper)
    w = float(base_w_m) * env * (1.0 - (1.0 - tip_scale) * (u ** 1.85))
    w[-1] = max(0.0014, float(base_w_m) * tip_scale * 0.65)
    return w


def _side_angles(az_lo, az_hi, n_s):
    if n_s <= 1:
        return [0.5 * (float(az_lo) + float(az_hi))]
    return [float(a) for a in np.linspace(float(az_lo), float(az_hi), int(n_s))]


def _generate_group_guides(head, cfg, gid):
    """Generate all coupled guide curves for one anatomical group ``gid``."""
    gmeta = GUIDE_CAGE_GROUPS[gid]
    gl, go = cfg["globals"], cfg["groups"][gid]
    n_pts, count, visible = int(cfg["samples_v"]), int(go["count"]), bool(go["visible"])
    hu = float(head.hu)
    rx, ry, rz = float(head.radii[0]), float(head.radii[1]), float(head.radii[2])
    hu_s = hu / 0.23

    part_x_m = float(gl["part_x_mm"]) * 0.001
    front_edge_m = float(gl["front_edge_mm"]) * 0.001
    root_lift_scale = max(0.25, (float(gl["root_lift_pct"]) / 100.0) * (float(go["lift_pct"]) / 100.0))
    side_back_len_m = float(gl["side_back_length_mm"]) * 0.001
    layer_gap_m = float(gl["layer_spacing_mm"]) * 0.001
    group_len_m = float(go["length_mm"]) * 0.001
    rad_off_m = float(go["radial_offset_mm"]) * 0.001
    spread_deg = float(go["spread_deg"])
    sweep_rad = math.radians(float(go["sweep_deg"]))
    curl_factor = (float(gl["curl_inward_pct"]) + float(go["curl_pct"])) / 100.0
    vol_scale = float(gl["volume_pct"]) / 100.0
    w_scale = float(gl["strand_width_scale"]) * float(go["width_scale"])
    taper_pct = float(gl["tip_taper_pct"])
    prof = str(cfg.get("profile") or "CRESCENT")
    part_norm = max(-1.0, min(1.0, part_x_m / max(0.55 * rx, 1e-4)))
    guides = []

    if gid == "BANGS":
        az_half = max(18.0, min(44.0, 34.0 + 0.35 * spread_deg))
        base_len = max(0.055, 0.56 * hu + float(gl["bangs_length_mm"]) * 0.001 + group_len_m)
        base_w, thick = 0.025 * hu_s * w_scale, 0.0055 * hu_s
        for lane, az in enumerate(np.linspace(-az_half, az_half, count)):
            az_f = float(az)
            dx_part = math.sin(math.radians(az_f)) * rx - part_x_m
            side = 1 if dx_part >= 0.0 else -1
            # C-infinity smooth sweep transition across crown part (zero discontinuity at part_x_mm=0!)
            side_smooth = math.tanh(dx_part / max(0.22 * rx, 1e-4))
            t_edge = abs(az_f) / max(az_half, 1.0)
            root_part = _parting_root_local(head, part_x_m, 0.80 + 0.16 * (1.0 - t_edge), front_edge_m)
            hl_az = math.radians(az_f)
            hl_el = math.radians(54.0 - 8.0 * t_edge + float(gl["front_edge_mm"]) * 0.55)
            hl_loc = np.array([
                math.cos(hl_el) * math.sin(hl_az) * rx,
                math.cos(hl_el) * math.cos(hl_az) * ry,
                math.sin(hl_el) * rz,
            ], dtype=np.float64)
            blend_hl = 0.16 + 0.34 * (t_edge ** 1.15)
            root_loc = root_part * (1.0 - blend_hl) + hl_loc * blend_hl
            rn_s = float(np.linalg.norm(root_loc / np.maximum(head.radii, 1e-6)))
            if rn_s > 1e-6:
                root_loc = root_loc / rn_s
            len_i = base_len * (0.94 + 0.16 * (t_edge ** 1.3))
            part_sweep = side_smooth * 0.09 * (1.0 - 0.3 * abs(part_norm)) + (-0.18 * part_norm) + sweep_rad
            shell_off = 0.0175 * hu_s + 0.45 * max(0.0, layer_gap_m) + rad_off_m
            w_i = base_w * (0.90 + 0.18 * (1.0 - t_edge))
            pts = _build_curved_drape(
                head, root_loc, az_f, len_i,
                lift_m=(0.014 * hu) * root_lift_scale, shell_offset_m=shell_off,
                curl_factor=0.38 + 0.35 * curl_factor, sweep_rad=part_sweep,
                volume_scale=vol_scale, n_pts=n_pts, is_bangs=True, width_m=w_i,
            )
            guides.append(CageGuide(
                lock_id=f"cage_bangs_{lane:02d}", group_id=gid, lane=lane, side=side,
                overlap_rank=gmeta["overlap_rank"], is_inner=gmeta["is_inner"],
                color_hex=gmeta["color_hex"], points=pts,
                widths_m=_width_profile(w_i, n_pts, taper_pct),
                thickness_m=thick, az_deg=az_f % 360.0, el_deg=24.0,
                root_xyz=pts[0].copy(), visible=visible, profile=prof,
            ))
        return guides

    if gid == "SIDEBURNS":
        per_side, extra = max(1, count // 2), count - 2 * max(1, count // 2)
        base_len = max(0.050, 0.56 * hu + float(gl["sideburn_length_mm"]) * 0.001 + group_len_m)
        base_w, thick, lane = 0.018 * hu_s * w_scale, 0.0045 * hu_s, 0
        for side in (-1, 1):
            n_s = per_side + (1 if (side == 1 and extra > 0) else 0)
            for k_s, az_mag in enumerate(_side_angles(48.0, min(74.0, 64.0 + 0.4 * spread_deg), n_s)):
                az = float(side * az_mag)
                el_deg = 12.0 + 7.0 * (k_s / max(1, n_s - 1)) + float(gl["front_edge_mm"]) * 0.35
                az_r, el_r = math.radians(az), math.radians(el_deg)
                root_loc = np.array([
                    math.cos(el_r) * math.sin(az_r) * rx,
                    math.cos(el_r) * math.cos(az_r) * ry,
                    math.sin(el_r) * rz,
                ], dtype=np.float64)
                pts = _build_curved_drape(
                    head, root_loc, az, base_len * (0.95 + 0.10 * k_s),
                    lift_m=(0.005 * hu) * root_lift_scale,
                    shell_offset_m=0.0055 * hu_s + rad_off_m,
                    curl_factor=max(0.15, 0.45 + 0.40 * curl_factor),
                    sweep_rad=side * (-0.14) + sweep_rad,
                    volume_scale=vol_scale, n_pts=n_pts, is_bangs=False, width_m=base_w,
                )
                guides.append(CageGuide(
                    lock_id=f"cage_sideburns_{lane:02d}", group_id=gid, lane=lane, side=side,
                    overlap_rank=gmeta["overlap_rank"], is_inner=gmeta["is_inner"],
                    color_hex=gmeta["color_hex"], points=pts,
                    widths_m=_width_profile(base_w, n_pts, min(100.0, taper_pct + 8.0)),
                    thickness_m=thick, az_deg=az % 360.0, el_deg=el_deg,
                    root_xyz=pts[0].copy(), visible=visible, profile=prof,
                ))
                lane += 1
        return guides

    if gid in ("SIDE_L1", "SIDE_L2"):
        is_l2 = gid == "SIDE_L2"
        per_side, extra = max(1, count // 2), count - 2 * max(1, count // 2)
        base_len = max(0.06, (0.82 if not is_l2 else 0.90) * hu + side_back_len_m + group_len_m)
        base_w = (0.036 if not is_l2 else 0.044) * hu_s * w_scale
        thick, lane = (0.0060 if not is_l2 else 0.0066) * hu_s, 0
        for side in (-1, 1):
            n_s = per_side + (1 if (side == 1 and extra > 0) else 0)
            az_lo = max(54.0, 60.0 - 0.30 * spread_deg) if is_l2 else max(42.0, 46.0 - 0.35 * spread_deg)
            az_hi = min(124.0, 114.0 + 0.40 * spread_deg) if is_l2 else min(126.0, 114.0 + 0.45 * spread_deg)
            for k_s, az_mag in enumerate(_side_angles(az_lo, az_hi, n_s)):
                frac = 0.5 if n_s <= 1 else (k_s / float(n_s - 1))
                az = float(side * az_mag)
                if is_l2:
                    # Mid-crown parting sits cleanly behind front bangs and ahead of rear whorl
                    root_loc = _parting_root_local(
                        head, part_x_m + side * 0.12 * rx, 0.18 - 0.38 * frac, front_edge_m * (1.0 - frac),
                    )
                    el_deg = 56.0
                    shell_off = (0.0155 + max(-0.004, layer_gap_m)) * hu_s + rad_off_m
                    lift_m = (0.024 * hu) * root_lift_scale
                else:
                    el_deg = 22.0 + 10.0 * frac + (1.0 - frac) * float(gl["front_edge_mm"]) * 0.45
                    az_r, el_r = math.radians(az), math.radians(el_deg)
                    root_loc = np.array([
                        math.cos(el_r) * math.sin(az_r) * rx,
                        math.cos(el_r) * math.cos(az_r) * ry,
                        math.sin(el_r) * rz,
                    ], dtype=np.float64)
                    shell_off = 0.0090 * hu_s + rad_off_m
                    lift_m = (0.012 * hu) * root_lift_scale
                pts = _build_curved_drape(
                    head, root_loc, az, base_len * (0.96 + 0.08 * frac),
                    lift_m=lift_m, shell_offset_m=shell_off,
                    curl_factor=curl_factor, sweep_rad=sweep_rad,
                    volume_scale=vol_scale, n_pts=n_pts, width_m=base_w,
                )
                guides.append(CageGuide(
                    lock_id=f"cage_{gid.lower()}_{lane:02d}", group_id=gid, lane=lane, side=side,
                    overlap_rank=gmeta["overlap_rank"], is_inner=gmeta["is_inner"],
                    color_hex=gmeta["color_hex"], points=pts,
                    widths_m=_width_profile(base_w, n_pts, taper_pct),
                    thickness_m=thick, az_deg=az % 360.0, el_deg=el_deg,
                    root_xyz=pts[0].copy(), visible=visible, profile=prof,
                ))
                lane += 1
        return guides

    # BACK_L1 and BACK_L2
    is_l2 = gid == "BACK_L2"
    az_half = max(38.0, min(68.0, (54.0 if is_l2 else 62.0) + 0.45 * spread_deg))
    base_len = max(0.06, (0.78 if not is_l2 else 0.88) * hu + side_back_len_m + group_len_m)
    base_w = (0.036 if not is_l2 else 0.042) * hu_s * w_scale
    thick = (0.0062 if not is_l2 else 0.0068) * hu_s
    for lane, az in enumerate(np.linspace(180.0 - az_half, 180.0 + az_half, count)):
        az_f = float(az)
        side = 1 if az_f < 180.0 else (-1 if az_f > 180.0 else 0)
        rel_center = abs(az_f - 180.0) / max(az_half, 1.0)
        if is_l2:
            clamped_px = max(-0.62 * rx, min(0.62 * rx, part_x_m))
            whorl_x = max(-0.66 * rx, min(0.66 * rx, clamped_px * 0.78 + math.sin(math.radians(az_f)) * (0.14 * rx)))
            whorl_y = -0.44 * ry - 0.16 * ry * (1.0 - rel_center)
            rem = max(0.18, 1.0 - (whorl_x / max(rx, 1e-5)) ** 2 - (whorl_y / max(ry, 1e-5)) ** 2)
            root_loc = np.array([whorl_x, whorl_y, rz * math.sqrt(rem)], dtype=np.float64)
            el_deg = 54.0
            shell_off = (0.0140 + max(-0.004, layer_gap_m)) * hu_s + rad_off_m
            lift_m = (0.024 * hu) * root_lift_scale
        else:
            el_deg = 16.0 + 10.0 * (1.0 - rel_center)
            az_r, el_r = math.radians(az_f), math.radians(el_deg)
            root_loc = np.array([
                math.cos(el_r) * math.sin(az_r) * rx,
                math.cos(el_r) * math.cos(az_r) * ry,
                math.sin(el_r) * rz,
            ], dtype=np.float64)
            shell_off = 0.0085 * hu_s + rad_off_m
            lift_m = (0.011 * hu) * root_lift_scale
        pts = _build_curved_drape(
            head, root_loc, az_f, base_len * (1.02 - 0.06 * rel_center),
            lift_m=lift_m, shell_offset_m=shell_off,
            curl_factor=curl_factor, sweep_rad=sweep_rad,
            volume_scale=vol_scale, n_pts=n_pts, back_flatten=0.30 if not is_l2 else 0.0, width_m=base_w,
        )
        guides.append(CageGuide(
            lock_id=f"cage_{gid.lower()}_{lane:02d}", group_id=gid, lane=lane, side=side,
            overlap_rank=gmeta["overlap_rank"], is_inner=gmeta["is_inner"],
            color_hex=gmeta["color_hex"], points=pts,
            widths_m=_width_profile(base_w, n_pts, taper_pct),
            thickness_m=thick, az_deg=az_f % 360.0, el_deg=el_deg,
            root_xyz=pts[0].copy(), visible=visible, profile=prof,
        ))
    return guides


def compile_guide_cage(
    raw_cfg=None, *, head=None, preset=None, clamp_out_of_range=True,
    include_baseline=True, scalp_clearance_fn=None, scalp_eval_fn=None,
):
    """Compile a coupled 6-group hair guide cage on ``head`` (pure NumPy, zero bpy)."""
    hf = head if head is not None else default_head_frame()
    cfg, clamped = validate_guide_cage_config(raw_cfg, preset=preset, clamp_out_of_range=clamp_out_of_range)
    layer_spacing_m = float(cfg["globals"]["layer_spacing_mm"]) * 0.001

    guides = []
    for gid in GUIDE_CAGE_GROUP_ORDER:
        guides.extend(_generate_group_guides(hf, cfg, gid))

    viol_before, _gap_before, _scalp_before, _un_before = measure_overlap_violations(
        hf, guides, layer_spacing_m, scalp_eval_fn=scalp_eval_fn,
    )
    if cfg["auto_overlap_order"]:
        solve_overlap_order(
            hf, guides, layer_spacing_m=layer_spacing_m, max_passes=10,
            scalp_clearance_fn=scalp_clearance_fn,
        )
    elif scalp_clearance_fn is not None:
        scalp_clearance_fn(guides)

    viol_after, min_gap_mm, min_scalp_mm, unresolved = measure_overlap_violations(
        hf, guides, layer_spacing_m, scalp_eval_fn=scalp_eval_fn,
    )
    swept_audit = audit_swept_geometry(hf, guides, scalp_eval_fn=scalp_eval_fn)

    baseline_guides = []
    delta_rms_mm = 0.0
    baseline_preset = str(cfg.get("baseline_preset") or "ANIME_BOB")
    if include_baseline:
        base_cfg = default_guide_cage_config(baseline_preset)
        base_cfg["samples_v"] = cfg["samples_v"]
        for gid in GUIDE_CAGE_GROUP_ORDER:
            base_cfg["groups"][gid]["count"] = cfg["groups"][gid]["count"]
            baseline_guides.extend(_generate_group_guides(hf, base_cfg, gid))
        base_spacing_m = float(base_cfg["globals"]["layer_spacing_mm"]) * 0.001
        solve_overlap_order(hf, baseline_guides, layer_spacing_m=base_spacing_m, max_passes=8)
        delta_rms_mm = compute_baseline_delta_rms_mm(guides, baseline_guides)

    group_summary = {}
    for gid in GUIDE_CAGE_GROUP_ORDER:
        glist = [g for g in guides if g.group_id == gid]
        avg_len_mm = (
            float(np.mean([float(np.sum(np.linalg.norm(np.diff(g.points, axis=0), axis=1))) * 1000.0 for g in glist]))
            if glist else 0.0
        )
        group_summary[gid] = {
            "label": GUIDE_CAGE_GROUPS[gid]["label"], "color_hex": GUIDE_CAGE_GROUPS[gid]["color_hex"],
            "count": len(glist), "visible": bool(cfg["groups"][gid]["visible"]),
            "overlap_rank": GUIDE_CAGE_GROUPS[gid]["overlap_rank"],
            "avg_length_mm": round(avg_len_mm, 2), "lock_ids": [g.lock_id for g in glist],
        }

    return {
        "config": cfg,
        "head_frame": hf,
        "guides": guides,
        "baseline_guides": baseline_guides,
        "clamped_params": clamped,
        "telemetry": {
            "preset": cfg["preset"],
            "baseline_preset": baseline_preset,
            "group_count": len(GUIDE_CAGE_GROUP_ORDER),
            "total_guides": len(guides),
            "visible_guides": sum(1 for g in guides if g.visible),
            "auto_overlap_order": bool(cfg["auto_overlap_order"]),
            "overlap_violations_before": int(viol_before),
            "overlap_violations_after": int(viol_after),
            "unresolved_overlaps": unresolved,
            "min_inter_layer_gap_mm": min_gap_mm,
            "min_scalp_clearance_mm": min_scalp_mm,
            "baseline_delta_rms_mm": delta_rms_mm,
            "scalp_clearance_provenance": "evaluated_bvh" if (scalp_eval_fn is not None or scalp_clearance_fn is not None) else "ellipsoid_proxy",
            **swept_audit,
            "groups": group_summary,
        },
    }


def guide_cage_to_salon_guides(compiled):
    """Convert compiled ``CageGuide`` list into canonical ``SalonGuide`` IR strands (visibility-invariant)."""
    out = []
    for g in compiled["guides"]:
        if g.group_id == "BANGS":
            zone = "bangs"
        elif g.group_id in ("BACK_L1", "BACK_L2"):
            zone = "back"
        else:
            zone = "side_R" if g.side >= 0 else "side_L"
        out.append(SalonGuide(
            lock_id=g.lock_id,
            parent_id=g.group_id.lower(),
            step_id="guide_cage",
            role="base",
            lane=g.lane,
            zone=zone,
            group=f"group:{g.group_id.lower()}",
            points=g.points.copy(),
            widths_m=g.widths_m.copy(),
            thickness_m=float(g.thickness_m),
            twist_rad=np.zeros(len(g.points), dtype=np.float64),
            az_deg=float(g.az_deg),
            el_deg=float(g.el_deg),
            is_inner=bool(g.is_inner),
            profile=str(g.profile),
            bone_chain=(g.group_id in ("SIDE_L2", "BACK_L2", "BANGS")),
            cage_group=g.group_id,
            visible=bool(g.visible),
        ))
    return out


def reconstruct_post_salon_guides(base_guides, compiled_salon, cfg):
    """Build twisted ``CageGuide`` objects from all visible post-Salon emitted strands for faithful audit."""
    g_by_id = {g.lock_id: g for g in base_guides}
    out = []
    for sg in compiled_salon["guides"]:
        if not getattr(sg, "visible", True):
            continue
        bg = g_by_id.get(sg.lock_id)
        gid = sg.cage_group or (bg.group_id if bg is not None else "BACK_L2")
        pts = np.asarray(sg.points, dtype=np.float64)
        tw = np.asarray(sg.twist_rad, dtype=np.float64) if getattr(sg, "twist_rad", None) is not None else None
        out.append(CageGuide(
            lock_id=sg.lock_id, group_id=gid, lane=bg.lane if bg else 0, side=bg.side if bg else 0,
            overlap_rank=GUIDE_CAGE_GROUPS.get(gid, {}).get("overlap_rank", 4), is_inner=bool(sg.is_inner),
            color_hex=bg.color_hex if bg else "#8A6BE8", points=pts,
            widths_m=np.asarray(sg.widths_m, dtype=np.float64), thickness_m=float(sg.thickness_m),
            az_deg=float(sg.az_deg), el_deg=float(sg.el_deg), root_xyz=pts[0].copy(),
            visible=True, profile=cfg["profile"], twist_rad=tw,
        ))
    return out
