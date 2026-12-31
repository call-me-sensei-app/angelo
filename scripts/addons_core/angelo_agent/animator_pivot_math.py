# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python rigid multi-pivot chain math & contact point suggestion (NO_NUMPY_OK).

Unifies nested and frame-switched pivots into one ordered chain of clamped rigid rotations:
    ``W(t) = M0(t) @ prod_j [ C_j @ R_j(t) @ C_j^-1 ]``
where ``M0(t)`` is the target's rigid world transform (scale excluded), ``C_j`` is pivot ``j``'s
rigid frame in target-local space, and ``R_j(t)`` is pivot ``j``'s clamped Euler rotation + slide.
"""

import math

from . import anim_offset_math as om

MAX_MULTI_PIVOTS = 8
MAX_PIVOT_KEYS = 32
MAX_PIVOT_FRAMES = 10000
PIVOT_SPACES = ("WORLD", "LOCAL")
PIVOT_EASES = ("SMOOTH", "LINEAR")
BASE_MOTION_MODES = ("HOLD", "PLAY")
OUTPUT_MODES = ("BASE", "OFFSET_LAYER")
PIVOT_KEY_MODES = ("DENSE", "SPARSE_FIT")
DEFAULT_SPARSE_SLIP_MM = 0.5
MIN_SPARSE_SLIP_MM = 0.05
MAX_SPARSE_SLIP_MM = 20.0


def _smoothstep(u):
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    return u * u * (3.0 - 2.0 * u)


def euler_xyz_deg_to_quat(deg_xyz):
    """Intrinsic XYZ Euler angles in degrees -> unit quaternion ``(w, x, y, z)`` matching Blender XYZ."""
    rx = math.radians(float(deg_xyz[0])) * 0.5
    ry = math.radians(float(deg_xyz[1])) * 0.5
    rz = math.radians(float(deg_xyz[2])) * 0.5
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # Blender XYZ Euler applies Rz @ Ry @ Rx:
    qx = (cx, sx, 0.0, 0.0)
    qy = (cy, 0.0, sy, 0.0)
    qz = (cz, 0.0, 0.0, sz)
    return om.quat_normalize(om.quat_mul(qz, om.quat_mul(qy, qx)))


def quat_rotate_vec(q, v):
    """Rotate 3-vector ``v`` by unit quaternion ``q``."""
    w, x, y, z = om.quat_normalize(q)
    vx, vy, vz = float(v[0]), float(v[1]), float(v[2])
    tx = 2.0 * (y * vz - z * vy)
    ty = 2.0 * (z * vx - x * vz)
    tz = 2.0 * (x * vy - y * vx)
    return (
        vx + w * tx + (y * tz - z * ty),
        vy + w * ty + (z * tx - x * tz),
        vz + w * tz + (x * ty - y * tx),
    )


def rigid_identity():
    return ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0))


def rigid_mul(a, b):
    """Compose rigid transforms ``(pos, quat)``: ``A @ B``."""
    pa, qa = a
    pb, qb = b
    rb = quat_rotate_vec(qa, pb)
    return (
        (pa[0] + rb[0], pa[1] + rb[1], pa[2] + rb[2]),
        om.quat_normalize(om.quat_mul(qa, qb)),
    )


def rigid_inv(a):
    """Invert rigid transform ``(pos, quat)``."""
    pa, qa = a
    qi = om.quat_conj(om.quat_normalize(qa))
    pi = quat_rotate_vec(qi, (-pa[0], -pa[1], -pa[2]))
    return (pi, qi)


def rigid_transform_point(a, pt):
    pa, qa = a
    r = quat_rotate_vec(qa, pt)
    return (pa[0] + r[0], pa[1] + r[1], pa[2] + r[2])


def rigid_lerp_slerp(a, b, s):
    u = max(0.0, min(1.0, float(s)))
    pa, qa = a
    pb, qb = b
    pos = (
        pa[0] + u * (pb[0] - pa[0]),
        pa[1] + u * (pb[1] - pa[1]),
        pa[2] + u * (pb[2] - pa[2]),
    )
    return (pos, om.quat_slerp(qa, qb, u))


def evaluate_pivot_local_motion(pivot_spec, t):
    """Evaluate a single pivot's clamped Euler rotation + optional slide ``R_j(t)`` at float frame ``t``.

    Euler channels are interpolated before conversion to quaternion so tumbles past 360 deg work cleanly.
    """
    keys = sorted(pivot_spec["keys"], key=lambda k: float(k["frame"]))
    if not keys:
        return rigid_identity()
    tf = float(t)
    ease = str(pivot_spec.get("ease") or "SMOOTH").upper()

    def _k_rot(k):
        r = k.get("rotation_deg") or (0.0, 0.0, 0.0)
        return (float(r[0]), float(r[1]), float(r[2]))

    def _k_slide(k):
        s = k.get("slide") or (0.0, 0.0, 0.0)
        return (float(s[0]), float(s[1]), float(s[2]))

    if tf <= float(keys[0]["frame"]):
        rot_deg = _k_rot(keys[0])
        slide = _k_slide(keys[0])
    elif tf >= float(keys[-1]["frame"]):
        rot_deg = _k_rot(keys[-1])
        slide = _k_slide(keys[-1])
    else:
        lo = 0
        for idx in range(len(keys) - 1):
            if float(keys[idx]["frame"]) <= tf <= float(keys[idx + 1]["frame"]):
                lo = idx
                break
        k0, k1 = keys[lo], keys[lo + 1]
        f0, f1 = float(k0["frame"]), float(k1["frame"])
        u = (tf - f0) / max(f1 - f0, 1e-12)
        w = _smoothstep(u) if ease == "SMOOTH" else u
        r0, r1 = _k_rot(k0), _k_rot(k1)
        s0, s1 = _k_slide(k0), _k_slide(k1)
        rot_deg = (r0[0] + w * (r1[0] - r0[0]), r0[1] + w * (r1[1] - r0[1]), r0[2] + w * (r1[2] - r0[2]))
        slide = (s0[0] + w * (s1[0] - s0[0]), s0[1] + w * (s1[1] - s0[1]), s0[2] + w * (s1[2] - s0[2]))

    return (slide, euler_xyz_deg_to_quat(rot_deg))


def _m0_at_time(m0_by_frame, sorted_frames, t):
    if not sorted_frames:
        return rigid_identity()
    tf = float(t)
    if tf in m0_by_frame:
        return m0_by_frame[tf]
    it = int(round(tf))
    if abs(tf - it) < 1e-6 and it in m0_by_frame:
        return m0_by_frame[it]
    if tf <= float(sorted_frames[0]):
        return m0_by_frame[sorted_frames[0]]
    if tf >= float(sorted_frames[-1]):
        return m0_by_frame[sorted_frames[-1]]
    lo, hi = 0, len(sorted_frames) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if float(sorted_frames[mid]) <= tf:
            lo = mid
        else:
            hi = mid
    f0, f1 = sorted_frames[lo], sorted_frames[hi]
    u = (tf - float(f0)) / max(float(f1) - float(f0), 1e-12)
    return rigid_lerp_slerp(m0_by_frame[f0], m0_by_frame[f1], u)


def resolve_pivot_local_frames(m0_by_frame, sorted_frames, pivots, *, base_motion="HOLD"):
    """Compute each pivot ``j``'s static target-local rigid frame ``C_j`` in contact order.

    For ``space == 'LOCAL'``, ``at`` is already in target-local coordinates.
    For ``space == 'WORLD'``, ``at`` is placed at world point ``p`` at pivot ``j``'s first keyframe ``t_j``:
        ``c_j = ( M0_eff(t_j) @ prod_{i<j} L_i(t_j) )^-1 @ (p, R_axes)``
    """
    if not pivots:
        return [], None, None
    t_first = min(float(k["frame"]) for p in pivots for k in p["keys"])
    t_last = max(float(k["frame"]) for p in pivots for k in p["keys"])
    mode = str(base_motion or "HOLD").upper()
    m0_hold = _m0_at_time(m0_by_frame, sorted_frames, t_first)

    def _m0_eff(t):
        if mode == "HOLD" and t_first <= t <= t_last:
            return m0_hold
        return _m0_at_time(m0_by_frame, sorted_frames, t)

    c_frames = []
    for idx, piv in enumerate(pivots):
        t_j = min(float(k["frame"]) for k in piv["keys"])
        at = tuple(float(c) for c in piv["at"])
        axes_q = euler_xyz_deg_to_quat(piv["axes_deg"]) if piv.get("axes_deg") is not None else (1.0, 0.0, 0.0, 0.0)
        space = str(piv.get("space") or "WORLD").upper()
        if space == "LOCAL":
            c_frames.append((at, axes_q))
        else:
            acc = _m0_eff(t_j)
            for prev_i in range(idx):
                c_prev = c_frames[prev_i]
                r_prev = evaluate_pivot_local_motion(pivots[prev_i], t_j)
                l_prev = rigid_mul(rigid_mul(c_prev, r_prev), rigid_inv(c_prev))
                acc = rigid_mul(acc, l_prev)
            world_frame = (at, axes_q)
            c_frames.append(rigid_mul(rigid_inv(acc), world_frame))
    return c_frames, t_first, t_last


def evaluate_pivot_chain(
    m0_by_frame,
    pivots,
    eval_times,
    *,
    base_motion="HOLD",
    falloff_frames=0,
):
    """Evaluate world rigid transforms ``W(t)`` for every time ``t`` in ``eval_times``.

    Returns ``(w_by_time, c_frames, meta)`` where ``meta`` holds ``t_first``, ``t_last``,
    ``exit_step_mm``, and ``exit_step_deg``.
    """
    sorted_frames = sorted(m0_by_frame.keys())
    if not pivots:
        out = {t: _m0_at_time(m0_by_frame, sorted_frames, t) for t in eval_times}
        return out, [], {"t_first": None, "t_last": None, "exit_step_mm": 0.0, "exit_step_deg": 0.0}

    c_frames, t_first, t_last = resolve_pivot_local_frames(
        m0_by_frame, sorted_frames, pivots, base_motion=base_motion,
    )
    mode = str(base_motion or "HOLD").upper()
    m0_hold = _m0_at_time(m0_by_frame, sorted_frames, t_first)
    rel_len = max(0.0, float(falloff_frames or 0))

    def _chain_local(t):
        prod = rigid_identity()
        for c_j, piv in zip(c_frames, pivots):
            r_j = evaluate_pivot_local_motion(piv, t)
            l_j = rigid_mul(rigid_mul(c_j, r_j), rigid_inv(c_j))
            prod = rigid_mul(prod, l_j)
        return prod

    w_end_hold = rigid_mul(m0_hold, _chain_local(t_last))
    w_by_time = {}
    for t in eval_times:
        tf = float(t)
        m0_t = _m0_at_time(m0_by_frame, sorted_frames, tf)
        if tf < t_first - 1e-6:
            w_by_time[t] = m0_t
        elif tf <= t_last + 1e-6:
            base_t = m0_hold if mode == "HOLD" else m0_t
            w_by_time[t] = rigid_mul(base_t, _chain_local(tf))
        else:
            if rel_len > 1e-6:
                s = _smoothstep((tf - t_last) / rel_len)
                start_rel = w_end_hold if mode == "HOLD" else rigid_mul(m0_t, _chain_local(t_last))
                w_by_time[t] = rigid_lerp_slerp(start_rel, m0_t, s)
            else:
                # Hold final pivoted pose on t_last; after t_last in HOLD mode if falloff==0,
                # return to base motion (and report EXIT_STEP telemetry).
                w_by_time[t] = m0_t

    # Measure exit step between W(t_last) and W(t_last + 1) compared to M0's own 1-frame step.
    m_after = _m0_at_time(m0_by_frame, sorted_frames, t_last + 1.0)
    m_at_last = _m0_at_time(m0_by_frame, sorted_frames, t_last)
    w_at_last = w_end_hold if mode == "HOLD" else rigid_mul(m_at_last, _chain_local(t_last))
    if rel_len > 1e-6:
        s1 = _smoothstep(1.0 / rel_len)
        start_rel1 = w_end_hold if mode == "HOLD" else rigid_mul(m_after, _chain_local(t_last))
        w_after = rigid_lerp_slerp(start_rel1, m_after, s1)
    else:
        w_after = m_after
    dx = w_after[0][0] - w_at_last[0][0]
    dy = w_after[0][1] - w_at_last[0][1]
    dz = w_after[0][2] - w_at_last[0][2]
    b_dx = m_after[0][0] - m_at_last[0][0]
    b_dy = m_after[0][1] - m_at_last[0][1]
    b_dz = m_after[0][2] - m_at_last[0][2]
    exit_step_mm = max(
        0.0,
        (math.sqrt(dx * dx + dy * dy + dz * dz) - math.sqrt(b_dx * b_dx + b_dy * b_dy + b_dz * b_dz)) * 1000.0,
    )
    exit_step_deg = max(
        0.0,
        om.quat_angle_deg(w_at_last[1], w_after[1]) - om.quat_angle_deg(m_at_last[1], m_after[1]),
    )
    return w_by_time, c_frames, {
        "t_first": t_first,
        "t_last": t_last,
        "exit_step_mm": round(exit_step_mm, 3),
        "exit_step_deg": round(exit_step_deg, 3),
    }


def measure_contact_slip_mm(w_by_time, c_frames, pivots):
    """Measure maximum world-space contact slip (mm) of each pivot's anchor during its own non-sliding span."""
    max_slip_mm = 0.0
    for c_j, piv in zip(c_frames, pivots):
        keys = sorted(piv["keys"], key=lambda k: float(k["frame"]))
        if len(keys) < 2:
            continue
        has_slide = any(
            any(abs(float(v)) > 1e-6 for v in (k.get("slide") or (0.0, 0.0, 0.0)))
            for k in keys
        )
        if has_slide:
            continue
        t0, t1 = float(keys[0]["frame"]), float(keys[-1]["frame"])
        span_times = sorted(t for t in w_by_time if t0 - 1e-6 <= float(t) <= t1 + 1e-6)
        if len(span_times) < 2:
            continue
        p0 = rigid_transform_point(w_by_time[span_times[0]], c_j[0])
        for t in span_times[1:]:
            pt = rigid_transform_point(w_by_time[t], c_j[0])
            d = math.sqrt((pt[0] - p0[0]) ** 2 + (pt[1] - p0[1]) ** 2 + (pt[2] - p0[2]) ** 2) * 1000.0
            max_slip_mm = max(max_slip_mm, d)
    return round(max_slip_mm, 4)


