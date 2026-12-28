# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure math constants, C1 Soft-IK curve, C2 pin envelope, and knee-pop detection (no bpy, no numpy)."""

import math

DEFAULT_SOFT_RATIO = 0.955
DEFAULT_MAX_RATIO = 0.994
DEFAULT_MAX_DROP_RATIO = 0.08
MIN_SOFT_RATIO = 0.80
MAX_SOFT_RATIO = 0.995
MIN_MAX_RATIO = 0.85
MAX_MAX_RATIO = 0.999
MAX_DROP_CAP = 0.35
MAX_ANTIPOP_FRAMES = 20000

OPERATIONS = ("APPLY", "INSPECT")
LEG_SCOPES = ("BOTH", "LEFT", "RIGHT")
SOLVE_MODES = ("AUTO", "PELVIS_3D", "SOFT_IK_EFFECTOR")
CONTACT_MODES = ("AUTO", "GROUNDED", "ALL_FRAMES")
OUTPUT_MODES = ("BASE", "OFFSET_LAYER")
KEY_MODES = ("DENSE", "KEYFRAMES_ONLY", "CURRENT_FRAME")
DEFAULT_ANTIPOP_LAYER = "Leg Anti-Pop"
ANTIPOP_OWNER_TAG = "antipop"

RAMP_SECONDS = 0.16
PIN_RAMP_SECONDS = 0.22
MAX_DIAGNOSTIC_FRAMES = 16


def _is_finite_vec3(v):
    return len(v) >= 3 and math.isfinite(v[0]) and math.isfinite(v[1]) and math.isfinite(v[2])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _unit(a, fallback=(0.0, -1.0, 0.0)):
    n = _norm(a)
    if n <= 1e-12:
        return fallback
    inv = 1.0 / n
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def _smoothstep(t):
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * (3.0 - 2.0 * t)


