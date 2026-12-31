# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 96 Hz+ camera motion critic, framing/CoC audit & verified bisection auto-fixer."""

from __future__ import annotations

import copy
import math
import numpy as np

from .solver import compile_weighted_shot, direction_to_yaw_pitch
from .spec import LENS_KITS, SUPPORT_PROFILES, validate_lens_against_kit

MIN_AUDIT_HZ = 96.0
JOLT_WINDOW_S = 1.0 / 24.0
COC_SOFT_PER_MILLE = 4.0  # CoC > 4.0 thousandths of gate width flags frame.soft
MAX_REPORT_FINDINGS = 200


# ---------------------------------------------------------------------------
# Trace resampling & Euler -> camera basis helpers (Blender Z-up)
# ---------------------------------------------------------------------------
def euler_xyz_to_basis(eulers_xyz):
    """Map Blender Z-up camera Euler XYZ ``(N, 3)`` -> ``(right, up, forward)`` unit vectors."""
    e = np.asarray(eulers_xyz, dtype=np.float64)
    cx, sx = np.cos(e[:, 0]), np.sin(e[:, 0])
    cy, sy = np.cos(e[:, 1]), np.sin(e[:, 1])
    cz, sz = np.cos(e[:, 2]), np.sin(e[:, 2])

    # R = Rz(c) @ Ry(b) @ Rx(a)
    # Column 0 (right +X), Column 1 (up +Y), Column 2 (back +Z -> forward = -Col 2)
    rx = cz * cy
    ry = sz * cy
    rz = -sy

    ux = cz * sy * sx - sz * cx
    uy = sz * sy * sx + cz * cx
    uz = cy * sx

    bx = cz * sy * cx + sz * sx
    by = sz * sy * cx - cz * sx
    bz = cy * cx

    right = np.stack([rx, ry, rz], axis=-1)
    up = np.stack([ux, uy, uz], axis=-1)
    fwd = np.stack([-bx, -by, -bz], axis=-1)
    return right, up, fwd


def resample_trace_96hz(trace, *, min_hz=MIN_AUDIT_HZ):
    """Ensure any camera trace dict is sampled at ``>= min_hz`` (handles frame-rate Blender cameras)."""
    t = np.asarray(trace["t"], dtype=np.float64)
    if len(t) < 2:
        return dict(trace)
    dur = float(t[-1] - t[0])
    if dur <= 1e-6:
        return dict(trace)
    cur_hz = (len(t) - 1) / dur
    if cur_hz >= float(min_hz) - 1e-3:
        out = dict(trace)
        if "yaw_rad" not in out or "pitch_rad" not in out:
            _r, _u, fwd = euler_xyz_to_basis(out["eulers_xyz"])
            yaw, pitch = direction_to_yaw_pitch(fwd)
            out["yaw_rad"] = yaw
            out["pitch_rad"] = pitch
        return out

    per = max(1, int(math.ceil(float(min_hz) / max(1.0, cur_hz))))
    n_new = (len(t) - 1) * per + 1
    t_new = np.linspace(t[0], t[-1], n_new, dtype=np.float64)

    def _interp_nd(arr):
        a = np.asarray(arr, dtype=np.float64)
        if a.ndim == 1:
            return np.interp(t_new, t, a)
        return np.stack([np.interp(t_new, t, a[:, k]) for k in range(a.shape[1])], axis=-1)

    eul_raw = np.asarray(trace["eulers_xyz"], dtype=np.float64)
    eul_unwrapped = np.unwrap(eul_raw, axis=0)
    eul_new = _interp_nd(eul_unwrapped)
    _r, _u, fwd = euler_xyz_to_basis(eul_new)
    yaw_new, pitch_new = direction_to_yaw_pitch(fwd)

    out = {
        "t": t_new,
        "positions": _interp_nd(trace["positions"]),
        "eulers_xyz": eul_new,
        "yaw_rad": yaw_new,
        "pitch_rad": pitch_new,
        "focals_mm": _interp_nd(trace.get("focals_mm", np.full(len(t), 35.0))),
        "focus_m": _interp_nd(trace.get("focus_m", np.full(len(t), 5.0))),
    }
    if "roll_rad" in trace:
        out["roll_rad"] = _interp_nd(trace["roll_rad"])
    return out


def _median_filter_1d(arr, k=7):
    a = np.asarray(arr, dtype=np.float64)
    n = len(a)
    if n < k:
        return a.copy()
    half = k // 2
    padded = np.pad(a, half, mode="edge")
    # Vectorized sliding window median
    win = np.lib.stride_tricks.sliding_window_view(padded, k)
    return np.median(win, axis=-1)


def _in_any_span(t_val, spans, margin=0.0):
    for a, b in spans or ():
        if (float(a) - margin) <= float(t_val) <= (float(b) + margin):
            return True
    return False


def _support_for_time(t_val, default_support, legs):
    if not legs:
        return default_support
    for lg in legs:
        if float(lg["t_start"]) - 1e-6 <= float(t_val) <= float(lg["t_end"]) + 1e-6:
            return str(lg["support"]).upper()
    return default_support


def _limits_at_time(t_val, default_support, legs):
    """Return active physical limits, using ``widest(before, mine)`` during handoff blends."""
    if not legs or len(legs) == 1:
        return SUPPORT_PROFILES[default_support]["limits"]
    active = []
    for li, lg in enumerate(legs):
        t0, t1 = float(lg["t_start"]), float(lg["t_end"])
        over = float(lg.get("over_s", 0.5)) if li > 0 else 0.0
        over_n = float(legs[li + 1].get("over_s", 0.5)) if li + 1 < len(legs) else 0.0
        if (t0 - 0.5 * over - 1e-4) <= t_val <= (t1 + 0.5 * over_n + 1e-4):
            active.append(SUPPORT_PROFILES[str(lg["support"]).upper()]["limits"])
    if not active:
        return SUPPORT_PROFILES[default_support]["limits"]
    if len(active) == 1:
        return active[0]
    keys = active[0].keys()
    return {k: max(float(a[k]) for a in active) for k in keys}


