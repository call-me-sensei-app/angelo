# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parametric body proportion sculpting, Woodbury measurement pinning & extremity detailing (NO_NUMPY_OK).

Pure-Python module (lazy NumPy inside functions) implementing:
- Smooth anatomical-region body proportion deformations with leg-centerline preservation
- Woodbury / damped Gauss-Newton measurement pinning solver (converging to exact cm targets)
- Normalized ankle-ball foot/hand soft padding, multi-chamber plantar ground-contact squash +
  lateral bulge, interdigital toe-break grooves, and dorsal nail-bed / perinychial cuticle relief
"""

import math

from .char_measure_math import compute_anthropometric_report, infer_landmarks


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


def deform_body_proportions(verts, lm, params):
    """Apply smooth anatomical proportion sliders to ``verts`` (Nx3) while anchoring ground ``z_min``."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64).copy()
    if len(v) == 0:
        return v
    h = max(1e-4, float(lm["height_m"]))
    z0 = float(lm["z_min"])
    cx = float(lm["center_x"])
    cy = float(lm["torso_y"])
    u_z = (v[:, 2] - z0) / h  # normalized vertical coordinate in [0, 1]
    dx = v[:, 0] - cx
    dy = v[:, 1] - cy

    # Torso & limb gates driven directly by detected anatomical landmarks (handles stylized/big-head ratios).
    sh_u = (lm["shoulder_z"] - z0) / h
    bust_u = (lm["bust_z"] - z0) / h
    waist_u = (lm["waist_z"] - z0) / h
    hip_u = (lm["hip_z"] - z0) / h
    crotch_u = (lm["crotch_z"] - z0) / h
    thigh_u = (lm["thigh_z"] - z0) / h
    calf_u = (lm["calf_z"] - z0) / h
    nk_u = (lm["neck_z"] - z0) / h
    sym_x = bool(params.get("symmetry_x", True))

    torso_half_w = 0.145 * h
    in_torso_band = _smoothstep(max(0.30, crotch_u - 0.02), crotch_u + 0.04, u_z) * (1.0 - _smoothstep(sh_u, min(0.95, sh_u + 0.05), u_z))
    torso_x_mask = 1.0 - _smoothstep(torso_half_w * 0.85, torso_half_w * 1.45, np.abs(dx))
    arm_mask = _smoothstep(torso_half_w * 0.95, torso_half_w * 1.45, np.abs(dx)) * _smoothstep(0.30, 0.40, u_z) * (1.0 - _smoothstep(sh_u + 0.02, min(0.96, sh_u + 0.08), u_z))

    # 1. Shoulder breadth (translates arms smoothly outward too so deltoids don't shear).
    sh_s = float(params.get("shoulder_scale", 1.0))
    if abs(sh_s - 1.0) > 1e-5:
        sh_w = _bell(u_z, sh_u, 0.070)
        arm_follow = _smoothstep(0.35, sh_u, u_z) * arm_mask
        delta_edge = (sh_s - 1.0) * torso_half_w
        arm_shift = np.sign(dx) * delta_edge * arm_follow
        torso_scale = dx * (sh_s - 1.0) * sh_w * (1.0 - arm_mask)
        v[:, 0] += torso_scale + arm_shift

    # 2. Chest / bust, waist, hip radial cross-section shaping (torso-isolated, landmark-anchored).
    chest_s = float(params.get("chest_scale", 1.0))
    waist_s = float(params.get("waist_scale", 1.0))
    hip_s = float(params.get("hip_scale", 1.0))
    depth_s = float(params.get("torso_depth", 1.0))

    chest_w = _bell(u_z, bust_u, 0.058) * torso_x_mask
    waist_w = _bell(u_z, waist_u, 0.055) * torso_x_mask
    hip_w = _bell(u_z, hip_u, 0.065) * (1.0 - _smoothstep(0.18 * h, 0.25 * h, np.abs(dx)))

    sx_torso = 1.0 + (chest_s - 1.0) * chest_w + (waist_s - 1.0) * waist_w + (hip_s - 1.0) * hip_w
    sy_torso = (
        1.0
        + (chest_s - 1.0) * chest_w * 1.12
        + (waist_s - 1.0) * waist_w * 1.04
        + (hip_s - 1.0) * hip_w * 1.06
        + (depth_s - 1.0) * in_torso_band * torso_x_mask
    )
    v[:, 0] = cx + (v[:, 0] - cx) * np.clip(sx_torso, 0.45, 1.85)
    v[:, 1] = cy + (v[:, 1] - cy) * np.clip(sy_torso, 0.45, 1.85)

    # 3. Neck thickness.
    neck_s = float(params.get("neck_thickness", 1.0))
    if abs(neck_s - 1.0) > 1e-5:
        nk_w = _bell(u_z, nk_u, 0.028) * (1.0 - _smoothstep(0.08 * h, 0.13 * h, np.abs(dx)))
        v[:, 0] = cx + (v[:, 0] - cx) * (1.0 + (neck_s - 1.0) * nk_w)
        v[:, 1] = cy + (v[:, 1] - cy) * (1.0 + (neck_s - 1.0) * nk_w)

    # 4. Thigh & calf scaling around per-band leg centerlines (laterally gated so hanging hands are never moved).
    thigh_s = float(params.get("thigh_scale", 1.0))
    calf_s = float(params.get("calf_scale", 1.0))
    if abs(thigh_s - 1.0) > 1e-5 or abs(calf_s - 1.0) > 1e-5:
        th_w = _bell(u_z, thigh_u, 0.072) * (1.0 - _smoothstep(crotch_u - 0.01, crotch_u + 0.05, u_z))
        cf_w = _bell(u_z, calf_u, 0.065) * _smoothstep(0.045, 0.095, u_z) * (1.0 - _smoothstep(crotch_u - 0.14, crotch_u - 0.08, u_z))
        leg_scale = 1.0 + (thigh_s - 1.0) * th_w + (calf_s - 1.0) * cf_w
        # Lateral gate excludes hanging arms/hands outside leg corridor (~0.14*H from centerline).
        leg_lat_gate = 1.0 - _smoothstep(0.115 * h, 0.140 * h, np.abs(dx))
        leg_scale = 1.0 + (leg_scale - 1.0) * leg_lat_gate
        below_crotch = (u_z < crotch_u + 0.04) & (np.abs(leg_scale - 1.0) > 1e-5)
        band_edges = np.linspace(0.02, max(0.10, crotch_u + 0.04), 6)
        # Precompute per-band leg centers (symmetrized when symmetry_x=True).
        band_centers = {}
        for bi in range(5):
            bm = below_crotch & (u_z >= band_edges[bi]) & (u_z <= band_edges[bi + 1])
            l_pts = v[bm & ((v[:, 0] - cx) > 0.0) & (np.abs(dx) < 0.14 * h)]
            r_pts = v[bm & ((v[:, 0] - cx) < 0.0) & (np.abs(dx) < 0.14 * h)]
            if sym_x and len(l_pts) >= 3 and len(r_pts) >= 3:
                avg_x = 0.5 * (abs(float(np.median(l_pts[:, 0])) - cx) + abs(float(np.median(r_pts[:, 0])) - cx))
                avg_y = 0.5 * (float(np.median(l_pts[:, 1])) + float(np.median(r_pts[:, 1])))
                band_centers[(1.0, bi)] = (cx + avg_x, avg_y)
                band_centers[(-1.0, bi)] = (cx - avg_x, avg_y)
            else:
                if len(l_pts) >= 3:
                    band_centers[(1.0, bi)] = (float(np.median(l_pts[:, 0])), float(np.median(l_pts[:, 1])))
                if len(r_pts) >= 3:
                    band_centers[(-1.0, bi)] = (float(np.median(r_pts[:, 0])), float(np.median(r_pts[:, 1])))
        for sign in (1.0, -1.0):
            for bi in range(5):
                center = band_centers.get((sign, bi))
                if center is None:
                    continue
                side_m = below_crotch & (u_z >= band_edges[bi]) & (u_z < (band_edges[bi + 1] + (1.0 if bi == 4 else 0.0))) & ((v[:, 0] - cx) * sign > 0.0)
                if np.count_nonzero(side_m) < 2:
                    continue
                pts = v[side_m]
                sc = np.clip(leg_scale[side_m], 0.50, 1.80)
                v[side_m, 0] = center[0] + (pts[:, 0] - center[0]) * sc
                v[side_m, 1] = center[1] + (pts[:, 1] - center[1]) * sc

    # 5. Arm thickness radially around local arm cross-section (preserves arm Z length).
    arm_s = float(params.get("arm_thickness", 1.0))
    if abs(arm_s - 1.0) > 1e-5:
        arm_meds = {}
        for sign in (1.0, -1.0):
            am = (arm_mask > 0.05) & ((v[:, 0] - cx) * sign > 0.0)
            if np.count_nonzero(am) >= 4:
                arm_meds[sign] = (am, float(np.median(v[am, 0])), float(np.median(v[am, 1])))
        if sym_x and 1.0 in arm_meds and -1.0 in arm_meds:
            avg_ax = 0.5 * (abs(arm_meds[1.0][1] - cx) + abs(arm_meds[-1.0][1] - cx))
            avg_ay = 0.5 * (arm_meds[1.0][2] + arm_meds[-1.0][2])
            arm_meds[1.0] = (arm_meds[1.0][0], cx + avg_ax, avg_ay)
            arm_meds[-1.0] = (arm_meds[-1.0][0], cx - avg_ax, avg_ay)
        for sign, (am, ax, ay) in arm_meds.items():
            pts = v[am]
            w_a = arm_mask[am]
            s_rad = 1.0 + (arm_s - 1.0) * w_a
            v[am, 0] = ax + (pts[:, 0] - ax) * (1.0 + (s_rad - 1.0) * 0.65)
            v[am, 1] = ay + (pts[:, 1] - ay) * s_rad

    # 6. Head scale around neck pivot.
    head_s = float(params.get("head_scale", 1.0))
    if abs(head_s - 1.0) > 1e-5:
        nk_u = (lm["neck_z"] - z0) / h
        hd_w = _smoothstep(nk_u - 0.015, nk_u + 0.030, u_z)
        pivot = np.array([cx, float(lm["head_center"][1]), float(lm["neck_z"])], dtype=np.float64)
        v = v + (v - pivot) * ((head_s - 1.0) * hd_w[:, None])

    # 7. Leg-length vertical proportion stretch (shifts crotch & upper body while keeping ankle grounded).
    leg_len = float(params.get("leg_length_scale", 1.0))
    if abs(leg_len - 1.0) > 1e-5:
        crotch_u = (lm["crotch_z"] - z0) / h
        # Smooth ramp from ankle (0.04) to crotch_u, constant above crotch_u.
        ramp = _smoothstep(0.03, crotch_u, u_z)
        delta_z = (leg_len - 1.0) * (lm["crotch_z"] - z0) * ramp
        v[:, 2] += delta_z

    # 8. Target overall height scaling (uniformly anchors z_min on floor).
    target_h_cm = params.get("height_cm")
    if target_h_cm is not None:
        cur_h = max(1e-4, float(np.max(v[:, 2]) - np.min(v[:, 2])))
        scale_h = (float(target_h_cm) / 100.0) / cur_h
        cur_z0 = float(np.min(v[:, 2]))
        v[:, 0] = cx + (v[:, 0] - cx) * (scale_h ** 0.72)
        v[:, 1] = cy + (v[:, 1] - cy) * (scale_h ** 0.72)
        v[:, 2] = z0 + (v[:, 2] - cur_z0) * scale_h

    return v


