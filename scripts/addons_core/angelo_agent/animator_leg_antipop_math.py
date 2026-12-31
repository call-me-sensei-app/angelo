# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure math for Soft Leg Anti-Pop (stance weighting, pelvis compensation, effector soft-IK, 2-bone FK)."""

import math

from .animator_leg_antipop_detect import (
    ANTIPOP_OWNER_TAG,
    CONTACT_MODES,
    DEFAULT_ANTIPOP_LAYER,
    DEFAULT_JITTER_DAMP,
    DEFAULT_MAX_DROP_RATIO,
    DEFAULT_MAX_RATIO,
    DEFAULT_SOFT_RATIO,
    KEY_MODES,
    LEG_SCOPES,
    LIMB_SCOPES,
    MAX_ANTIPOP_FRAMES,
    MAX_DIAGNOSTIC_FRAMES,
    MAX_DROP_CAP,
    MAX_MAX_RATIO,
    MAX_SOFT_RATIO,
    MIN_MAX_RATIO,
    MIN_SOFT_RATIO,
    OPERATIONS,
    OUTPUT_MODES,
    PIN_RAMP_SECONDS,
    RAMP_SECONDS,
    SOLVE_MODES,
    _add,
    _cross,
    _dot,
    _is_finite_vec3,
    _mul,
    _norm,
    _smootherstep,
    _smoothstep,
    _sub,
    _unit,
    boundary_pin_envelope,
    clamp_soft_params,
    classify_ik_fk_frame,
    compute_jitter_damped_ratios,
    detect_knee_pops,
    knee_bend_angle_from_joints_rad,
    knee_bend_angle_rad,
    leg_extension_ratio,
    ratio_from_bend_angle_rad,
    segment_ik_fk_states,
    smooth_bend_plane_vectors,
    soft_target_ratio,
)
from . import ik_soft


def infer_leg_stance_weights(
    ankle_pts, leg_len, fps=30.0, contact_mode="AUTO", rest_ankle_z=None, hip_pts=None,
):
    """Return smooth per-frame stance weights in ``[0.0, 1.0]`` for pelvis anti-pop compensation."""
    n = len(ankle_pts)
    if n == 0:
        return []
    mode = str(contact_mode or "AUTO").upper()
    if mode == "ALL_FRAMES":
        return [1.0] * n

    rate = max(float(fps) if fps else 30.0, 1.0)
    length = max(float(leg_len), 1e-4)
    zs = [float(p[2]) for p in ankle_pts]
    z_min, z_max = min(zs), max(zs)
    z_tol = max(0.055 * length, 0.03)
    v_tol = max(0.45 * length, 0.18)

    if n == 1:
        if mode == "GROUNDED" and rest_ankle_z is not None:
            return [1.0 if zs[0] <= float(rest_ankle_z) + z_tol else 0.0]
        if hip_pts and len(hip_pts) >= 1 and zs[0] >= float(hip_pts[0][2]) - 0.25 * length:
            return [0.0]
        return [1.0]

    speeds = [0.0] * n
    vz = [0.0] * n
    for i in range(n):
        if i == 0:
            d = _sub(ankle_pts[1], ankle_pts[0])
            speeds[i], vz[i] = _norm(d) * rate, abs(d[2]) * rate
        elif i == n - 1:
            d = _sub(ankle_pts[n - 1], ankle_pts[n - 2])
            speeds[i], vz[i] = _norm(d) * rate, abs(d[2]) * rate
        else:
            d_prev = _sub(ankle_pts[i], ankle_pts[i - 1])
            d_next = _sub(ankle_pts[i + 1], ankle_pts[i])
            speeds[i] = min(_norm(d_prev), _norm(d_next)) * rate
            vz[i] = min(abs(d_prev[2]), abs(d_next[2])) * rate

    if mode == "AUTO" and (z_max - z_min) <= 0.06 * length:
        if rest_ankle_z is not None and z_min > float(rest_ankle_z) + 0.30 * length:
            if all(s > v_tol for s in speeds):
                return [0.0] * n
        return [1.0] * n

    ref_z = float(rest_ankle_z) if (mode == "GROUNDED" and rest_ankle_z is not None) else z_min
    if (
        mode == "AUTO"
        and rest_ankle_z is not None
        and z_min > float(rest_ankle_z) + 0.25 * length
        and min(speeds) > v_tol
    ):
        return [0.0] * n

    active = [False] * n
    for i in range(n):
        near_floor = zs[i] <= ref_z + z_tol
        slow = speeds[i] <= v_tol
        vert_calm = vz[i] <= 0.55 * v_tol
        below_hip = True
        if hip_pts is not None and i < len(hip_pts):
            below_hip = zs[i] < float(hip_pts[i][2]) - 0.30 * length
        if mode == "GROUNDED":
            active[i] = near_floor and slow
        elif rest_ankle_z is not None and z_min > float(rest_ankle_z) + 0.25 * length:
            active[i] = slow and vert_calm and below_hip
        else:
            active[i] = (near_floor and speeds[i] <= 2.2 * v_tol) or (slow and vert_calm and below_hip)

    if all(active):
        return [1.0] * n
    if not any(active):
        return [0.0] * n

    ramp = max(2, min(8, int(round(RAMP_SECONDS * rate))))
    prev_on, next_on = [None] * n, [None] * n
    last_i = None
    for i in range(n):
        if active[i]:
            last_i = i
        else:
            prev_on[i] = last_i
    next_i = None
    for i in range(n - 1, -1, -1):
        if active[i]:
            next_i = i
        else:
            next_on[i] = next_i

    weights = [0.0] * n
    for i in range(n):
        if active[i]:
            weights[i] = 1.0
            continue
        wp = _smoothstep(1.0 - (i - prev_on[i]) / (ramp + 1.0)) if prev_on[i] is not None and (i - prev_on[i]) <= ramp else 0.0
        wn = _smoothstep(1.0 - (next_on[i] - i) / (ramp + 1.0)) if next_on[i] is not None and (next_on[i] - i) <= ramp else 0.0
        weights[i] = min(1.0, max(wp, wn))
    return weights