def _add_finding(bucket, code, severity, t_s, detail, *, metric=None, limit=None, region="MOVE", extra=None, lower_is_worse=False):
    if len(bucket) >= MAX_REPORT_FINDINGS:
        return
    # Deduplicate same code within 0.25 s window, keeping worst exceedance & refreshing full metadata
    for prev in reversed(bucket[-12:]):
        if prev["code"] == code and abs(float(prev["at_s"]) - float(t_s)) < 0.25:
            if metric is not None and prev.get("metric") is not None:
                worse = (float(metric) < float(prev["metric"])) if lower_is_worse else (float(metric) > float(prev["metric"]))
                if worse:
                    prev["at_s"] = round(float(t_s), 4)
                    prev["metric"] = round(float(metric), 4)
                    prev["detail"] = detail
                    if extra:
                        prev.update(extra)
            return
    item = {
        "code": code,
        "severity": severity,
        "at_s": round(float(t_s), 4),
        "region": region,
        "detail": detail,
    }
    if metric is not None:
        item["metric"] = round(float(metric), 4)
    if limit is not None:
        item["limit"] = round(float(limit), 4)
    if extra:
        item.update(extra)
    bucket.append(item)


# ---------------------------------------------------------------------------
# 96 Hz+ Full Camera Critic
# ---------------------------------------------------------------------------
def audit_camera_trace(
    trace,
    *,
    support="SHOULDER",
    legs=None,
    plan_trace=None,
    hold_spans=None,
    whip_events=None,
    lens_kit=None,
    fstop=2.8,
    gate_width_mm=36.0,
    aspect_ratio=16.0 / 9.0,
    keep_trajectories=None,
    collision_fn=None,
    clearance_radius_m=0.22,
    arm_pivot=None,
    fps=24.0,
):
    """Run the 96 Hz+ FAULT + LOOK cinematography audit on any camera trace.

    Works identically on BloodGrip-compiled shots, manual Blender F-Curves, Phone VCam bakes,
    or imported cameras. ``collision_fn(p0, p1, radius_m)`` may return ``None`` (clear) or a
    dict ``{"hit_object": str, "distance_m": float, "point": [x,y,z]}``.
    """
    sup = str(support or "SHOULDER").upper()
    if sup not in SUPPORT_PROFILES:
        sup = "SHOULDER"

    tr = resample_trace_96hz(trace)
    t = np.asarray(tr["t"], dtype=np.float64)
    pos = np.asarray(tr["positions"], dtype=np.float64)
    eul = np.asarray(tr["eulers_xyz"], dtype=np.float64)
    focals = np.asarray(tr.get("focals_mm", np.full(len(t), 35.0)), dtype=np.float64)
    focus = np.asarray(tr.get("focus_m", np.full(len(t), 5.0)), dtype=np.float64)

    n = len(t)
    if n < 3:
        return {
            "passed": True,
            "fault_count": 0,
            "look_count": 0,
            "faults": [],
            "looks": [],
            "summary": {"samples": n, "audit_hz": 0.0},
            "report_text": "Camera trace too short (<3 samples) to audit.",
        }

    dt = float(t[1] - t[0])
    rate = 1.0 / max(1e-9, dt)
    whip_spans = [(float(w["at_s"]), float(w["at_s"]) + float(w.get("duration_s", 0.35)) + float(w.get("settle_s", 0.5))) for w in (whip_events or ())]
    hold_spans = list(hold_spans or ())

    # Kinematic derivatives: raw velocity for instant kick detection, 1/24 s macro stride for accel/corner/jolt
    dp = np.diff(pos, axis=0)
    vel = dp / dt
    speed = np.linalg.norm(vel, axis=-1)

    j_stride = max(1, int(round(JOLT_WINDOW_S * rate)))
    if len(vel) > j_stride:
        acc_vec = (vel[j_stride:] - vel[:-j_stride]) / (j_stride * dt)
    else:
        acc_vec = np.diff(vel, axis=0) / dt
    accel = np.linalg.norm(acc_vec, axis=-1)

    # Cornering lateral G-force: 2 * v_common * sin(bend / 2) * macro_rate
    if len(vel) > j_stride:
        v0 = vel[:-j_stride]
        v1 = vel[j_stride:]
        macro_rate = rate / float(j_stride)
    else:
        v0 = vel[:-1]
        v1 = vel[1:]
        macro_rate = rate
    s0 = np.linalg.norm(v0, axis=-1)
    s1 = np.linalg.norm(v1, axis=-1)
    v_common = np.minimum(s0, s1)
    denom = np.maximum(1e-9, s0 * s1)
    cos_b = np.clip(np.sum(v0 * v1, axis=-1) / denom, -1.0, 1.0)
    bend = np.arccos(cos_b)
    corner = np.where(v_common > 0.05, 2.0 * v_common * np.sin(0.5 * bend) * macro_rate, 0.0)

    # Jolt (jerk) averaged over 1/24 s stride to reject high-frequency micro-tremor/rumble noise
    if len(acc_vec) > j_stride:
        jolt_vec = (acc_vec[j_stride:] - acc_vec[:-j_stride]) / (j_stride * dt)
        jolt = np.linalg.norm(jolt_vec, axis=-1)
    else:
        jolt = np.zeros(max(1, len(acc_vec)), dtype=np.float64)

    # Angular kinematics from camera forward vector (handles roll-free pan/tilt accurately)
    right, up, fwd = euler_xyz_to_basis(eul)
    yaw, pitch = direction_to_yaw_pitch(fwd)
    # Exact geodesic angular step between consecutive view frames
    dot_f = np.clip(np.sum(fwd[:-1] * fwd[1:], axis=-1), -1.0, 1.0)
    ang_step_deg = np.degrees(np.arccos(dot_f))
    turn_speed = ang_step_deg * rate
    if len(turn_speed) > j_stride:
        turn_accel = np.abs(turn_speed[j_stride:] - turn_speed[:-j_stride]) / (j_stride * dt)
    else:
        turn_accel = np.abs(np.diff(turn_speed)) * rate
    if len(turn_accel) > j_stride:
        turn_jolt = np.abs(turn_accel[j_stride:] - turn_accel[:-j_stride]) / (j_stride * dt)
    else:
        turn_jolt = np.zeros(max(1, len(turn_accel)), dtype=np.float64)

    faults = []
    looks = []

    # 1. Kinematic FAULT checks against active support limits
    for i in range(len(speed)):
        ti = float(t[i])
        lim = _limits_at_time(ti, sup, legs)
        if speed[i] > lim["travel_speed"] * 1.02:
            _add_finding(
                faults, "travel.speed", "FAULT", ti,
                f"Travel speed {speed[i]:.2f} m/s exceeds {sup} limit {lim['travel_speed']:.2f} m/s",
                metric=speed[i], limit=lim["travel_speed"], region="MOVE",
            )
    for i in range(len(vel) - 1):
        ti = float(t[i + 1])
        lim = _limits_at_time(ti, sup, legs)
        # 1-step teleport kick detection (vel jump > 4.5*accel*dt + 0.25 m/s)
        dv = float(np.linalg.norm(vel[i + 1] - vel[i]))
        kick_thr = max(0.35, lim["travel_accel"] * dt * 4.5 + 0.25)
        if dv > kick_thr:
            _add_finding(
                faults, "travel.kick", "FAULT", ti,
                f"Single-step velocity jump {dv:.2f} m/s (possible keyframe pop)",
                metric=dv, limit=kick_thr, region="MOVE",
            )
    for i in range(len(accel)):
        ti = float(t[min(n - 1, i + j_stride)])
        lim = _limits_at_time(ti, sup, legs)
        if accel[i] > lim["travel_accel"] * 1.05:
            _add_finding(
                faults, "travel.acceleration", "FAULT", ti,
                f"Travel acceleration {accel[i]:.2f} m/s^2 exceeds limit {lim['travel_accel']:.2f} m/s^2",
                metric=accel[i], limit=lim["travel_accel"], region="MOVE",
            )
        if corner[i] > lim["corner"] * 1.05:
            _add_finding(
                faults, "travel.corner", "FAULT", ti,
                f"Lateral cornering {corner[i]:.2f} m/s^2 exceeds limit {lim['corner']:.2f} m/s^2",
                metric=corner[i], limit=lim["corner"], region="MOVE",
            )
    for i in range(len(jolt)):
        ti = float(t[min(n - 1, i + j_stride)])
        lim = _limits_at_time(ti, sup, legs)
        if jolt[i] > lim["travel_jolt"] * 1.08:
            _add_finding(
                faults, "travel.jolt", "FAULT", ti,
                f"Travel jerk {jolt[i]:.1f} m/s^3 exceeds limit {lim['travel_jolt']:.1f} m/s^3",
                metric=jolt[i], limit=lim["travel_jolt"], region="MOVE",
            )

    for i in range(len(turn_speed)):
        ti = float(t[i])
        lim = _limits_at_time(ti, sup, legs)
        in_whip = _in_any_span(ti, whip_spans, margin=0.05)
        sp_lim = lim["whip_speed"] if in_whip else lim["turn_speed"]
        reg = "WHIP" if in_whip else "MOVE"
        if turn_speed[i] > sp_lim * 1.05:
            _add_finding(
                faults, "turn.speed", "FAULT", ti,
                f"Turn speed {turn_speed[i]:.1f} deg/s exceeds limit {sp_lim:.1f} deg/s",
                metric=turn_speed[i], limit=sp_lim, region=reg,
            )
    for i in range(len(turn_accel)):
        ti = float(t[i + 1])
        lim = _limits_at_time(ti, sup, legs)
        in_whip = _in_any_span(ti, whip_spans, margin=0.05)
        ac_lim = lim["whip_accel"] if in_whip else lim["turn_accel"]
        reg = "WHIP" if in_whip else "MOVE"
        if turn_accel[i] > ac_lim * 1.08:
            _add_finding(
                faults, "turn.acceleration", "FAULT", ti,
                f"Turn acceleration {turn_accel[i]:.1f} deg/s^2 exceeds limit {ac_lim:.1f} deg/s^2",
                metric=turn_accel[i], limit=ac_lim, region=reg,
            )
    for i in range(len(turn_jolt)):
        ti = float(t[min(n - 1, i + j_stride)])
        lim = _limits_at_time(ti, sup, legs)
        in_whip = _in_any_span(ti, whip_spans, margin=0.05)
        jl_lim = lim["whip_jolt"] if in_whip else lim["turn_jolt"]
        reg = "WHIP" if in_whip else "MOVE"
        if turn_jolt[i] > jl_lim * 1.15:
            _add_finding(
                faults, "turn.jolt", "FAULT", ti,
                f"Turn jerk {turn_jolt[i]:.0f} deg/s^3 exceeds limit {jl_lim:.0f} deg/s^3",
                metric=turn_jolt[i], limit=jl_lim, region=reg,
            )

    # Shake pushing a clean plan over 1.5x limits
    if plan_trace is not None and len(plan_trace.get("positions", ())) == n:
        p_plan = np.asarray(plan_trace["positions"], dtype=np.float64)
        p_vel = np.linalg.norm(np.diff(p_plan, axis=0) / dt, axis=-1)
        for i in range(len(speed)):
            ti = float(t[i])
            lim = _limits_at_time(ti, sup, legs)
            if p_vel[i] <= lim["travel_speed"] and speed[i] > lim["travel_speed"] * 1.5:
                _add_finding(
                    faults, "shake.travel", "FAULT", ti,
                    f"Operator shake pushed travel speed {speed[i]:.2f} m/s over 1.5x limit",
                    metric=speed[i], limit=lim["travel_speed"] * 1.5, region="SETTLE",
                )

    # 2. Swept Obstacle Clearance (set.touch — uses native Blender BVHTree in live ops)
    min_clearance = None
    if callable(collision_fn):
        # Stride ~24-48 Hz swept segments (exact ray + sphere proximity on each span)
        c_step = max(1, int(round(rate / 30.0)))
        for i in range(0, n - 1, c_step):
            j = min(n - 1, i + c_step)
            hit = collision_fn(pos[i], pos[j], float(clearance_radius_m))
            if hit is not None:
                dist_h = float(hit.get("distance_m", 0.0))
                if min_clearance is None or dist_h < min_clearance:
                    min_clearance = dist_h
                if dist_h < float(clearance_radius_m):
                    obj_name = str(hit.get("hit_object") or "SceneGeometry")
                    _add_finding(
                        faults, "set.touch", "FAULT", float(t[i]),
                        f"Camera passes within {dist_h:.3f} m of {obj_name!r} (clearance {clearance_radius_m:.2f} m)",
                        metric=dist_h, limit=float(clearance_radius_m), region="COLLISION",
                        extra={"hit_object": obj_name}, lower_is_worse=True,
                    )

    # 3. Cinematography LOOK warnings (kink, lurch, dip, counterpan, straight-after-curve, optics)
    med_speed = _median_filter_1d(speed, k=9)
    med_turn = _median_filter_1d(turn_speed, k=9)
    peak_sp = float(np.max(med_speed)) if len(med_speed) else 0.0

    # Travel kink (sharp direction bend while moving)
    for i in range(len(bend)):
        if v_common[i] > 0.35 and math.degrees(float(bend[i])) > 18.0:
            _add_finding(
                looks, "travel.kink", "LOOK", float(t[i + 1]),
                f"Sharp {math.degrees(float(bend[i])):.1f} deg direction kink while moving at {v_common[i]:.2f} m/s",
                metric=math.degrees(float(bend[i])), limit=18.0,
            )

    # Travel lurch (sudden speed surge vs local median neighborhood)
    if len(med_speed) > 16 and peak_sp > 0.4:
        win_w = max(4, int(round(0.25 * rate)))
        for i in range(win_w, len(med_speed) - win_w):
            loc_base = 0.5 * (med_speed[i - win_w] + med_speed[i + win_w])
            if loc_base > 0.2 and med_speed[i] > max(loc_base * 2.1, loc_base + 1.2):
                _add_finding(
                    looks, "travel.lurch", "LOOK", float(t[i]),
                    f"Sudden travel speed lurch ({med_speed[i]:.2f} vs local {loc_base:.2f} m/s)",
                    metric=med_speed[i], limit=loc_base * 2.1,
                )

    # Unintended mid-move dip (slowing near stop outside declared holds)
    if peak_sp > 0.6 and len(med_speed) > 20:
        margin_idx = max(4, int(round(0.35 * rate)))
        for i in range(margin_idx, len(med_speed) - margin_idx):
            ti = float(t[i])
            if _in_any_span(ti, hold_spans, margin=0.35):
                continue
            left_hi = float(np.max(med_speed[max(0, i - margin_idx) : i]))
            right_hi = float(np.max(med_speed[i + 1 : min(len(med_speed), i + margin_idx)]))
            if left_hi > 0.5 and right_hi > 0.5 and med_speed[i] < 0.08 * min(left_hi, right_hi):
                _add_finding(
                    looks, "travel.dip", "LOOK", ti,
                    f"Unintended mid-move stall ({med_speed[i]:.2f} m/s between {left_hi:.2f} and {right_hi:.2f} m/s)",
                    metric=med_speed[i],
                )

    # Counter-pan (turn.takes_back) outside declared whips
    yaw_vel_deg = np.degrees(np.diff(yaw)) * rate
    med_yaw_v = _median_filter_1d(yaw_vel_deg, k=11)
    if len(med_yaw_v) > 24:
        sign_change = np.nonzero((med_yaw_v[:-1] * med_yaw_v[1:]) < -25.0)[0]
        for idx in sign_change:
            ti = float(t[idx + 1])
            if not _in_any_span(ti, whip_spans, margin=0.2):
                _add_finding(
                    looks, "turn.takes_back", "LOOK", ti,
                    f"Camera pan reverses abruptly ({med_yaw_v[idx]:+.1f} -> {med_yaw_v[idx + 1]:+.1f} deg/s)",
                    metric=abs(med_yaw_v[idx] - med_yaw_v[idx + 1]),
                )

    # Long straight segment (>= 1.75 s and >= 0.9 m) immediately after curved motion
    if len(bend) > int(2.0 * rate):
        was_curved = False
        straight_start = None
        for i in range(len(bend)):
            curv_deg_s = math.degrees(float(bend[i])) * rate
            if v_common[i] > 0.25 and curv_deg_s > 6.0:
                was_curved = True
                straight_start = None
            elif was_curved and v_common[i] > 0.35 and curv_deg_s < 0.8:
                if straight_start is None:
                    straight_start = i
                else:
                    span_s = float(t[i] - t[straight_start])
                    span_m = float(np.linalg.norm(pos[i] - pos[straight_start]))
                    if span_s >= 1.75 and span_m >= 0.9:
                        _add_finding(
                            looks, "path.straight", "LOOK", float(t[straight_start]),
                            f"Long straight run ({span_s:.2f} s, {span_m:.2f} m) follows curved motion",
                            metric=span_s, limit=1.75,
                        )
                        was_curved = False
                        straight_start = None
            else:
                straight_start = None

    # Whip cut off before finishing settle window
    dur_total = float(t[-1] - t[0])
    for wh in whip_events or ():
        if str(wh.get("kind", "WHIP")).upper() == "WHIP":
            end_w = float(wh["at_s"]) + float(wh.get("duration_s", 0.35)) + float(wh.get("settle_s", 0.5))
            if end_w > dur_total + 0.05:
                _add_finding(
                    looks, "whip.cut", "LOOK", float(wh["at_s"]),
                    f"Whip pan settle ends at {end_w:.2f} s past shot end ({dur_total:.2f} s)",
                    metric=end_w, limit=dur_total, region="SETTLE",
                )

    # Spherical arm large swing warning (> 90 deg)
    if arm_pivot is not None:
        piv = np.asarray(arm_pivot, dtype=np.float64)
        rel = pos - piv[None, :]
        az = np.unwrap(np.arctan2(rel[:, 1], rel[:, 0]))
        swing_deg = math.degrees(float(np.max(az) - np.min(az)))
        if swing_deg > 90.0:
            _add_finding(
                looks, "arm.swing", "LOOK", float(t[n // 2]),
                f"Arm/orbit swings {swing_deg:.1f} deg (> 90 deg) in one move",
                metric=swing_deg, limit=90.0,
            )

    # Pan Stutter Check: camera-local horizontal angular pan rate scaled to output fps (ASC 7 s rule at 24 fps)
    eff_gw = float(LENS_KITS[str(lens_kit).upper()]["gate_width_mm"]) if (lens_kit and str(lens_kit).upper() in LENS_KITS) else float(gate_width_mm)
    hfov_deg = np.degrees(2.0 * np.arctan(eff_gw / (2.0 * np.maximum(1.0, focals))))
    out_fps = max(12.0, float(fps))
    pan_cross_limit_s = 7.0 * (24.0 / out_fps)
    stutter_lo = hfov_deg / pan_cross_limit_s
    # Camera-local horizontal pan speed = |dot(dfwd/dt, right)| (handles pitched-up cameras without cos(pitch) error!)
    dfwd_dt = np.gradient(fwd, dt, axis=0)
    pan_dps = np.abs(np.degrees(np.sum(dfwd_dt * right, axis=-1)))
    in_whip_arr = np.array([_in_any_span(float(tv), whip_spans, margin=0.12) for tv in t], dtype=bool)
    stutter_mask = (~in_whip_arr) & (pan_dps > stutter_lo) & (pan_dps < 85.0)
    min_stutter_samples = max(2, int(round(0.35 * rate)))
    run_s = 0
    for i in range(n):
        if stutter_mask[i]:
            run_s += 1
        else:
            if run_s >= min_stutter_samples:
                mid_i = i - run_s // 2
                cross_s = float(hfov_deg[mid_i]) / max(1e-3, float(pan_dps[mid_i]))
                _add_finding(
                    looks, "pan.stutter", "LOOK", float(t[mid_i]),
                    f"Sustained horizontal pan at {pan_dps[mid_i]:.1f} deg/s crosses frame in {cross_s:.1f} s (< {pan_cross_limit_s:.1f} s {out_fps:g} fps judder limit)",
                    metric=float(pan_dps[mid_i]), limit=float(stutter_lo[mid_i]),
                )
            run_s = 0
    if run_s >= min_stutter_samples:
        mid_i = n - 1 - run_s // 2
        cross_s = float(hfov_deg[mid_i]) / max(1e-3, float(pan_dps[mid_i]))
        _add_finding(
            looks, "pan.stutter", "LOOK", float(t[mid_i]),
            f"Sustained horizontal pan at {pan_dps[mid_i]:.1f} deg/s crosses frame in {cross_s:.1f} s (< {pan_cross_limit_s:.1f} s {out_fps:g} fps judder limit)",
            metric=float(pan_dps[mid_i]), limit=float(stutter_lo[mid_i]),
        )

    # Optical jump checks (lens.jump / focus.jump) & cinema lens kit compliance
    dfocal = np.abs(np.diff(focals))
    dfocus = np.abs(np.diff(focus))
    med_dfoc = max(0.05, float(np.median(dfocal)) * 6.0)
    med_dfus = max(0.05, float(np.median(dfocus)) * 6.0)
    for i in range(len(dfocal)):
        if dfocal[i] > max(1.5, 4.0 * med_dfoc):
            _add_finding(looks, "lens.jump", "LOOK", float(t[i + 1]), f"Focal length jumped by {dfocal[i]:.2f} mm in one step", metric=dfocal[i])
        if dfocus[i] > max(0.5, 4.0 * med_dfus):
            _add_finding(looks, "focus.jump", "LOOK", float(t[i + 1]), f"Focus distance jumped by {dfocus[i]:.2f} m in one step", metric=dfocus[i])

    if lens_kit and str(lens_kit).upper() in LENS_KITS:
        is_zooming = float(np.max(focals) - np.min(focals)) > 0.35
        for issue in validate_lens_against_kit(lens_kit, float(np.median(focals)), fstop=fstop, is_zooming=is_zooming):
            _add_finding(looks, issue["code"], "LOOK", 0.0, issue["detail"])

    # 4. Exact 3D Frustum Framing (frame.leaves) & Optical Circle-of-Confusion (frame.soft)
    worst_coc_pm = 0.0
    if keep_trajectories:
        eff_gate_w = float(LENS_KITS[str(lens_kit).upper()]["gate_width_mm"]) if (lens_kit and str(lens_kit).upper() in LENS_KITS) else float(gate_width_mm)
        eff_gate_h = eff_gate_w / max(0.2, float(aspect_ratio))
        N_stop = max(0.5, float(fstop))
        for subj_name, subj_pts in keep_trajectories.items():
            pts_raw = np.asarray(subj_pts, dtype=np.float64)
            if pts_raw.ndim == 1:
                pts = np.repeat(pts_raw[None, :], n, axis=0)
            elif len(pts_raw) != n:
                t_s_raw = np.linspace(t[0], t[-1], len(pts_raw), dtype=np.float64)
                pts = np.stack([np.interp(t, t_s_raw, pts_raw[:, ax]) for ax in range(3)], axis=-1)
            else:
                pts = pts_raw

            rel = pts - pos
            z_cam = np.sum(rel * fwd, axis=-1)
            x_cam = np.sum(rel * right, axis=-1)
            y_cam = np.sum(rel * up, axis=-1)

            # Perspective projection into normalized device coordinates [-1, 1]
            ndc_x = (x_cam / np.maximum(1e-4, z_cam)) * (focals / max(1e-3, 0.5 * eff_gate_w))
            ndc_y = (y_cam / np.maximum(1e-4, z_cam)) * (focals / max(1e-3, 0.5 * eff_gate_h))

            # Thin-lens Circle of Confusion (mm -> thousandths of gate width)
            f_m = focals * 1e-3
            s_m = np.maximum(f_m + 1e-3, focus)
            d_m = np.maximum(0.05, z_cam)
            coc_mm = (f_m * f_m / (N_stop * np.maximum(1e-4, s_m - f_m))) * (np.abs(d_m - s_m) / d_m) * 1e3
            coc_pm = (coc_mm / max(1e-3, eff_gate_w)) * 1000.0
            worst_coc_pm = max(worst_coc_pm, float(np.max(coc_pm)))

            out_mask = (z_cam <= 0.05) | (np.abs(ndc_x) > 1.0) | (np.abs(ndc_y) > 1.0)
            if np.any(out_mask):
                first_i = int(np.nonzero(out_mask)[0][0])
                _add_finding(
                    looks, "frame.leaves", "LOOK", float(t[first_i]),
                    f"Subject {subj_name!r} leaves frame (ndc=({ndc_x[first_i]:+.2f}, {ndc_y[first_i]:+.2f}), depth={z_cam[first_i]:.2f} m)",
                    metric=max(abs(float(ndc_x[first_i])), abs(float(ndc_y[first_i]))), limit=1.0,
                    extra={"subject": subj_name},
                )
            soft_mask = (~out_mask) & (coc_pm > COC_SOFT_PER_MILLE)
            if np.any(soft_mask):
                worst_i = int(np.argmax(np.where(soft_mask, coc_pm, -1.0)))
                _add_finding(
                    looks, "frame.soft", "LOOK", float(t[worst_i]),
                    f"Subject {subj_name!r} out of focus (CoC {coc_pm[worst_i]:.2f} per-mille > {COC_SOFT_PER_MILLE:.1f}; focus={focus[worst_i]:.2f} m, depth={z_cam[worst_i]:.2f} m)",
                    metric=float(coc_pm[worst_i]), limit=COC_SOFT_PER_MILLE,
                    extra={"subject": subj_name},
                )

    summary = {
        "support": sup,
        "samples": int(n),
        "audit_hz": round(rate, 2),
        "duration_s": round(dur_total, 4),
        "peak_speed_mps": round(float(np.max(speed)) if len(speed) else 0.0, 3),
        "peak_accel_mps2": round(float(np.max(accel)) if len(accel) else 0.0, 3),
        "peak_corner_mps2": round(float(np.max(corner)) if len(corner) else 0.0, 3),
        "peak_jolt_mps3": round(float(np.max(jolt)) if len(jolt) else 0.0, 2),
        "peak_turn_dps": round(float(np.max(turn_speed)) if len(turn_speed) else 0.0, 2),
        "min_clearance_m": None if min_clearance is None else round(min_clearance, 4),
        "worst_coc_per_mille": round(worst_coc_pm, 3),
    }
    passed = len(faults) == 0
    lines = [
        f"Camera Audit ({sup}, {n} samples @ {rate:.0f} Hz): {'PASS' if passed else 'FAIL'} "
        f"({len(faults)} FAULT, {len(looks)} LOOK)",
        f"  Peaks: speed={summary['peak_speed_mps']} m/s, accel={summary['peak_accel_mps2']} m/s^2, "
        f"corner={summary['peak_corner_mps2']} m/s^2, turn={summary['peak_turn_dps']} deg/s",
    ]
    for f in faults[:8]:
        lines.append(f"  [FAULT @ {f['at_s']:.2f}s] {f['code']}: {f['detail']}")
    for lk in looks[:8]:
        lines.append(f"  [LOOK  @ {lk['at_s']:.2f}s] {lk['code']}: {lk['detail']}")

    return {
        "passed": passed,
        "fault_count": len(faults),
        "look_count": len(looks),
        "faults": faults,
        "looks": looks,
        "summary": summary,
        "report_text": "\n".join(lines),
    }


# ---------------------------------------------------------------------------
# Verified Bisection Timing Auto-Fixer (mirrors BloodGrip advice.blood)
# ---------------------------------------------------------------------------
def _stretch_shot_spec(shot_spec, scale, *, whip_scale=1.0, settle_pad_s=0.0):
    """Return a clean deep copy of ``shot_spec`` stretched by ``scale`` (rounded to 0.05 s)."""
    s = copy.deepcopy(shot_spec)
    sc = max(1.0, float(scale))
    ws = max(1.0, float(whip_scale))

    def _r05(val):
        return round(float(val) * 20.0) / 20.0

    for mk in s.get("marks") or ():
        mk["t"] = _r05(float(mk["t"]) * sc)
        if mk.get("hold_s"):
            mk["hold_s"] = _r05(float(mk["hold_s"]) * sc)
    for ps in s.get("passes") or ():
        ps["at_s"] = _r05(float(ps["at_s"]) * sc)
    for wh in s.get("whips") or ():
        wh["at_s"] = _r05(float(wh["at_s"]) * sc)
        wh["duration_s"] = _r05(max(0.05, float(wh.get("duration_s", 0.35)) * max(sc, ws)))
        if settle_pad_s > 0.0 and str(wh.get("kind", "WHIP")).upper() == "WHIP":
            wh["settle_s"] = _r05(float(wh.get("settle_s", 0.5)) + settle_pad_s)
    for pl in s.get("pulls") or ():
        pl["at_s"] = _r05(float(pl["at_s"]) * sc)
        pl["duration_s"] = _r05(max(0.05, float(pl.get("duration_s", 0.6)) * sc))
    for zm in s.get("zooms") or ():
        zm["at_s"] = _r05(float(zm["at_s"]) * sc)
        zm["duration_s"] = _r05(max(0.05, float(zm.get("duration_s", 1.0)) * sc))
    if s.get("duration_s") is not None:
        s["duration_s"] = _r05(float(s["duration_s"]) * sc + settle_pad_s)
    return s


def auto_fix_shot(
    shot_spec,
    *,
    fps=24.0,
    frame_start=1,
    max_rounds=8,
    collision_fn=None,
    clearance_radius_m=0.22,
    keep_trajectories=None,
    keep_trajectories_fn=None,
    target_trajectory=None,
    target_trajectory_fn=None,
    resolved_pull_targets=None,
    pull_targets_fn=None,
    fstop=2.8,
    aspect_ratio=16.0 / 9.0,
):
    """Bisection timing-relaxation solver preserving dynamic targets/pulls & verifying every candidate at 96 Hz."""
    def _compile_and_audit(spec_in):
        est_dur = float(spec_in.get("duration_s") or 5.0)
        if spec_in.get("duration_s") is None and spec_in.get("marks"):
            est_dur = max(1.0, max(float(m["t"]) + float(m.get("hold_s", 0.0)) for m in spec_in["marks"]))
        f_end_est = int(frame_start) + max(1, int(round(est_dur * max(1.0, float(fps)))))
        t_traj = target_trajectory_fn(frame_start, f_end_est) if callable(target_trajectory_fn) else target_trajectory
        p_targs = pull_targets_fn(spec_in, frame_start, f_end_est) if callable(pull_targets_fn) else resolved_pull_targets
        comp = compile_weighted_shot(
            spec_in, fps=fps, frame_start=frame_start,
            target_trajectory=t_traj, resolved_pull_targets=p_targs,
        )
        k_trajs = keep_trajectories_fn(comp["frame_start"], comp["frame_end"]) if callable(keep_trajectories_fn) else keep_trajectories
        aud = audit_camera_trace(
            comp["trace"],
            support=comp["support"],
            legs=comp["legs"],
            plan_trace=comp["plan_trace"],
            hold_spans=comp["hold_spans"],
            whip_events=comp["whip_events"],
            lens_kit=comp["lens_kit"],
            fstop=fstop,
            gate_width_mm=comp["gate_width_mm"],
            aspect_ratio=aspect_ratio,
            keep_trajectories=k_trajs,
            collision_fn=collision_fn,
            clearance_radius_m=clearance_radius_m,
            arm_pivot=(spec_in.get("arm") or {}).get("pivot") if isinstance(spec_in.get("arm"), dict) else None,
            fps=fps,
        )
        return comp, aud

    base_compiled, base_audit = _compile_and_audit(shot_spec)

    kinematic_faults = [f for f in base_audit["faults"] if f["region"] != "COLLISION"]
    whip_cut_looks = [lk for lk in base_audit["looks"] if lk["code"] == "whip.cut"]
    if not kinematic_faults and not whip_cut_looks:
        return {
            "fixed": False,
            "verified": base_audit["passed"],
            "reason": "ALREADY_CLEAN" if base_audit["passed"] else "NON_TIMING_FAULTS_ONLY",
            "scale_applied": 1.0,
            "before": base_audit,
            "after": base_audit,
            "fixed_spec": copy.deepcopy(shot_spec),
            "compiled": base_compiled,
            "trials": 0,
        }

    # Estimate upper bound from worst exceedance ratio
    worst_ratio = 1.0
    for f in kinematic_faults:
        m_val, lim_val = f.get("metric"), f.get("limit")
        if m_val and lim_val and float(lim_val) > 1e-6:
            r = float(m_val) / float(lim_val)
            if "acceleration" in f["code"] or "corner" in f["code"]:
                r = math.sqrt(max(1.0, r))
            elif "jolt" in f["code"]:
                r = max(1.0, r) ** (1.0 / 3.0)
            worst_ratio = max(worst_ratio, r)

    settle_pad = 0.0
    if whip_cut_looks:
        for lk in whip_cut_looks:
            if lk.get("metric") and lk.get("limit"):
                settle_pad = max(settle_pad, float(lk["metric"]) - float(lk["limit"]) + 0.1)

    lo = 1.0
    hi = max(1.25, min(12.0, worst_ratio * 1.45))
    best_spec = None
    best_compiled = None
    best_audit = None
    best_scale = 1.0
    trials = 0

    def _eval(sc):
        nonlocal trials
        trials += 1
        cand_spec = _stretch_shot_spec(shot_spec, sc, whip_scale=sc, settle_pad_s=settle_pad)
        comp, aud = _compile_and_audit(cand_spec)
        k_faults = [f for f in aud["faults"] if f["region"] != "COLLISION"]
        w_cuts = [lk for lk in aud["looks"] if lk["code"] == "whip.cut"]
        return cand_spec, comp, aud, len(k_faults) + len(w_cuts)

    # First ensure upper bracket actually clears kinematic faults (expand up to 16.0x if needed)
    for _ in range(4):
        cand_s, cand_c, cand_a, rem = _eval(hi)
        if rem == 0:
            best_spec, best_compiled, best_audit, best_scale = cand_s, cand_c, cand_a, hi
            break
        if best_audit is None or rem < len(kinematic_faults) + len(whip_cut_looks):
            best_spec, best_compiled, best_audit, best_scale = cand_s, cand_c, cand_a, hi
        hi = min(16.0, hi * 1.65)

    # Bisection search for minimal clean duration stretch
    if best_audit is not None and len([f for f in best_audit["faults"] if f["region"] != "COLLISION"]) == 0:
        for _ in range(max(1, int(max_rounds))):
            mid = 0.5 * (lo + hi)
            if (hi - lo) < 0.04:
                break
            cand_s, cand_c, cand_a, rem = _eval(mid)
            if rem == 0:
                hi = mid
                best_spec, best_compiled, best_audit, best_scale = cand_s, cand_c, cand_a, mid
            else:
                lo = mid

    improved = (
        best_audit is not None
        and (
            best_audit["fault_count"] < base_audit["fault_count"]
            or (best_audit["fault_count"] == base_audit["fault_count"] and best_audit["look_count"] < base_audit["look_count"])
        )
    )
    return {
        "fixed": bool(improved),
        "verified": bool(best_audit is not None and best_audit["passed"]),
        "reason": "VERIFIED_CLEAN" if (best_audit and best_audit["passed"]) else ("IMPROVED" if improved else "UNRESOLVED"),
        "scale_applied": round(best_scale if improved else 1.0, 3),
        "before": base_audit,
        "after": best_audit if improved else base_audit,
        "fixed_spec": best_spec if improved else copy.deepcopy(shot_spec),
        "compiled": best_compiled if improved else base_compiled,
        "trials": trials,
    }


# ---------------------------------------------------------------------------
# Multi-Shot Continuity / Cut Critic (180-deg line, 30-deg jump, eyeline, direction)
# ---------------------------------------------------------------------------

def audit_cut_continuity(shots_data):
    """Audit consecutive storyboard cuts for classic editorial continuity issues (pure NumPy).

    Each item in ``shots_data`` is a dict with:
      ``shot_id``, ``camera``, ``end_pos``, ``end_euler_xyz``, ``end_focal_mm``, ``start_pos``,
      ``start_euler_xyz``, ``start_focal_mm``, ``gate_width_mm``, and optional ``subject_end_pos``,
      ``subject_start_pos``, ``subject_end_vel``, ``subject_start_vel``, ``subject_axis_xy``.
    """
    findings = []
    pairs = []
    if not shots_data or len(shots_data) < 2:
        return {"cut_count": 0, "look_count": 0, "looks": [], "cuts": []}

    for idx in range(len(shots_data) - 1):
        a = shots_data[idx]
        b = shots_data[idx + 1]
        cut_id = f"{a.get('shot_id', idx)}->{b.get('shot_id', idx + 1)}"
        cut_looks = []

        # Preserve real cut adjacency when an adjacent shot is missing its camera
        if a.get("status") == "MISSING_CAMERA" or b.get("status") == "MISSING_CAMERA" or a.get("missing") or b.get("missing"):
            cut_looks.append({
                "code": "cut.incomplete",
                "severity": "LOOK",
                "cut": cut_id,
                "detail": f"Continuity check incomplete across {cut_id}: adjacent shot camera is missing",
                "metric": 0.0,
                "limit": 1.0,
            })
            findings.extend(cut_looks)
            pairs.append({"cut": cut_id, "angle_change_deg": None, "look_count": len(cut_looks), "looks": cut_looks})
            continue

        pa = np.asarray(a["end_pos"], dtype=np.float64)
        pb = np.asarray(b["start_pos"], dtype=np.float64)
        ra, ua, fa = euler_xyz_to_basis(np.asarray([a["end_euler_xyz"]], dtype=np.float64))
        rb, ub, fb = euler_xyz_to_basis(np.asarray([b["start_euler_xyz"]], dtype=np.float64))
        ra, ua, fa = ra[0], ua[0], fa[0]
        rb, ub, fb = rb[0], ub[0], fb[0]

        fa_mm = max(1.0, float(a.get("end_focal_mm", 35.0)))
        fb_mm = max(1.0, float(b.get("start_focal_mm", 35.0)))
        gwa = max(1.0, float(a.get("gate_width_mm", 36.0)))
        gwb = max(1.0, float(b.get("gate_width_mm", 36.0)))

        # Resolve shared focal subject point & identity
        sa = a.get("subject_end_pos")
        sb = b.get("subject_start_pos")
        subj_a = np.asarray(sa, dtype=np.float64) if sa is not None else (pa + fa * float(a.get("end_focus_m", 4.0)))
        subj_b = np.asarray(sb, dtype=np.float64) if sb is not None else (pb + fb * float(b.get("start_focus_m", 4.0)))
        id_a, id_b = a.get("subject_id"), b.get("subject_id")
        if id_a is not None and id_b is not None:
            same_subj = (id_a == id_b)
        else:
            same_subj = float(np.linalg.norm(subj_b - subj_a)) < 4.5

        va_xy = pa[:2] - subj_a[:2]
        vb_xy = pb[:2] - subj_b[:2]
        da_xy = float(np.linalg.norm(va_xy))
        db_xy = float(np.linalg.norm(vb_xy))
        da_3d = max(0.2, float(np.linalg.norm(pa - subj_a)))
        db_3d = max(0.2, float(np.linalg.norm(pb - subj_b)))

        angle_change_deg = 0.0
        if da_xy > 0.15 and db_xy > 0.15:
            cos_ang = float(np.clip(np.dot(va_xy, vb_xy) / (da_xy * db_xy), -1.0, 1.0))
            angle_change_deg = math.degrees(math.acos(cos_ang))

        # 1. cut.jump (30-degree rule using gate-normalized FOV scale = (focal / gate_w) / dist)
        scale_a = (fa_mm / gwa) / da_3d
        scale_b = (fb_mm / gwb) / db_3d
        scale_ratio = abs(scale_b - scale_a) / max(1e-6, max(scale_a, scale_b))
        if same_subj and a.get("camera") != b.get("camera") and 1.0 < angle_change_deg < 30.0 and scale_ratio < 0.20:
            cut_looks.append({
                "code": "cut.jump",
                "severity": "LOOK",
                "cut": cut_id,
                "detail": f"Jump cut risk: camera angle shifts only {angle_change_deg:.1f} deg (< 30 deg) with {scale_ratio * 100.0:.0f}% FOV framing change",
                "metric": round(angle_change_deg, 2),
                "limit": 30.0,
            })

        # 2. cut.line (180-degree rule: prioritize live subject travel velocity when moving > 0.25 m/s, else facing axis)
        axis_xy = None
        if a.get("subject_end_vel") is not None:
            vx_a = np.asarray(a["subject_end_vel"][:2], dtype=np.float64)
            if float(np.linalg.norm(vx_a)) > 0.25:
                axis_xy = vx_a / float(np.linalg.norm(vx_a))
        if axis_xy is None and a.get("subject_axis_xy") is not None:
            ax = np.asarray(a["subject_axis_xy"], dtype=np.float64)
            if float(np.linalg.norm(ax)) > 1e-4:
                axis_xy = ax / float(np.linalg.norm(ax))

        if same_subj and axis_xy is not None and da_xy > 0.25 and db_xy > 0.25:
            side_a = float(axis_xy[0] * (va_xy[1] / da_xy) - axis_xy[1] * (va_xy[0] / da_xy))
            side_b = float(axis_xy[0] * (vb_xy[1] / db_xy) - axis_xy[1] * (vb_xy[0] / db_xy))
            if (side_a * side_b < 0.0) and abs(side_a) > 0.24 and abs(side_b) > 0.24:
                cut_looks.append({
                    "code": "cut.line",
                    "severity": "LOOK",
                    "cut": cut_id,
                    "detail": f"180-degree line crossed between {a.get('shot_id')} and {b.get('shot_id')} (axis-side flip {side_a:+.2f} -> {side_b:+.2f})",
                    "metric": round(angle_change_deg, 2),
                    "limit": 180.0,
                })

        # 3. cut.direction (screen-space horizontal travel reversal across cut)
        vel_a = a.get("subject_end_vel")
        vel_b = b.get("subject_start_vel")
        if same_subj and vel_a is not None and vel_b is not None:
            v_a = np.asarray(vel_a, dtype=np.float64)
            v_b = np.asarray(vel_b, dtype=np.float64)
            if float(np.linalg.norm(v_a[:2])) > 0.30 and float(np.linalg.norm(v_b[:2])) > 0.30:
                scr_a = float(np.dot(v_a, ra))
                scr_b = float(np.dot(v_b, rb))
                if (scr_a * scr_b < 0.0) and abs(scr_a) > 0.20 and abs(scr_b) > 0.20:
                    cut_looks.append({
                        "code": "cut.direction",
                        "severity": "LOOK",
                        "cut": cut_id,
                        "detail": f"Screen-direction reversal across cut ({'L->R' if scr_a > 0 else 'R->L'} flips to {'L->R' if scr_b > 0 else 'R->L'})",
                        "metric": round(scr_a, 3),
                        "limit": 0.0,
                    })

        # 4. cut.eyeline (severe opposing vertical pitch flip on same-side close/medium cuts; allows height-matched reverse shots!)
        pitch_a = math.degrees(math.asin(max(-1.0, min(1.0, float(fa[2])))))
        pitch_b = math.degrees(math.asin(max(-1.0, min(1.0, float(fb[2])))))
        if same_subj and angle_change_deg < 110.0 and (pitch_a * pitch_b < 0.0) and abs(pitch_a - pitch_b) > 30.0 and min(da_3d, db_3d) < 5.0:
            cut_looks.append({
                "code": "cut.eyeline",
                "severity": "LOOK",
                "cut": cut_id,
                "detail": f"Eyeline vertical angle flips sharply across same-side cut ({pitch_a:+.1f} deg -> {pitch_b:+.1f} deg)",
                "metric": round(abs(pitch_a - pitch_b), 2),
                "limit": 30.0,
            })

        findings.extend(cut_looks)
        pairs.append({
            "cut": cut_id,
            "angle_change_deg": round(angle_change_deg, 2),
            "look_count": len(cut_looks),
            "looks": cut_looks,
        })

    return {
        "cut_count": len(pairs),
        "look_count": len(findings),
        "looks": findings,
        "cuts": pairs,
    }