# Mapping from pinned measurement names -> corresponding parametric body control.
_PIN_TO_PARAM = (
    ("shoulder_cm", "shoulder_scale", 0.60, 1.50),
    ("bust_cm", "chest_scale", 0.60, 1.50),
    ("waist_cm", "waist_scale", 0.60, 1.50),
    ("hip_cm", "hip_scale", 0.60, 1.50),
    ("thigh_cm", "thigh_scale", 0.60, 1.50),
    ("calf_cm", "calf_scale", 0.60, 1.50),
    ("inseam_cm", "leg_length_scale", 0.75, 1.30),
    ("height_cm", "height_cm", 50.0, 260.0),
)


def solve_pinned_proportions(verts, edges, lm, base_params, target_measures_cm, *,
                             iterations=4, damping=0.15, bone_anchors=None, tris=None):
    """Solve smooth body parameters via Woodbury damped Gauss-Newton to hit exact cm targets."""
    import numpy as np

    params = dict(base_params or {})
    targets = {k: float(v) for k, v in (target_measures_cm or {}).items() if v is not None}
    active = [(mk, pk, lo, hi) for mk, pk, lo, hi in _PIN_TO_PARAM if mk in targets]
    if not active:
        out_v = deform_body_proportions(verts, lm, params)
        return out_v, params, {"pinned": [], "iterations": 0, "max_error_mm": 0.0}

    # Initialize height_cm if pinned so finite differences have a numeric base.
    if "height_cm" in targets and params.get("height_cm") is None:
        params["height_cm"] = round(lm["height_m"] * 100.0, 3)

    def _eval_measures(p_dict):
        dv = deform_body_proportions(verts, lm, p_dict)
        # Re-infer landmarks from deformed geometry (never frozen pre-deform bone_anchors) so inseam/hip/neck move!
        rep = compute_anthropometric_report(
            dv, edges, tris=tris, bone_anchors=None, include_extremities=False, include_cameras=False,
        )
        return dv, rep["measurements"]

    cur_v, before_m = _eval_measures(params)
    m_keys = [a[0] for a in active]
    p_keys = [a[1] for a in active]
    m_cnt = len(active)
    cur_m = dict(before_m)

    # Prior diagonal Lambda^-1 (larger step budget for cm-scaled height_cm vs unitless scales).
    inv_prior = np.array([25.0 if pk == "height_cm" else 1.0 for pk in p_keys], dtype=np.float64)
    lam = max(1e-4, float(damping))

    used_iters = 0
    for it in range(max(1, int(iterations))):
        used_iters = it + 1
        r = np.array([targets[mk] - float(cur_m.get(mk, 0.0)) for mk in m_keys], dtype=np.float64)
        if float(np.max(np.abs(r))) < 0.04:  # < 0.4 mm tolerance converged
            break
        J = np.zeros((m_cnt, m_cnt), dtype=np.float64)
        for j, (_mk, pk, lo, hi) in enumerate(active):
            step = 1.5 if pk == "height_cm" else 0.025
            base_val = float(params.get(pk, 1.0))
            p_plus = dict(params)
            p_plus[pk] = min(hi, base_val + step)
            actual_step = p_plus[pk] - base_val
            if abs(actual_step) < 1e-6:
                p_plus[pk] = max(lo, base_val - step)
                actual_step = p_plus[pk] - base_val
            _, m_plus = _eval_measures(p_plus)
            for i, mk in enumerate(m_keys):
                J[i, j] = (float(m_plus.get(mk, 0.0)) - float(cur_m.get(mk, 0.0))) / actual_step

        # Woodbury measurement-space normal system: K = diag(lam) + J * Lambda^-1 * J^T.
        K = np.diag(np.full(m_cnt, lam, dtype=np.float64)) + (J * inv_prior[None, :]) @ J.T
        try:
            nu = np.linalg.solve(K, r)
        except np.linalg.LinAlgError:
            nu = np.linalg.lstsq(K, r, rcond=None)[0]
        delta = inv_prior * (J.T @ nu)
        for j, (_mk, pk, lo, hi) in enumerate(active):
            max_step = 20.0 if pk == "height_cm" else 0.22
            d_clamped = max(-max_step, min(max_step, float(delta[j])))
            params[pk] = max(lo, min(hi, float(params.get(pk, 1.0)) + d_clamped))
        cur_v, cur_m = _eval_measures(params)

    errors_mm = {mk: round(abs(targets[mk] - float(cur_m.get(mk, 0.0))) * 10.0, 2) for mk in m_keys}
    receipt = {
        "pinned": m_keys,
        "iterations": used_iters,
        "targets_cm": {mk: round(targets[mk], 2) for mk in m_keys},
        "before_cm": {mk: round(float(before_m.get(mk, 0.0)), 2) for mk in m_keys},
        "after_cm": {mk: round(float(cur_m.get(mk, 0.0)), 2) for mk in m_keys},
        "errors_mm": errors_mm,
        "max_error_mm": max(errors_mm.values()) if errors_mm else 0.0,
    }
    return cur_v, params, receipt