def effector_soft_weights(stance_weights, contact_mode="AUTO"):
    """Convert stance weights into effector-pull weights for ``SOFT_IK_EFFECTOR`` mode."""
    n = len(stance_weights)
    if n == 0:
        return []
    mode = str(contact_mode or "AUTO").upper()
    if mode == "ALL_FRAMES":
        return [1.0] * n
    if mode == "GROUNDED":
        return [max(0.0, min(1.0, 1.0 - float(w))) for w in stance_weights]
    if any(float(w) < 0.5 for w in stance_weights):
        return [max(0.0, min(1.0, 1.0 - float(w))) for w in stance_weights]
    return [1.0] * n


def _project_pelvis_for_leg(delta_t, span_t, target_d, prefer_vertical):
    """Project one frame's 3D pelvis offset ``delta_t`` to satisfy ``||span_t - delta_t|| <= target_d``."""
    vx, vy, vz = span_t[0] - delta_t[0], span_t[1] - delta_t[1], span_t[2] - delta_t[2]
    d = math.sqrt(vx * vx + vy * vy + vz * vz)
    if d <= target_d + 1e-9 or d <= 1e-12:
        return delta_t
    deficit = d - target_d
    scale = deficit / d
    radial = (delta_t[0] + vx * scale, delta_t[1] + vy * scale, delta_t[2] + vz * scale)
    if not prefer_vertical or vz >= -0.25 * d:
        return radial

    d_xy = math.hypot(vx, vy)
    if d_xy >= 0.96 * target_d:
        return radial
    dz_req = (-vz) - math.sqrt(max(0.0, target_d * target_d - d_xy * d_xy))
    if dz_req <= 0.0 or dz_req >= 1.55 * deficit:
        return radial

    vert = (delta_t[0], delta_t[1], delta_t[2] - dz_req)
    w_xy = 1.0 - _smoothstep((d_xy / max(target_d, 1e-9) - 0.84) / 0.12)
    w_dz = 1.0 - _smoothstep((dz_req / max(deficit, 1e-9) - 1.15) / 0.40)
    w_vz = _smoothstep(((-vz / d) - 0.25) / 0.15)
    alpha_v = max(0.0, min(1.0, w_xy * w_dz * w_vz))
    if alpha_v >= 0.9999:
        return vert
    if alpha_v <= 1e-4:
        return radial
    blended = (
        radial[0] + alpha_v * (vert[0] - radial[0]),
        radial[1] + alpha_v * (vert[1] - radial[1]),
        radial[2] + alpha_v * (vert[2] - radial[2]),
    )
    bx, by, bz = span_t[0] - blended[0], span_t[1] - blended[1], span_t[2] - blended[2]
    bd = math.sqrt(bx * bx + by * by + bz * bz)
    if bd > target_d + 1e-9 and bd > 1e-12:
        bscale = (bd - target_d) / bd
        blended = (blended[0] + bx * bscale, blended[1] + by * bscale, blended[2] + bz * bscale)
    return blended


