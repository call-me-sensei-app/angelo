# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python / lazy-NumPy biomechanical foot ground-contact deformation & load solver (NO_NUMPY_OK)."""

import math

from .detect import (  # noqa: F401
    _unit2,
    detect_foot_masks,
    resolve_facing_axis,
    resolve_facing_frame,
)
from .spec import COMBINED_ZONE_KEY, SPLIT_4_ZONE_KEYS

# Anatomical lateral ray positions in u in [-1 (medial/hallux), +1 (lateral/5th toe)].
_TOE_RAY_U = (-0.62, -0.20, 0.12, 0.42, 0.70)
_TOE_RAY_SIGMA = (0.20, 0.14, 0.13, 0.13, 0.15)
_TOE_NEUTRAL_U = -0.20  # 2nd toe anatomical reference axis of the human foot.


def _smoothstep(edge0, edge1, x):
    import numpy as np

    denom = float(edge1 - edge0)
    if abs(denom) < 1e-12:
        return np.where(x >= edge1, 1.0, 0.0)
    t = np.clip((x - edge0) / denom, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _bell(x, center, radius):
    import numpy as np

    r = max(1e-6, float(radius))
    return np.exp(-0.5 * ((x - center) / r) ** 2)


def _resolve_forward_lateral(pts, facing_axis="AUTO", *, forward_xy=None, left_xy=None):
    """Return unit 2D XY vectors ``(fwd_xy, left_xy)`` where ``left_xy`` points toward character LEFT."""
    import numpy as np

    if forward_xy is not None:
        fwd = _unit2(forward_xy)
        left = _unit2(left_xy) if left_xy is not None else np.array([-fwd[1], fwd[0]], dtype=np.float64)
        return fwd, left
    fwd, left, _ = resolve_facing_frame(pts, is_standalone=True, facing_axis=facing_axis)
    return fwd, left


def compute_foot_local_frame(pts, side_sign, ground_z=None, *, facing_axis="AUTO", forward_xy=None, left_xy=None):
    """Compute normalized ``(t, u, h)`` foot coordinates and 3D anatomical anchors."""
    import numpy as np

    p = np.asarray(pts, dtype=np.float64)
    fwd, left_axis = _resolve_forward_lateral(p, facing_axis=facing_axis, forward_xy=forward_xy, left_xy=left_xy)
    lat_out = left_axis * float(side_sign)  # +1 lateral (outer / 5th toe), -1 medial (inner / hallux)

    z0 = float(ground_z) if ground_z is not None else float(np.min(p[:, 2]))
    z_top = max(z0 + 0.03, float(np.percentile(p[:, 2], 95)))
    h = np.clip((p[:, 2] - z0) / max(0.02, z_top - z0), 0.0, 1.5)

    proj_f = p[:, 0] * fwd[0] + p[:, 1] * fwd[1]
    proj_l = p[:, 0] * lat_out[0] + p[:, 1] * lat_out[1]

    f_heel = float(np.min(proj_f))
    f_toe = float(np.max(proj_f))
    length = max(0.05, f_toe - f_heel)
    t = np.clip((proj_f - f_heel) / length, 0.0, 1.0)

    l_mid = float(np.median(proj_l))
    half_w = max(0.015, 0.5 * float(np.ptp(proj_l)))
    u = (proj_l - l_mid) / half_w

    def _anchor(mask, fallback_t, fallback_u, fallback_z):
        if np.any(mask):
            sub = p[mask]
            return [round(float(np.median(sub[:, 0])), 5),
                    round(float(np.median(sub[:, 1])), 5),
                    round(float(np.percentile(sub[:, 2], 15)), 5)]
        xy = fwd * (f_heel + fallback_t * length) + lat_out * (l_mid + fallback_u * half_w)
        return [round(float(xy[0]), 5), round(float(xy[1]), 5), round(float(fallback_z), 5)]

    sole_ok = h <= 0.35
    anchors = {
        "heel": _anchor(sole_ok & (t <= 0.24), 0.13, 0.0, z0),
        "arch": _anchor(sole_ok & (t >= 0.32) & (t <= 0.56) & (u <= 0.15), 0.44, -0.45, z0 + 0.012),
        "ball": _anchor(sole_ok & (t >= 0.58) & (t <= 0.78), 0.68, 0.0, z0),
        "toes": _anchor(sole_ok & (t >= 0.82), 0.90, -0.05, z0),
        "ankle": [
            round(float(np.median(p[h >= 0.75, 0])) if np.any(h >= 0.75) else float(np.median(p[:, 0])), 5),
            round(float(np.median(p[h >= 0.75, 1])) if np.any(h >= 0.75) else float(np.median(p[:, 1])), 5),
            round(float(z_top), 5),
        ],
    }
    return {
        "t": t, "u": u, "h": h, "z0": z0, "z_top": z_top, "length": length, "half_w": half_w,
        "len_scale": max(0.35, min(2.5, length / 0.24)), "fwd": fwd, "lat_out": lat_out, "anchors": anchors,
    }


def _compress_down_to_floor(z_arr, raw_drop, mask, z_floor):
    """Monotonic downward compression: compresses vertices above ``z_floor`` toward ``z_floor``, never lifts."""
    import numpy as np

    out = z_arr.copy()
    if not np.any(mask):
        return out
    avail = np.maximum(0.0, z_arr[mask] - float(z_floor))
    drop = np.minimum(np.maximum(0.0, raw_drop[mask]), avail)
    out[mask] = z_arr[mask] - drop
    return out


def apply_heel_squash_zone(pts, frame, *, strength=1.0, grip=0.35):
    """Apply calcaneal heel fat-pad plantar compression and friction-scaled rim bulge."""
    import numpy as np

    load = max(0.0, min(1.5, float(strength)))
    p = np.asarray(pts, dtype=np.float64).copy()
    if load <= 1e-6 or len(p) == 0:
        return p
    t, u, h, z0, lat_out, fwd = frame["t"], frame["u"], frame["h"], frame["z0"], frame["lat_out"], frame["fwd"]
    ls = float(frame.get("len_scale", 1.0))
    grip_c = max(0.0, min(1.0, float(grip)))
    eps = math.log(1.0 + 2.0 * load)

    ch_heel = _bell(t, 0.13, 0.125)
    sole_band = 1.0 - _smoothstep(0.0, 0.28, h)
    squash = eps * 0.0056 * ls * ch_heel * sole_band
    sole_mask = (sole_band > 0.02) & (h <= 0.38)
    p[:, 2] = _compress_down_to_floor(p[:, 2], squash, sole_mask, float(z0))

    rim_h = _bell(h, 0.14, 0.12)
    lat_bulge_m = min(0.0040 * ls, eps * 0.0034 * ls * (1.0 - 0.45 * grip_c))
    lat_w = ch_heel * rim_h * _smoothstep(0.28, 0.82, np.abs(u)) * np.sign(u)
    p[:, 0] += lat_out[0] * lat_bulge_m * lat_w
    p[:, 1] += lat_out[1] * lat_bulge_m * lat_w

    post_w = (1.0 - _smoothstep(0.04, 0.18, t)) * rim_h
    post_m = min(0.0028 * ls, eps * 0.0022 * ls * (1.0 - 0.40 * grip_c))
    p[:, 0] -= fwd[0] * post_m * post_w
    p[:, 1] -= fwd[1] * post_m * post_w
    return p


def apply_ball_squash_zone(pts, frame, *, strength=1.0, grip=0.35):
    """Apply metatarsal ball, lateral border & toe-pad compression with forefoot rim bulge."""
    import numpy as np

    load = max(0.0, min(1.5, float(strength)))
    p = np.asarray(pts, dtype=np.float64).copy()
    if load <= 1e-6 or len(p) == 0:
        return p
    t, u, h, z0, lat_out = frame["t"], frame["u"], frame["h"], frame["z0"], frame["lat_out"]
    ls = float(frame.get("len_scale", 1.0))
    grip_c = max(0.0, min(1.0, float(grip)))
    eps = math.log(1.0 + 2.0 * load)

    ch_ball = _bell(t, 0.67, 0.125)
    ch_lat = _bell(t, 0.43, 0.18) * _smoothstep(-0.05, 0.55, u)
    ch_toes = _bell(t, 0.89, 0.085)
    chamber = np.clip(np.maximum.reduce([ch_ball, 0.65 * ch_lat, 0.78 * ch_toes]), 0.0, 1.0)
    sole_band = 1.0 - _smoothstep(0.0, 0.25, h)
    squash = eps * 0.0052 * ls * chamber * sole_band
    sole_mask = (sole_band > 0.02) & (h <= 0.36)
    p[:, 2] = _compress_down_to_floor(p[:, 2], squash, sole_mask, float(z0))

    rim_h = _bell(h, 0.14, 0.12) * _smoothstep(0.32, 0.85, np.abs(u))
    bulge_m = min(0.0038 * ls, eps * 0.0033 * ls * (1.0 - 0.45 * grip_c))
    lat_w = chamber * rim_h * np.sign(u)
    p[:, 0] += lat_out[0] * bulge_m * lat_w
    p[:, 1] += lat_out[1] * bulge_m * lat_w
    return p


def apply_arch_flatten_zone(pts, frame, *, strength=0.75):
    """Flatten the medial longitudinal arch under load with coupled Windlass elongation."""
    import numpy as np

    s = max(0.0, min(1.5, float(strength)))
    p = np.asarray(pts, dtype=np.float64).copy()
    if s <= 1e-6 or len(p) == 0:
        return p
    t, u, h, z0, fwd, lat_out = frame["t"], frame["u"], frame["h"], frame["z0"], frame["fwd"], frame["lat_out"]
    ls = float(frame.get("len_scale", 1.0))
    ankle_anchor = 1.0 - _smoothstep(0.68, 1.05, h)

    medial = _smoothstep(0.24, -0.78, u)
    arch_env = _bell(t, 0.44, 0.17) * medial * ankle_anchor
    vert_falloff = 1.0 - 0.55 * _smoothstep(0.28, 0.85, h)
    dz = s * 0.0095 * ls * arch_env * vert_falloff
    p[:, 2] = _compress_down_to_floor(p[:, 2], dz, dz > 1e-6, float(z0))

    rim_w = arch_env * _bell(h, 0.22, 0.20)
    p[:, 0] -= lat_out[0] * (s * 0.0024 * ls * rim_w)
    p[:, 1] -= lat_out[1] * (s * 0.0024 * ls * rim_w)

    elong_w = _smoothstep(0.36, 0.72, t) * ankle_anchor
    elong_m = s * 0.0028 * ls
    p[:, 0] += fwd[0] * (elong_m * elong_w)
    p[:, 1] += fwd[1] * (elong_m * elong_w)
    return p


def apply_toe_splay_zone(pts, frame, *, strength=0.85, include_pad_press=True):
    """Apply radial MTP toe spreading (ray-coherent angular fanning) and optional distal toe-pad settle."""
    import numpy as np

    s = max(0.0, min(1.5, float(strength)))
    p = np.asarray(pts, dtype=np.float64).copy()
    if s <= 1e-6 or len(p) == 0:
        return p
    t, u, h, z0 = frame["t"], frame["u"], frame["h"], frame["z0"]
    fwd, lat_out, half_w = frame["fwd"], frame["lat_out"], frame["half_w"]
    ls = float(frame.get("len_scale", 1.0))
    ankle_anchor = 1.0 - _smoothstep(0.60, 0.96, h)

    mtp_gate = _smoothstep(0.58, 0.73, t) * ankle_anchor
    lever = np.clip((t - 0.58) / 0.42, 0.0, 1.0)

    ray_weights = np.stack(
        [np.exp(-0.5 * ((u - ur) / sig) ** 2) for ur, sig in zip(_TOE_RAY_U, _TOE_RAY_SIGMA)],
        axis=1,
    )
    ray_weights /= np.maximum(1e-8, np.sum(ray_weights, axis=1, keepdims=True))
    u_blend = 0.70 * (ray_weights @ np.asarray(_TOE_RAY_U, dtype=np.float64)) + 0.30 * u
    du_from_neutral = u_blend - _TOE_NEUTRAL_U

    fan_dir = du_from_neutral * (1.0 + 0.28 * np.abs(du_from_neutral))
    splay_m = s * (0.115 * half_w) * mtp_gate * (0.30 + 0.70 * lever) * fan_dir
    p[:, 0] += lat_out[0] * splay_m
    p[:, 1] += lat_out[1] * splay_m

    uncurl_m = s * 0.0022 * ls * mtp_gate * lever
    p[:, 0] += fwd[0] * uncurl_m
    p[:, 1] += fwd[1] * uncurl_m

    if include_pad_press:
        pad_w = _smoothstep(0.68, 0.86, t) * (1.0 - _smoothstep(0.08, 0.45, h))
        dz_toe = s * 0.0022 * ls * pad_w
        p[:, 2] = _compress_down_to_floor(p[:, 2], dz_toe, dz_toe > 1e-6, float(z0))
    return p


def apply_foot_load_detail_inplace(pts, side_sign, ground_z, *, toe_splay=0.0, arch_flatten=0.0, facing_axis="-Y"):
    """Helper used by ``char_extremity_detail`` to add toe splay & load arch flattening without changing defaults."""
    ts = max(0.0, min(1.5, float(toe_splay)))
    af = max(0.0, min(1.5, float(arch_flatten)))
    if ts <= 1e-6 and af <= 1e-6:
        return pts
    frame = compute_foot_local_frame(pts, side_sign, ground_z, facing_axis=facing_axis)
    out = pts
    if af > 1e-6:
        out = apply_arch_flatten_zone(out, frame, strength=af)
    if ts > 1e-6:
        out = apply_toe_splay_zone(out, frame, strength=ts)
    return out


def _nearest_masked_indices(pts, mask_indices, anchor_xyz, k=12):
    import numpy as np

    if len(pts) == 0:
        return []
    pt = np.asarray(anchor_xyz, dtype=np.float64).reshape(1, 3)
    d2 = np.sum((pts - pt) ** 2, axis=1)
    cnt = max(1, min(int(k), len(pts)))
    local_idx = np.argpartition(d2, cnt - 1)[:cnt]
    ordered = local_idx[np.argsort(d2[local_idx])]
    return [int(mask_indices[int(i)]) for i in ordered]


def build_foot_contact_shapes(verts, edges, params, *, bone_anchors=None):
    """Build orthogonal ``SPLIT_4`` or ``COMBINED`` foot ground-contact BlendShapes plus zone metadata."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    p = dict(params or {})
    mode = str(p.get("mode", "SPLIT_4")).upper()
    facing = str(p.get("facing_axis", "AUTO")).upper()
    side = str(p.get("side", "BOTH")).upper()
    plantar = max(0.0, min(1.5, float(p.get("plantar_load", 1.0))))
    heel_s = max(0.0, min(1.5, float(p.get("heel_squash", 1.0)))) * plantar
    ball_s = max(0.0, min(1.5, float(p.get("ball_squash", 1.0)))) * plantar
    arch_s = max(0.0, min(1.5, float(p.get("arch_flatten", 0.75))))
    toe_s = max(0.0, min(1.5, float(p.get("toe_splay", 0.85))))
    grip = max(0.0, min(1.0, float(p.get("grip", 0.35))))

    entries, auto_z0, is_standalone = detect_foot_masks(
        v, edges, side=side, facing_axis=facing, bone_anchors=bone_anchors,
    )
    fwd_xy, left_xy, resolved_facing = resolve_facing_frame(
        v, edges=edges, is_standalone=is_standalone, facing_axis=facing, bone_anchors=bone_anchors,
    )
    ground_z = float(p["ground_z"]) if p.get("ground_z") is not None else float(auto_z0)

    shapes = {}
    foot_zones = {}
    max_disp_mm = 0.0

    for s_name, s_sign, mask in entries:
        suffix = "L" if s_name == "LEFT" else "R"
        pts = v[mask]
        mask_idx = np.flatnonzero(mask)
        foot_sole_z = float(np.min(pts[:, 2])) if len(pts) else float(ground_z)
        # N2: Build shapes & probe offsets relative to the foot's own sole (or higher ground_z if sunk),
        # while keeping real world ``ground_z`` for drivers so raised setups keep full deformation!
        shape_z0 = max(float(ground_z), foot_sole_z)
        frame = compute_foot_local_frame(
            pts, s_sign, shape_z0, facing_axis=resolved_facing, forward_xy=fwd_xy, left_xy=left_xy,
        )

        def _commit_shape(key_name, deformed_pts):
            nonlocal max_disp_mm
            full = v.copy()
            full[mask] = deformed_pts
            disp = float(np.max(np.linalg.norm(deformed_pts - pts, axis=1)) * 1000.0) if len(pts) else 0.0
            max_disp_mm = max(max_disp_mm, disp)
            shapes[key_name] = full
            return round(disp, 3)

        zone_keys = {}
        zone_disp = {}
        if mode == "COMBINED":
            comb = apply_heel_squash_zone(pts, frame, strength=heel_s, grip=grip)
            comb = apply_ball_squash_zone(comb, frame, strength=ball_s, grip=grip)
            comb = apply_arch_flatten_zone(comb, frame, strength=arch_s)
            comb = apply_toe_splay_zone(comb, frame, strength=toe_s)
            kname = f"{COMBINED_ZONE_KEY}_{suffix}"
            zone_keys["combined"] = kname
            zone_disp["combined_mm"] = _commit_shape(kname, comb)
        else:
            zone_ops = [
                ("heel_squash", apply_heel_squash_zone(pts, frame, strength=heel_s, grip=grip)),
                ("ball_squash", apply_ball_squash_zone(pts, frame, strength=ball_s, grip=grip)),
                ("arch_flatten", apply_arch_flatten_zone(pts, frame, strength=arch_s)),
                ("toe_splay", apply_toe_splay_zone(pts, frame, strength=toe_s, include_pad_press=False)),
            ]
            # Additive floor-clamp proof: every zone has dz <= 0 and sum(dz_k) >= shape_z0 - z_rest for all w in [0, 1]^4.
            z_floor_safe = float(shape_z0)
            neg_dz_sum = np.zeros(len(pts), dtype=np.float64)
            for _zk, dp in zone_ops:
                neg_dz_sum += np.minimum(0.0, dp[:, 2] - pts[:, 2])
            avail = np.minimum(0.0, z_floor_safe - pts[:, 2])
            over = neg_dz_sum < (avail - 1e-9)
            if np.any(over):
                scale = np.ones(len(pts), dtype=np.float64)
                scale[over] = avail[over] / np.minimum(-1e-12, neg_dz_sum[over])
                for _zk, dp in zone_ops:
                    dz = dp[:, 2] - pts[:, 2]
                    dp[:, 2] = np.where(over & (dz < 0.0), pts[:, 2] + dz * scale, dp[:, 2])
            prefix_map = dict(SPLIT_4_ZONE_KEYS)
            for zkey, def_pts in zone_ops:
                kname = f"{prefix_map[zkey]}_{suffix}"
                zone_keys[zkey] = kname
                zone_disp[f"{zkey}_mm"] = _commit_shape(kname, def_pts)

        probe_verts = {}
        probe_offs = {}
        for part in ("heel", "ball", "toes"):
            idxs = _nearest_masked_indices(pts, mask_idx, frame["anchors"][part], k=12)
            probe_verts[part] = idxs
            rest_z = float(np.percentile(v[idxs, 2], 15)) if idxs else float(shape_z0)
            probe_offs[part] = round(max(0.0, min(0.035, rest_z - float(shape_z0))), 5) if idxs else 0.0

        foot_zones[suffix] = {
            "side": s_name, "side_sign": float(s_sign), "vertex_count": int(np.count_nonzero(mask)),
            "length_m": round(float(frame["length"]), 5), "width_m": round(float(2.0 * frame["half_w"]), 5),
            "ground_z": round(float(ground_z), 5), "sole_z_rest": round(float(foot_sole_z), 5),
            "facing_axis": resolved_facing,
            "forward_xy": [round(float(fwd_xy[0]), 5), round(float(fwd_xy[1]), 5)],
            "anchors": frame["anchors"], "probe_verts": probe_verts, "probe_rest_offset_z": probe_offs,
            "shape_keys": zone_keys, "max_displacement_mm": zone_disp,
        }

    return {
        "mode": mode, "facing_axis": resolved_facing,
        "forward_xy": [round(float(fwd_xy[0]), 5), round(float(fwd_xy[1]), 5)],
        "ground_z": round(float(ground_z), 5), "is_standalone": bool(is_standalone),
        "shapes": shapes, "foot_zones": foot_zones, "max_displacement_mm": round(float(max_disp_mm), 3),
    }


def _filter_attack_release(raw, *, dt, attack_s, release_s):
    """Asymmetric exponential attack/release tissue response filter (strictly clamped [0, 1])."""
    import numpy as np

    arr = np.clip(np.asarray(raw, dtype=np.float64), 0.0, 1.0)
    if len(arr) <= 1:
        return arr.copy()
    out = np.empty_like(arr)
    out[0] = arr[0]
    a_att = 1.0 if attack_s <= 1e-5 else (1.0 - math.exp(-dt / float(attack_s)))
    a_rel = 1.0 if release_s <= 1e-5 else (1.0 - math.exp(-dt / float(release_s)))
    for i in range(1, len(arr)):
        cur, prev = arr[i], out[i - 1]
        out[i] = prev + (a_att if cur >= prev else a_rel) * (cur - prev)
    return np.clip(out, 0.0, 1.0)


def solve_foot_contact_curves(
    zone_tracks, floor_z_track, *, fps=24.0, contact_margin_m=0.014, press_depth_m=0.004,
    single_support_boost=1.25, attack_s=0.035, release_s=0.095, mode="SPLIT_4",
    velocity_gating=True, floor_xy_track=None,
):
    """Solve biomechanical per-frame BlendShape weight curves ``{shape_name: np.ndarray(F,)}``."""
    import numpy as np

    if not zone_tracks:
        return {}
    n_frames = len(next(iter(zone_tracks.values()))["heel"])
    if n_frames == 0:
        return {}

    per_zone_floor = isinstance(floor_z_track, dict)
    global_fz = None if per_zone_floor else np.broadcast_to(np.asarray(floor_z_track, dtype=np.float64), (n_frames,))
    fl_xy = np.asarray(floor_xy_track, dtype=np.float64).reshape(n_frames, 2) if floor_xy_track is not None else None
    dt = 1.0 / max(1.0, float(fps))
    margin = max(1e-4, float(contact_margin_m))
    press = max(0.0, float(press_depth_m))
    boost = max(1.0, min(1.5, float(single_support_boost)))
    mode_u = str(mode or "SPLIT_4").upper()

    def _zone_raw(pts_f3, fz_arr):
        pts = np.asarray(pts_f3, dtype=np.float64)
        fz = np.broadcast_to(np.asarray(fz_arr, dtype=np.float64), (n_frames,))
        finite_fl = np.isfinite(fz)
        clearance = np.where(finite_fl, pts[:, 2] - fz, margin + 1.0)
        prox = np.where(finite_fl, 1.0 - _smoothstep(-press, margin, clearance), 0.0)
        if velocity_gating and n_frames >= 2:
            rel_xy = pts[:, :2] - fl_xy if fl_xy is not None else pts[:, :2]
            vel_xy = np.zeros(n_frames, dtype=np.float64)
            step = np.linalg.norm(np.diff(rel_xy, axis=0), axis=1) / dt
            vel_xy[1:] = step
            vel_xy[0] = step[0]
            stance = 1.0 - 0.35 * _smoothstep(0.18, 1.10, vel_xy)
        else:
            stance = np.ones(n_frames, dtype=np.float64)
        return np.clip(prox * stance, 0.0, 1.0)

    raw_by_side = {}
    support_by_side = {}
    for sfx, trk in zone_tracks.items():
        if per_zone_floor:
            s_fl = floor_z_track.get(sfx) or {}
            h_fz, b_fz, t_fz = (s_fl.get(k, np.full(n_frames, np.nan)) for k in ("heel", "ball", "toes"))
        else:
            h_fz = b_fz = t_fz = global_fz
        h_r, b_r, t_r = _zone_raw(trk["heel"], h_fz), _zone_raw(trk["ball"], b_fz), _zone_raw(trk["toes"], t_fz)
        raw_by_side[sfx] = (h_r, b_r, t_r)
        support_by_side[sfx] = np.maximum(h_r, b_r)

    bilateral = ("L" in support_by_side) and ("R" in support_by_side)
    base_double = 1.0 / boost
    curves = {}
    prefix_map = dict(SPLIT_4_ZONE_KEYS)
    for sfx, (h_r, b_r, t_r) in raw_by_side.items():
        other = support_by_side["R" if sfx == "L" else "L"] if bilateral else 0.0
        share = np.clip(1.0 - (1.0 - base_double) * other, 0.0, 1.0) if bilateral else np.ones(n_frames, dtype=np.float64)
        heel_w = _filter_attack_release(h_r * share, dt=dt, attack_s=attack_s, release_s=release_s)
        ball_w = _filter_attack_release(b_r * share, dt=dt, attack_s=attack_s, release_s=release_s)
        toe_r = _filter_attack_release(t_r * share, dt=dt, attack_s=attack_s, release_s=release_s)
        arch_raw = np.clip(0.45 * heel_w + 0.40 * ball_w + 0.30 * np.sqrt(heel_w * ball_w), 0.0, 1.0)
        splay_raw = np.clip(0.65 * ball_w + 0.35 * toe_r + 0.18 * ball_w * toe_r, 0.0, 1.0)
        if mode_u == "COMBINED":
            curves[f"{COMBINED_ZONE_KEY}_{sfx}"] = np.clip(0.35 * heel_w + 0.35 * ball_w + 0.15 * arch_raw + 0.15 * splay_raw, 0.0, 1.0)
        else:
            curves[f"{prefix_map['heel_squash']}_{sfx}"] = heel_w
            curves[f"{prefix_map['ball_squash']}_{sfx}"] = ball_w
            curves[f"{prefix_map['arch_flatten']}_{sfx}"] = arch_raw
            curves[f"{prefix_map['toe_splay']}_{sfx}"] = splay_raw
    return curves