def _deform_single_foot(pts, side_sign, ground_z, params):
    """Apply normalized ankle-ball padding, multi-chamber plantar squash, toe grooves & nail beds."""
    import numpy as np

    p = pts.copy()
    z0 = float(ground_z) if ground_z is not None else float(np.min(p[:, 2]))
    # Facing -Y: heel has larger Y, toes have smaller Y.
    y_heel = float(np.max(p[:, 1]))
    y_toe = float(np.min(p[:, 1]))
    length = max(0.05, y_heel - y_toe)
    t = (y_heel - p[:, 1]) / length  # 0 = heel, ~0.70 = ball, 1 = toe tip
    x_mid = float(np.median(p[:, 0]))
    half_w = max(0.015, 0.5 * float(np.ptp(p[:, 0])))
    # u in [-1, 1]: -1 = medial (inner arch / big toe), +1 = lateral (outer edge / little toe).
    u = ((p[:, 0] - x_mid) * side_sign) / half_w
    z_top = max(z0 + 0.03, float(np.percentile(p[:, 2], 95)))
    h = np.clip((p[:, 2] - z0) / max(0.02, z_top - z0), 0.0, 1.5)

    # 1. Foot length, forefoot width, toe length & toe fullness.
    len_s = float(params.get("foot_length_scale", 1.0))
    wid_s = float(params.get("foot_width_scale", 1.0))
    toe_len = float(params.get("toe_length_scale", 1.0))
    toe_full = float(params.get("toe_fullness", 0.0))
    ankle_anchor = 1.0 - _smoothstep(0.65, 1.05, h)

    if abs(len_s - 1.0) > 1e-5:
        p[:, 1] -= (len_s - 1.0) * (y_heel - p[:, 1]) * ankle_anchor
    if abs(wid_s - 1.0) > 1e-5:
        w_mask = _smoothstep(0.15, 0.65, t) * ankle_anchor
        p[:, 0] = x_mid + (p[:, 0] - x_mid) * (1.0 + (wid_s - 1.0) * w_mask)
    if abs(toe_len - 1.0) > 1e-5:
        toe_m = _smoothstep(0.66, 0.78, t) * ankle_anchor
        p[:, 1] -= (toe_len - 1.0) * np.maximum(0.0, (t - 0.68) * length) * toe_m
    if abs(toe_full) > 1e-5:
        tf_m = _smoothstep(0.68, 0.84, t) * (1.0 - _smoothstep(0.55, 0.85, h))
        p[:, 2] += toe_full * 0.0045 * tf_m * (h - 0.15)
        p[:, 0] += side_sign * toe_full * 0.0030 * tf_m * u

    # 2. Arch lift (medial plantar dome), instep fullness, heel padding.
    arch = float(params.get("arch_lift", 0.0))
    if abs(arch) > 1e-5:
        medial = _smoothstep(0.15, -0.75, u)
        arch_m = _bell(t, 0.44, 0.16) * medial * (1.0 - _smoothstep(0.15, 0.55, h))
        p[:, 2] += arch * 0.011 * arch_m

    instep = float(params.get("instep_fullness", 0.0))
    if abs(instep) > 1e-5:
        ins_m = _bell(t, 0.46, 0.18) * _smoothstep(0.32, 0.78, h) * (1.0 - _smoothstep(0.90, 1.15, h))
        p[:, 2] += instep * 0.010 * ins_m

    heel_p = float(params.get("heel_padding", 0.0))
    if abs(heel_p) > 1e-5:
        hl_m = (1.0 - _smoothstep(0.18, 0.34, t)) * (1.0 - _smoothstep(0.45, 0.80, h))
        p[:, 1] += heel_p * 0.0065 * hl_m * (1.0 - t * 3.0).clip(0.0, 1.0)
        p[:, 0] += side_sign * heel_p * 0.0045 * hl_m * u

    # 3. Multi-chamber plantar ground-contact compression + volume-preserving lateral rim bulge.
    load = max(0.0, min(1.0, float(params.get("plantar_load", 0.0))))
    if load > 1e-5:
        grip = max(0.0, min(1.0, float(params.get("grip", 0.35))))
        eps = math.log(1.0 + 2.0 * load)  # logarithmic plantar pad strain
        # Weight chambers: heel pad (t~0.12), metatarsal ball (t~0.68), lateral rim (u>0.25), toe pads (t~0.88).
        ch_heel = _bell(t, 0.13, 0.12)
        ch_ball = _bell(t, 0.67, 0.12)
        ch_lat = _bell(t, 0.42, 0.18) * _smoothstep(-0.05, 0.55, u)
        ch_toes = _bell(t, 0.89, 0.08)
        chamber = np.clip(np.maximum.reduce([ch_heel, ch_ball, 0.65 * ch_lat, 0.75 * ch_toes]), 0.0, 1.0)
        sole_band = 1.0 - _smoothstep(0.0, 0.24, h)
        # Compress sole downward smoothly toward z0 (clamping only sole vertices so high ground_z never crushes dorsum).
        squash = eps * 0.0052 * chamber * sole_band
        sole_mask = (sole_band > 0.02) & (h <= 0.35)
        z_floor = min(z0, float(np.min(p[:, 2])) + 0.025)
        p[sole_mask, 2] = np.maximum(z_floor, p[sole_mask, 2] - squash[sole_mask])
        # Displaced pulp bulges laterally along the rim (<= 3.65 mm, attenuated up to 48% by friction grip).
        rim_band = _bell(h, 0.14, 0.12) * _smoothstep(0.35, 0.85, np.abs(u))
        bulge_m = min(0.00365, eps * 0.0032 * (1.0 - 0.48 * grip))
        p[:, 0] += side_sign * np.sign(u) * bulge_m * chamber * rim_band

    # 3b. Optional radial toe splay & load-coupled arch flattening (v4.0.0 foot ground-contact biomechanics).
    toe_sp = max(0.0, min(1.5, float(params.get("toe_splay", 0.0))))
    arch_fl = max(0.0, min(1.5, float(params.get("coupled_arch_flatten", 0.0))))
    if toe_sp > 1e-5 or arch_fl > 1e-5:
        from .studios.foot_contact.math import apply_foot_load_detail_inplace
        p = apply_foot_load_detail_inplace(p, side_sign, z0, toe_splay=toe_sp, arch_flatten=arch_fl, facing_axis="-Y")

    # 4. Interdigital toe-break grooves (4 tilted clefts in forefoot/toe zone).
    groove = max(0.0, min(1.0, float(params.get("toe_groove_strength", 0.0))))
    if groove > 1e-5:
        cleft_centers = (-0.36, -0.04, 0.28, 0.58)
        toe_zone = _smoothstep(0.70, 0.82, t) * (1.0 - _smoothstep(0.97, 1.02, t))
        cleft_field = np.zeros(len(p), dtype=np.float64)
        for uc in cleft_centers:
            cleft_field = np.maximum(cleft_field, np.exp(-((u - uc) / 0.085) ** 2))
        dorsal_w = _smoothstep(0.18, 0.55, h) * (1.0 - _smoothstep(0.75, 1.0, h))
        p[:, 2] -= groove * 0.0024 * toe_zone * cleft_field * dorsal_w

    # 5. Dorsal nail-bed seating + raised perinychial cuticle rim on the 5 distal toe regions.
    nail_d = max(0.0, min(1.0, float(params.get("nail_bed_depth", 0.0))))
    cuticle = max(0.0, min(1.0, float(params.get("cuticle_ridge", 0.0))))
    if nail_d > 1e-5 or cuticle > 1e-5:
        # (u_center, u_half_width, t_center, t_half_len) for hallux -> 5th toe
        nails = (
            (-0.62, 0.22, 0.91, 0.055),
            (-0.20, 0.13, 0.915, 0.048),
            (0.12, 0.12, 0.895, 0.045),
            (0.42, 0.11, 0.865, 0.042),
            (0.70, 0.10, 0.825, 0.038),
        )
        dorsal_top = _smoothstep(0.28, 0.55, h) * (1.0 - _smoothstep(0.78, 1.02, h))
        dz_nail = np.zeros(len(p), dtype=np.float64)
        for uc, uw, tc, tl in nails:
            un = (u - uc) / uw
            vn = (t - tc) / tl  # -1 = proximal cuticle, +1 = distal free edge
            r2 = un * un + vn * vn
            inside = np.clip(1.0 - _smoothstep(0.65, 1.05, r2), 0.0, 1.0)
            # Nail center depresses more than lateral edges; fades smoothly toward distal edge.
            bed = inside * np.clip(1.0 - 0.68 * un * un, 0.0, 1.0) * np.clip(1.0 - 0.16 * np.maximum(0.0, vn), 0.0, 1.0)
            dz_nail -= nail_d * 0.00165 * bed
            # Raised rounded cuticle bank along lateral & proximal perimeter (fades distally).
            rim = np.exp(-((np.sqrt(np.maximum(1e-9, r2)) - 1.02) / 0.24) ** 2) * (1.0 - _smoothstep(0.25, 0.85, vn))
            dz_nail += cuticle * 0.00095 * rim
        p[:, 2] += dz_nail * dorsal_top

    return p