def _clamp_vec_length(v, max_len):
    n = _norm(v)
    if n <= max_len or n <= 1e-12:
        return v, False
    s = max_len / n
    return (v[0] * s, v[1] * s, v[2] * s), True


def _symmetric_project_frame(cur, frame_constraints, prefer_vertical, substeps=3):
    """Symmetrically project ``cur`` onto all active leg balls at one frame (zero L/R order bias)."""
    out = cur
    for _ in range(substeps):
        step_x = step_y = step_z = w_sum = 0.0
        violated = 0
        for sp, rad, w in frame_constraints:
            vx, vy, vz = sp[0] - out[0], sp[1] - out[1], sp[2] - out[2]
            if vx * vx + vy * vy + vz * vz <= (rad + 1e-9) * (rad + 1e-9):
                continue
            proj = _project_pelvis_for_leg(out, sp, rad, prefer_vertical)
            wt = max(w, 1e-4)
            step_x += wt * (proj[0] - out[0])
            step_y += wt * (proj[1] - out[1])
            step_z += wt * (proj[2] - out[2])
            w_sum += wt
            violated += 1
        if violated == 0 or w_sum <= 1e-12:
            break
        inv = 1.0 / w_sum
        out = (out[0] + step_x * inv, out[1] + step_y * inv, out[2] + step_z * inv)
        if violated == 1:
            break
    return out