def _smootherstep(t):
    """C2-continuous quintic ramp with zero 1st and 2nd derivatives at endpoints."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def clamp_soft_params(
    soft_ratio=DEFAULT_SOFT_RATIO,
    max_ratio=DEFAULT_MAX_RATIO,
    strength=1.0,
    max_drop_ratio=DEFAULT_MAX_DROP_RATIO,
):
    """Clamp minor float32 RNA boundary jitter while validating finite bounds."""
    rs = float(soft_ratio)
    rm = float(max_ratio)
    alpha = float(strength)
    drop = float(max_drop_ratio)
    for val, name in (
        (rs, "soft_ratio"),
        (rm, "max_ratio"),
        (alpha, "strength"),
        (drop, "max_pelvis_drop_ratio"),
    ):
        if not math.isfinite(val):
            raise ValueError(f"{name} must be finite")
    eps = 1e-5
    if MIN_SOFT_RATIO - eps <= rs <= MAX_SOFT_RATIO + eps:
        rs = max(MIN_SOFT_RATIO, min(MAX_SOFT_RATIO, rs))
    if MIN_MAX_RATIO - eps <= rm <= MAX_MAX_RATIO + eps:
        rm = max(MIN_MAX_RATIO, min(MAX_MAX_RATIO, rm))
    if -eps <= alpha <= 1.0 + eps:
        alpha = max(0.0, min(1.0, alpha))
    if -eps <= drop <= MAX_DROP_CAP + eps:
        drop = max(0.0, min(MAX_DROP_CAP, drop))
    return rs, rm, alpha, drop


def leg_extension_ratio(hip, ankle, upper_len, lower_len):
    """Return ``||ankle - hip|| / (upper_len + lower_len)`` (1.0 = straight leg)."""
    total = max(float(upper_len) + float(lower_len), 1e-9)
    return _norm(_sub(ankle, hip)) / total


def knee_bend_angle_rad(distance, upper_len, lower_len):
    """Interior knee flexion angle in radians away from straight (0 = straight, pi = folded)."""
    l1 = max(float(upper_len), 1e-9)
    l2 = max(float(lower_len), 1e-9)
    d = max(0.0, float(distance))
    if d >= l1 + l2:
        return 0.0
    if d <= abs(l1 - l2):
        return math.pi
    cos_interior = (l1 * l1 + l2 * l2 - d * d) / (2.0 * l1 * l2)
    cos_interior = max(-1.0, min(1.0, cos_interior))
    return math.pi - math.acos(cos_interior)


def knee_bend_angle_from_joints_rad(hip, knee, ankle):
    """Actual evaluated knee flexion angle in radians (0 = straight, pi = folded)."""
    thigh = _sub(knee, hip)
    shin = _sub(ankle, knee)
    n1 = _norm(thigh)
    n2 = _norm(shin)
    if n1 <= 1e-9 or n2 <= 1e-9:
        return 0.0
    cos_flex = max(-1.0, min(1.0, _dot(thigh, shin) / (n1 * n2)))
    return math.acos(cos_flex)


def soft_target_ratio(raw_ratio, soft_ratio=DEFAULT_SOFT_RATIO, max_ratio=DEFAULT_MAX_RATIO, strength=1.0):
    """C1-continuous Soft-IK extension compression curve."""
    r = float(raw_ratio)
    if not math.isfinite(r):
        raise ValueError("raw_ratio must be finite")
    rs = max(MIN_SOFT_RATIO, min(MAX_SOFT_RATIO, float(soft_ratio)))
    rm = max(rs + 1e-4, min(MAX_MAX_RATIO, float(max_ratio)))
    alpha = max(0.0, min(1.0, float(strength)))
    if r <= rs or alpha <= 0.0:
        return r
    band = rm - rs
    compressed = rs + band * (1.0 - math.exp(-(r - rs) / band))
    return r + alpha * (compressed - r)


def boundary_pin_envelope(count, fps=30.0, pin_start=True, pin_end=True):
    """C2 quintic ramp in ``[0.0, 1.0]`` tapering smoothly to ``0.0`` at pinned ends."""
    n = int(count)
    if n <= 0:
        return []
    if not pin_start and not pin_end:
        return [1.0] * n
    if n == 1:
        return [0.0]
    if n == 2:
        return [0.0 if pin_start else 1.0, 0.0 if pin_end else 1.0]
    rate = max(float(fps) if fps else 30.0, 1.0)
    ramp = max(4, min(14, int(round(PIN_RAMP_SECONDS * rate))))
    ramp = min(ramp, max(1, (n - 1) // 2)) if (pin_start and pin_end) else min(ramp, n - 1)
    env = [1.0] * n
    if pin_start:
        env[0] = 0.0
        for i in range(1, min(ramp, n)):
            env[i] = min(env[i], _smootherstep(i / float(ramp)))
    if pin_end:
        env[-1] = 0.0
        for d in range(1, min(ramp, n)):
            idx = n - 1 - d
            env[idx] = min(env[idx], _smootherstep(d / float(ramp)))
    return env


def detect_knee_pops(
    leg_tracks,
    fps=30.0,
    ext_threshold=0.985,
    hyper_threshold=0.995,
    snap_deg_threshold=2.5,
    max_frame_list=MAX_DIAGNOSTIC_FRAMES,
):
    """Measure leg hyperextension, FPS-normalized knee pops, and bend-plane flips across frames."""
    rate = max(float(fps) if fps else 30.0, 1.0)
    fps_scale = rate / 30.0
    per_leg = {}
    hyper_frames, near_frames, pop_frames, flip_frames = set(), set(), set(), set()
    max_target_ext = max_eval_ext = max_snap_deg = max_near_snap_deg = max_vel_deg_s = 0.0
    worst_ext_frame = worst_snap_frame = None

    for track in leg_tracks:
        name = str(track.get("name", "Leg"))
        hips = track["hips"]
        eval_ankles = track["ankles"]
        target_ankles = track.get("target_ankles")
        if target_ankles is None:
            target_ankles = eval_ankles
        knees = track.get("knees")
        upper_lens = track.get("upper_lens")
        lower_lens = track.get("lower_lens")
        frame_numbers = track.get("frame_numbers")
        l1_base = max(float(track["upper_len"]), 1e-9)
        l2_base = max(float(track["lower_len"]), 1e-9)
        n = min(len(hips), len(eval_ankles), len(target_ankles))

        target_ratios, eval_ratios, bends_deg, bend_normals = [], [], [], []
        fnums = [
            int(frame_numbers[i]) if (frame_numbers is not None and i < len(frame_numbers)) else i
            for i in range(n)
        ]

        for i in range(n):
            h_i, ea_i, ta_i = hips[i], eval_ankles[i], target_ankles[i]
            if not (_is_finite_vec3(h_i) and _is_finite_vec3(ea_i) and _is_finite_vec3(ta_i)):
                raise ValueError(f"Non-finite joint coordinates detected on {name} at frame {fnums[i]}")
            l1 = max(float(upper_lens[i]), 1e-9) if (upper_lens is not None and i < len(upper_lens)) else l1_base
            l2 = max(float(lower_lens[i]), 1e-9) if (lower_lens is not None and i < len(lower_lens)) else l2_base
            total = l1 + l2
            d_target = _norm(_sub(ta_i, h_i))
            d_eval = _norm(_sub(ea_i, h_i))
            target_ratios.append(d_target / total)
            eval_ratios.append(d_eval / total)

            if knees is not None and i < len(knees):
                k_i = knees[i]
                if not _is_finite_vec3(k_i):
                    raise ValueError(f"Non-finite knee coordinates detected on {name} at frame {fnums[i]}")
                deg = math.degrees(knee_bend_angle_from_joints_rad(h_i, k_i, ea_i))
                n_vec = _cross(_sub(k_i, h_i), _sub(ea_i, k_i))
                n_len = _norm(n_vec)
                bend_normals.append(_mul(n_vec, 1.0 / n_len) if (deg >= 2.5 and n_len > 1e-9) else None)
            else:
                deg = math.degrees(knee_bend_angle_rad(d_eval, l1, l2))
                bend_normals.append(None)
            bends_deg.append(deg)

        leg_max_target = leg_max_eval = 0.0
        leg_worst_ext_f = None
        for i in range(n):
            rt, re_v = target_ratios[i], eval_ratios[i]
            if rt > leg_max_target:
                leg_max_target, leg_worst_ext_f = rt, fnums[i]
            if re_v > leg_max_eval:
                leg_max_eval = re_v

        leg_hyper = [fnums[i] for i, r in enumerate(target_ratios) if r >= hyper_threshold]
        leg_near = [fnums[i] for i, r in enumerate(target_ratios) if r >= ext_threshold]
        leg_pops, leg_flips = [], []
        leg_max_snap = leg_max_near_snap = leg_max_vel = 0.0
        leg_worst_snap_f = None

        prev_norm = None
        for i in range(n):
            cur_norm = bend_normals[i]
            if cur_norm is not None:
                if prev_norm is not None and _dot(prev_norm, cur_norm) < -0.25:
                    leg_flips.append(fnums[i])
                prev_norm = cur_norm

        for i in range(1, n):
            vel = abs(bends_deg[i] - bends_deg[i - 1]) * rate
            if max(target_ratios[i - 1], target_ratios[i]) >= ext_threshold or min(bends_deg[i - 1], bends_deg[i]) <= 15.0:
                if vel > leg_max_vel:
                    leg_max_vel = vel

        for i in range(1, n - 1):
            snap = abs(bends_deg[i + 1] - 2.0 * bends_deg[i] + bends_deg[i - 1]) * fps_scale
            if snap > leg_max_snap:
                leg_max_snap, leg_worst_snap_f = snap, fnums[i]
            near_straight = (
                max(target_ratios[i - 1], target_ratios[i], target_ratios[i + 1]) >= ext_threshold
                or min(bends_deg[i - 1], bends_deg[i], bends_deg[i + 1]) <= 15.0
            )
            if near_straight:
                leg_max_near_snap = max(leg_max_near_snap, snap)
                if snap >= snap_deg_threshold:
                    leg_pops.append(fnums[i])

        if leg_max_target > max_target_ext:
            max_target_ext, worst_ext_frame = leg_max_target, leg_worst_ext_f
        max_eval_ext = max(max_eval_ext, leg_max_eval)
        if leg_max_snap > max_snap_deg:
            max_snap_deg, worst_snap_frame = leg_max_snap, leg_worst_snap_f
        max_near_snap_deg = max(max_near_snap_deg, leg_max_near_snap)
        max_vel_deg_s = max(max_vel_deg_s, leg_max_vel)
        hyper_frames.update(leg_hyper)
        near_frames.update(leg_near)
        pop_frames.update(leg_pops)
        flip_frames.update(leg_flips)
        per_leg[name] = {
            "max_extension_ratio": round(leg_max_target, 5),
            "max_target_extension_ratio": round(leg_max_target, 5),
            "max_evaluated_extension_ratio": round(leg_max_eval, 5),
            "hyperextended_frames": len(leg_hyper),
            "near_straight_frames": len(leg_near),
            "pop_frames": len(leg_pops),
            "flip_frames": len(leg_flips),
            "max_knee_snap_deg": round(leg_max_snap, 3),
            "max_near_straight_snap_deg": round(leg_max_near_snap, 3),
            "max_knee_vel_deg_s": round(leg_max_vel, 2),
            "worst_extension_frame": leg_worst_ext_f,
            "worst_snap_frame": leg_worst_snap_f,
        }

    pop_sorted, hyper_sorted, flip_sorted = sorted(pop_frames), sorted(hyper_frames), sorted(flip_frames)
    cap = max(1, int(max_frame_list))
    return {
        "max_extension_ratio": round(max_target_ext, 5),
        "max_target_extension_ratio": round(max_target_ext, 5),
        "max_evaluated_extension_ratio": round(max_eval_ext, 5),
        "hyperextended_frames": len(hyper_sorted),
        "near_straight_frames": len(near_frames),
        "pop_frames": len(pop_sorted),
        "flip_frames": len(flip_sorted),
        "max_knee_snap_deg": round(max_snap_deg, 3),
        "max_near_straight_snap_deg": round(max_near_snap_deg, 3),
        "max_knee_vel_deg_s": round(max_vel_deg_s, 2),
        "worst_extension_frame": worst_ext_frame,
        "worst_snap_frame": worst_snap_frame,
        "pop_frame_numbers": pop_sorted[:cap],
        "hyperextended_frame_numbers": hyper_sorted[:cap],
        "flip_frame_numbers": flip_sorted[:cap],
        "per_leg": per_leg,
    }