def _deform_single_hand(pts, side_sign, params):
    """Apply palm width, finger slenderness, and optional fingernail bed seating."""
    import numpy as np

    p = pts.copy()
    x0 = float(np.min(p[:, 0])) if side_sign > 0 else float(np.max(p[:, 0]))
    span_x = max(0.04, float(np.ptp(p[:, 0])))
    along = np.clip(((p[:, 0] - x0) * side_sign) / span_x, 0.0, 1.0)  # 0 = wrist, 1 = fingertips
    cy = float(np.median(p[:, 1]))
    cz = float(np.median(p[:, 2]))

    palm_w = float(params.get("hand_palm_width", 1.0))
    if abs(palm_w - 1.0) > 1e-5:
        pm = _bell(along, 0.35, 0.22) * _smoothstep(0.05, 0.18, along)
        p[:, 1] = cy + (p[:, 1] - cy) * (1.0 + (palm_w - 1.0) * pm)

    slender = float(params.get("finger_slenderness", 0.0))
    if abs(slender) > 1e-5:
        fm = _smoothstep(0.45, 0.62, along)
        s = 1.0 - 0.22 * slender * fm
        p[:, 1] = cy + (p[:, 1] - cy) * s
        p[:, 2] = cz + (p[:, 2] - cz) * s

    return p