def solve_pelvis_antipop_offsets(
    legs, fps=30.0, soft_ratio=DEFAULT_SOFT_RATIO, max_ratio=DEFAULT_MAX_RATIO,
    strength=1.0, max_drop_ratio=DEFAULT_MAX_DROP_RATIO, solve_mode="AUTO",
    pin_boundaries=False, pin_start=None, pin_end=None, return_diagnostics=False,
    protected_mask=None, live_soft_by_leg=None, jitter_damp=0.0,
):
    """Compute smooth per-frame 3D world-space pelvis translations eliminating leg popping."""
    if not legs:
        return ([], {"capped_frames": [], "infeasible_frames": []}) if return_diagnostics else []
    count = len(legs[0][0])
    if count == 0:
        return ([], {"capped_frames": [], "infeasible_frames": []}) if return_diagnostics else []

    prefer_vertical = str(solve_mode or "AUTO").upper() == "AUTO"
    rate = max(float(fps) if fps else 30.0, 1.0)
    rs = max(MIN_SOFT_RATIO, min(MAX_SOFT_RATIO, float(soft_ratio)))
    rm = max(rs + 1e-4, min(MAX_MAX_RATIO, float(max_ratio)))
    alpha = max(0.0, min(1.0, float(strength)))

    p_start = bool(pin_boundaries) if pin_start is None else bool(pin_start)
    p_end = bool(pin_boundaries) if pin_end is None else bool(pin_end)
    env = boundary_pin_envelope(count, fps=rate, pin_start=p_start, pin_end=p_end)
    prot = [bool(protected_mask[i]) for i in range(count)] if (protected_mask is not None and len(protected_mask) >= count) else [False] * count

    leg_totals = []
    for _h, _a, l1, l2, _w in legs:
        if isinstance(l1, (list, tuple)) and isinstance(l2, (list, tuple)):
            tots = [max(float(a) + float(b), 1e-9) for a, b in zip(l1, l2)]
        else:
            tots = [max(float(l1) + float(l2), 1e-9)] * count
        leg_totals.append(tots)
    mean_leg_len = sum(sum(tots) / max(len(tots), 1) for tots in leg_totals) / len(leg_totals)
    max_drop_m = max(0.0, float(max_drop_ratio)) * mean_leg_len

    frame_constraints = [[] for _ in range(count)]
    has_trigger = [False] * count
    any_trigger = False
    j_damp = max(0.0, min(1.0, float(jitter_damp or 0.0)))
    for leg_idx, ((hip_pts, ankle_pts, _l1, _l2, weights), tots) in enumerate(zip(legs, leg_totals)):
        ls_seq = (
            live_soft_by_leg[leg_idx]
            if (live_soft_by_leg is not None and leg_idx < len(live_soft_by_leg))
            else None
        )
        raw_ratios = [_norm(_sub(ankle_pts[i], hip_pts[i])) / tots[i] for i in range(count)]
        if j_damp > 1e-6:
            u_seq = [max(float(a), 1e-9) for a in _l1] if isinstance(_l1, (list, tuple)) else [max(float(_l1), 1e-9)] * count
            l_seq = [max(float(b), 1e-9) for b in _l2] if isinstance(_l2, (list, tuple)) else [max(float(_l2), 1e-9)] * count
            damped_ratios = compute_jitter_damped_ratios(raw_ratios, u_seq, l_seq, jitter_damp=j_damp, protected_mask=prot)
        else:
            damped_ratios = raw_ratios
        for i in range(count):
            if prot[i]:
                continue
            sp = _sub(ankle_pts[i], hip_pts[i])
            total = tots[i]
            raw_r = raw_ratios[i]
            w = float(weights[i]) if weights is not None else 1.0
            eff_w = alpha * max(0.0, min(1.0, w))
            if eff_w <= 1e-6:
                continue
            r_base = max(raw_r, rs)
            r_soft_full = soft_target_ratio(r_base, soft_ratio=rs, max_ratio=rm, strength=1.0)
            r_tgt = r_base + eff_w * (r_soft_full - r_base)
            if j_damp > 1e-6 and damped_ratios[i] < r_tgt:
                r_tgt = min(r_tgt, raw_r + eff_w * (damped_ratios[i] - raw_r))

            # Account for per-frame live Soft-IK compression so pelvis drop never double-compresses the leg.
            if ls_seq is not None and i < len(ls_seq) and ls_seq[i] is not None:
                w_l, s_l, m_l = float(ls_seq[i][0]), float(ls_seq[i][1]), float(ls_seq[i][2])
                if w_l > 1e-6:
                    y_live = ik_soft.soft_ik_effective_ratio(raw_r, w_l, s_l, m_l)
                    if y_live <= r_tgt + 1e-6:
                        continue
                    r_ctrl, _st = ik_soft.invert_soft_ik_ratio(r_tgt, w_l, s_l, m_l)
                    r_tgt = min(r_base, r_ctrl)
                    if raw_r <= r_tgt + 1e-6:
                        continue

            frame_constraints[i].append((sp, r_tgt * total, eff_w))
            if raw_r > r_tgt + 1e-6 and env[i] > 1e-6:
                has_trigger[i] = True
                any_trigger = True

    if not any_trigger or max_drop_m <= 1e-9:
        zeros = [(0.0, 0.0, 0.0)] * count
        return (zeros, {"capped_frames": [], "infeasible_frames": []}) if return_diagnostics else zeros

    delta = [(0.0, 0.0, 0.0)] * count
    for i in range(count):
        if not prot[i] and frame_constraints[i] and has_trigger[i]:
            cur = _symmetric_project_frame((0.0, 0.0, 0.0), frame_constraints[i], prefer_vertical, substeps=4)
            delta[i], _ = _clamp_vec_length(cur, max_drop_m)

    if count > 2:
        iterations = max(8, min(48, int(round((rate * 0.12) ** 2))))
        for _ in range(iterations):
            nxt = list(delta)
            if prot[0]:
                nxt[0] = (0.0, 0.0, 0.0)
            else:
                c0, c1 = delta[0], ((0.0, 0.0, 0.0) if prot[1] else delta[1])
                ws, wn = (0.55, 0.45) if has_trigger[0] else (0.50, 0.48)
                nxt[0] = (ws * c0[0] + wn * c1[0], ws * c0[1] + wn * c1[1], ws * c0[2] + wn * c1[2])

            if prot[-1]:
                nxt[-1] = (0.0, 0.0, 0.0)
            else:
                cl, cp = delta[-1], ((0.0, 0.0, 0.0) if prot[-2] else delta[-2])
                ws, wn = (0.55, 0.45) if has_trigger[-1] else (0.50, 0.48)
                nxt[-1] = (ws * cl[0] + wn * cp[0], ws * cl[1] + wn * cp[1], ws * cl[2] + wn * cp[2])

            for i in range(1, count - 1):
                if prot[i]:
                    nxt[i] = (0.0, 0.0, 0.0)
                    continue
                a = (0.0, 0.0, 0.0) if prot[i - 1] else delta[i - 1]
                c = delta[i]
                b = (0.0, 0.0, 0.0) if prot[i + 1] else delta[i + 1]
                wn = 0.45 if has_trigger[i] else 0.44
                nxt[i] = (
                    wn * (a[0] + b[0]) + 0.10 * c[0],
                    wn * (a[1] + b[1]) + 0.10 * c[1],
                    wn * (a[2] + b[2]) + 0.10 * c[2],
                )

            for i in range(count):
                if prot[i]:
                    nxt[i] = (0.0, 0.0, 0.0)
                elif frame_constraints[i]:
                    cur = _symmetric_project_frame(nxt[i], frame_constraints[i], prefer_vertical, substeps=3)
                    nxt[i], _ = _clamp_vec_length(cur, max_drop_m)
            delta = nxt

    if p_start or p_end:
        delta = [(0.0, 0.0, 0.0) if prot[i] else _mul(d, e) for i, (d, e) in enumerate(zip(delta, env))]
        if p_start:
            delta[0] = (0.0, 0.0, 0.0)
        if p_end:
            delta[-1] = (0.0, 0.0, 0.0)
    elif any(prot):
        delta = [(0.0, 0.0, 0.0) if prot[i] else d for i, d in enumerate(delta)]

    if not return_diagnostics:
        return delta

    capped, infeasible = [], []
    for i in range(count):
        if prot[i] or not frame_constraints[i]:
            continue
        if _norm(delta[i]) >= max_drop_m - 1e-6 and any(
            _norm(_sub(sp, delta[i])) > rad + 5e-4 for sp, rad, _w in frame_constraints[i]
        ):
            capped.append(i)
        if any(
            _norm(_sub(_sub(ankle_pts[i], hip_pts[i]), delta[i])) > rm * tots[i] + 5e-4
            for (hip_pts, ankle_pts, _l1, _l2, weights), tots in zip(legs, leg_totals)
            if (float(weights[i]) if weights is not None else 1.0) * env[i] * alpha > 0.5
        ):
            infeasible.append(i)
    return delta, {"capped_frames": capped, "infeasible_frames": infeasible}