def suggest_contact_pivots(bbox_corners_world, target_pos_world, *, is_foot=False):
    """Suggest canonical contact pivots (heel, toe, inner/outer edges, bottom corners) from world bounds."""
    if not bbox_corners_world:
        p = tuple(round(float(c), 4) for c in target_pos_world)
        return [{"name": "origin", "at": list(p), "space": "WORLD"}]
    xs = [float(c[0]) for c in bbox_corners_world]
    ys = [float(c[1]) for c in bbox_corners_world]
    zs = [float(c[2]) for c in bbox_corners_world]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    z0 = min(zs)
    xm, ym = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    if is_foot:
        pts = [
            ("heel", (xm, y1, z0)),
            ("toe", (xm, y0, z0)),
            ("ball", (xm, y0 + 0.25 * (y1 - y0), z0)),
            ("outer_edge", (x1 if xm >= 0.0 else x0, ym, z0)),
            ("inner_edge", (x0 if xm >= 0.0 else x1, ym, z0)),
        ]
    else:
        pts = [
            ("floor_center", (xm, ym, z0)),
            ("front_edge", (xm, y0, z0)),
            ("back_edge", (xm, y1, z0)),
            ("left_edge", (x0, ym, z0)),
            ("right_edge", (x1, ym, z0)),
            ("corner_fl", (x0, y0, z0)),
            ("corner_fr", (x1, y0, z0)),
        ]
    return [{"name": nm, "at": [round(p[0], 4), round(p[1], 4), round(p[2], 4)], "space": "WORLD"} for nm, p in pts]