def deform_extremity_detail(verts, edges, params, *, bone_anchors=None):
    """Apply anatomical extremity detailing on standalone foot/hand meshes or full humanoid meshes."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64).copy()
    if len(v) < 4:
        return v, {"modified_vertices": 0, "regions": []}

    lm = infer_landmarks(v, edges, bone_anchors=bone_anchors)
    h = lm["height_m"]
    z0 = lm["z_min"]
    cx = lm["center_x"]
    region = str(params.get("region", "FEET")).upper()
    side = str(params.get("side", "BOTH")).upper()
    # Aspect-ratio check ensures small upright figurines (<0.45 m tall) are not misclassified as a standalone foot.
    is_standalone = h < 0.45 and (float(np.ptp(v[:, 1])) > 0.85 * h or float(np.ptp(v[:, 0])) > 0.85 * h)
    standalone_side = (("RIGHT", -1.0),) if side == "RIGHT" else (("LEFT", 1.0),)

    touched = np.zeros(len(v), dtype=bool)
    applied_regions = []

    do_feet = region in ("FEET", "BOTH") or (region == "AUTO" and (not is_standalone or float(np.ptp(v[:, 1])) >= float(np.ptp(v[:, 0]))))
    do_hands = region in ("HANDS", "BOTH") or (region == "AUTO" and not do_feet)

    if do_feet:
        foot_cut = z0 + (h if is_standalone else max(0.075 * h, lm["ankle_z"] - z0))
        sides = standalone_side if is_standalone else (
            (("LEFT", 1.0), ("RIGHT", -1.0)) if side == "BOTH" else ((side, 1.0 if side == "LEFT" else -1.0),)
        )
        for s_name, s_sign in sides:
            mask = (v[:, 2] <= foot_cut) if is_standalone else ((v[:, 2] <= foot_cut) & ((v[:, 0] - cx) * s_sign > 0.001))
            if np.count_nonzero(mask) < 6:
                continue
            v[mask] = _deform_single_foot(v[mask], s_sign, params.get("ground_z", z0), params)
            touched |= mask
            applied_regions.append("FOOT_" + s_name[0])

    if do_hands:
        upper = np.ones(len(v), dtype=bool) if is_standalone else ((v[:, 2] >= lm["thigh_z"] - 0.05 * h) & (v[:, 2] <= lm["shoulder_z"] + 0.12 * h))
        max_x = float(np.max(np.abs(v[upper, 0] - cx))) if np.any(upper) else 0.0
        sides = standalone_side if is_standalone else (
            (("LEFT", 1.0), ("RIGHT", -1.0)) if side == "BOTH" else ((side, 1.0 if side == "LEFT" else -1.0),)
        )
        for s_name, s_sign in sides:
            mask = upper if is_standalone else (upper & ((v[:, 0] - cx) * s_sign > 0.72 * max_x))
            if np.count_nonzero(mask) < 6:
                continue
            v[mask] = _deform_single_hand(v[mask], s_sign, params)
            touched |= mask
            applied_regions.append("HAND_" + s_name[0])

    max_disp_mm = float(np.max(np.linalg.norm(v - np.asarray(verts, dtype=np.float64), axis=1)) * 1000.0) if len(v) else 0.0
    return v, {
        "modified_vertices": int(np.count_nonzero(touched)),
        "regions": applied_regions,
        "max_displacement_mm": round(max_disp_mm, 3),
    }