def solve_effector_soft_ik(
    hip_pts, ankle_pts, upper_len, lower_len, weights=None, fps=30.0,
    soft_ratio=DEFAULT_SOFT_RATIO, max_ratio=DEFAULT_MAX_RATIO, strength=1.0,
    pin_boundaries=False, pin_start=None, pin_end=None,
    live_soft_params=None, jitter_damp=DEFAULT_JITTER_DAMP, protected_mask=None,
):
    """Pull an IK effector smoothly toward limb root when extension exceeds ``soft_ratio`` (or micro-jitter triggers).

    When ``live_soft_params=(w_live, s_live, m_live)`` has active live Soft-IK (``w_live > 0``),
    prevents double compression by comparing ``y_goal = min(G_live(r), F_requested(r))`` and inverting
    ``G_live`` whenever tighter compression is needed.
    """
    n = min(len(hip_pts), len(ankle_pts))
    if n == 0:
        return []
    p_start = bool(pin_boundaries) if pin_start is None else bool(pin_start)
    p_end = bool(pin_boundaries) if pin_end is None else bool(pin_end)
    env = boundary_pin_envelope(n, fps=fps, pin_start=p_start, pin_end=p_end)

    if isinstance(upper_len, (list, tuple)) and isinstance(lower_len, (list, tuple)):
        u_lens = [max(float(a), 1e-9) for a in upper_len[:n]]
        l_lens = [max(float(b), 1e-9) for b in lower_len[:n]]
        totals = [max(a + b, 1e-9) for a, b in zip(u_lens, l_lens)]
    else:
        u_lens = [max(float(upper_len), 1e-9)] * n
        l_lens = [max(float(lower_len), 1e-9)] * n
        totals = [max(float(upper_len) + float(lower_len), 1e-9)] * n

    raw_ratios = [_norm(_sub(ankle_pts[i], hip_pts[i])) / totals[i] for i in range(n)]
    j_damp = max(0.0, min(1.0, float(jitter_damp or 0.0)))
    damped_ratios = (
        compute_jitter_damped_ratios(raw_ratios, u_lens, l_lens, j_damp, protected_mask=protected_mask)
        if j_damp > 1e-6 else raw_ratios
    )
    per_frame_live = None
    const_live = None
    if live_soft_params is not None and len(live_soft_params) > 0:
        if isinstance(live_soft_params[0], (list, tuple)):
            per_frame_live = live_soft_params
        elif len(live_soft_params) == 3:
            const_live = (float(live_soft_params[0]), float(live_soft_params[1]), float(live_soft_params[2]))

    out = []
    for i in range(n):
        h, a, total = hip_pts[i], ankle_pts[i], totals[i]
        w = float(weights[i]) if weights is not None else 1.0
        eff_strength = max(0.0, min(1.0, float(strength))) * max(0.0, min(1.0, w)) * env[i]
        if eff_strength <= 1e-6:
            out.append((float(a[0]), float(a[1]), float(a[2])))
            continue
        sp = _sub(a, h)
        d = _norm(sp)
        r = raw_ratios[i]
        if d <= 1e-12:
            out.append((float(a[0]), float(a[1]), float(a[2])))
            continue
        r_req_soft = (
            soft_target_ratio(r, soft_ratio=soft_ratio, max_ratio=max_ratio, strength=eff_strength)
            if r > soft_ratio else r
        )
        r_req_jit = r + eff_strength * (damped_ratios[i] - r)
        r_goal = min(r_req_soft, r_req_jit)

        if per_frame_live is not None and i < len(per_frame_live) and per_frame_live[i] is not None:
            w_live, s_live, m_live = (
                float(per_frame_live[i][0]), float(per_frame_live[i][1]), float(per_frame_live[i][2]),
            )
        elif const_live is not None:
            w_live, s_live, m_live = const_live
        else:
            w_live = s_live = m_live = 0.0

        if w_live > 1e-6:
            y_live = ik_soft.soft_ik_effective_ratio(r, w_live, s_live, m_live)
            y_goal = min(y_live, r_goal)
            if y_goal >= y_live - 1e-6:
                out.append((float(a[0]), float(a[1]), float(a[2])))
                continue
            r_ctrl, _st = ik_soft.invert_soft_ik_ratio(y_goal, w_live, s_live, m_live)
            r_final = min(r, r_ctrl)
        else:
            r_final = r_goal

        if r_final >= r - 1e-6:
            out.append((float(a[0]), float(a[1]), float(a[2])))
            continue
        scale = (r_final * total) / d
        out.append((h[0] + sp[0] * scale, h[1] + sp[1] * scale, h[2] + sp[2] * scale))
    return out


def solve_two_bone_knee_pos(hip, ankle_goal, upper_len, lower_len, bend_hint):
    """Analytic 2-bone IK knee placement returning ``(knee_pos, reached_ankle_pos)``."""
    l1, l2 = max(float(upper_len), 1e-9), max(float(lower_len), 1e-9)
    span = _sub(ankle_goal, hip)
    raw_d = _norm(span)
    axis = _unit(span, (0.0, 0.0, -1.0))

    d = max(abs(l1 - l2) + 1e-5, min((l1 + l2) - 1e-5, raw_d))
    reached = _add(hip, _mul(axis, d))

    proj = _sub(bend_hint, _mul(axis, _dot(bend_hint, axis)))
    if _norm(proj) <= 1e-8:
        alt = (0.0, -1.0, 0.0) if abs(axis[1]) < 0.9 else (1.0, 0.0, 0.0)
        proj = _sub(alt, _mul(axis, _dot(alt, axis)))
    bend_dir = _unit(proj, (0.0, -1.0, 0.0))

    along = (l1 * l1 - l2 * l2 + d * d) / (2.0 * d)
    perp = math.sqrt(max(0.0, l1 * l1 - along * along))
    knee = _add(_add(hip, _mul(axis, along)), _mul(bend_dir, perp))
    return knee, reached
