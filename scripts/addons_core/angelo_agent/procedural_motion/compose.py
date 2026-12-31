# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Ported & extended from Ajian Motion (MIT License, Copyright (c) 2026 Ajian Motion contributors / TY).
"""Pure-NumPy timed gesture composer with overlapping smoothstep envelopes, eye-lead anticipation,
PR #5 palm-aligned digit carry, explicit foot contact masks, and preserved 7 facial channels."""

import numpy as np

from .gait import Performer, apply_path_modifiers, resample_poses
from .math_np import Rotation as R, gaussian_filter1d
from .rig import B, T, carry_digits, ids, mag, mv, par, rad, tr, unit

SIDES = (("left", 6, 69, -1), ("right", 32, 83, 1))

EVENT_PARAMS = {
    "look": "yaw pitch roll",
    "nod": "amount cycles",
    "shake": "amount cycles",
    "bow": "amount",
    "shift": "side amount",
    "wave": "side cycles size yaw",
    "arm": "side lift spread bend twist wrist roll",
    "squat": "depth",
    "walk": "count stride side",
    "rotate": "joint xyz",
    "blink": "",
    "smile": "amount",
}


def _step(t, a, b):
    u = np.clip((t - a) / (b - a), 0.0, 1.0)
    return u * u * u * (10.0 + u * (-15.0 + 6.0 * u))


def _axis_mat(axis_vec, angle_rad):
    a = np.asarray(angle_rad, dtype=np.float64)[..., None] * unit(np.asarray(axis_vec, dtype=np.float64))
    return R.from_rotvec(a.reshape(-1, 3)).as_matrix().reshape(a.shape[:-1] + (3, 3))


def _spin(k, deg):
    return _axis_mat(np.eye(3)[k], np.asarray(deg, dtype=np.float64) * rad)


def _orient(x, y, z):
    return _spin(1, y) @ _spin(0, x) @ _spin(2, z)


def _mix(a, b, w):
    rv = R.from_matrix(tr(a) @ b).as_rotvec() * np.asarray(w, dtype=np.float64)[:, None]
    return a @ R.from_rotvec(rv).as_matrix()


def _aim(u, v):
    a, b = unit(u), unit(v)
    q = np.concatenate([np.cross(a, b), np.sum(a * b, axis=-1, keepdims=True) + 1.0], axis=-1)
    if np.linalg.norm(q, axis=-1).min() < 1e-6:
        raise ValueError("ambiguous antiparallel segment in gesture composer")
    return R.from_quat(q).as_matrix()


def _knee(H, F, guess, a, b):
    v = F - H
    L = np.maximum(mag(v), 1e-6)
    d = v / L[:, None]
    if L.max() > a + b + 0.0001 or L.min() < abs(a - b):
        raise ValueError("unreachable ankle in gesture composer")
    u = guess - (d * guess).sum(-1)[:, None] * d
    dy = (a * a - b * b + L * L) / (2.0 * L)
    return H + dy[:, None] * d + np.sqrt(np.maximum(0.0, a * a - dy * dy))[:, None] * unit(u)


def _periodic(x, width):
    sm = gaussian_filter1d(x[:-1], width, axis=0, mode="wrap")
    return np.r_[sm, sm[:1]]


def _side(s):
    if s not in ("left", "right"):
        raise ValueError("side must be 'left' or 'right'")
    return 1 if s == "right" else -1


def _bounded(x, a, b, k):
    if not isinstance(x, (int, float)) or isinstance(x, bool) or not a <= float(x) <= b:
        raise ValueError(f"{k} must be within {a}..{b}")
    return float(x)


def _check_fields(d, allowed):
    if not isinstance(d, dict):
        raise ValueError("expected dict")
    extra = set(d) - set(allowed.split())
    if extra:
        raise ValueError("unknown fields: " + ", ".join(sorted(extra)))


def _neutral_rig_dict():
    x = Performer(1.0, 7, hz=30)
    x.spine(0.0, 0.9, 0.0, *[(0.0, 0.0, 0.0) for _ in range(4)])
    x.planted()
    for s in (-1, 1):
        x.free(s)
    _, rot = x.finish()
    return dict(
        rest=T,
        ids=ids,
        parent=par,
        r=R.from_matrix(B).as_quat(),
        neutral=np.r_[0.0, 0.9, 0.0, rot[0].ravel(), np.zeros(14)],
        sole=np.full((2, 31), 0.075, dtype=np.float64),
    )


def compose_gesture(spec, *, fps=60, auto_blink=True, in_place=False, curve_points=None):
    """Compile a declarative timed-event gesture recipe into LH neutral-rig poses, contacts & facial channels."""
    _check_fields(spec, "label events seconds")
    duration = _bounded(spec["seconds"], 1.2, 18.0, "seconds")
    label = str(spec.get("label") or "gesture")
    if not 0 < len(label) <= 48 or any(ch in label for ch in '<>&"'):
        raise ValueError("plain text label (1..48 chars) required")

    rig = _neutral_rig_dict()
    n = round(60.0 * duration) + 1
    t = np.linspace(0.0, duration, n)
    a = rig["rest"]
    parents = rig["parent"]
    joint_ids = rig["ids"]
    q = np.broadcast_to(rig["neutral"], (n, 221)).copy()
    bind = R.from_quat(rig["r"]).as_matrix()
    base = np.tile(np.eye(3, dtype=np.float64), (87, 1, 1))
    for num, j in enumerate(joint_ids):
        base[j] = base[parents[j]] @ bind[parents[j]] @ R.from_quat(q[0, 3 + 4 * num : 7 + 4 * num]).as_matrix() @ bind[j].T
    D = np.broadcast_to(base, (n, 87, 3, 3)).copy()

    zero = np.zeros(n, dtype=np.float64)
    breath = np.sin(2.0 * np.pi * t / duration)
    sway = np.sin(4.0 * np.pi * t / duration)
    yaw, pitch, roll, nod, bow, shift, depth, gaze, blink, smile, tilt = [zero.copy() for _ in range(11)]
    arms, custom, walk = [], [], None
    has_explicit_blink = False

    events = spec.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("events list must be non-empty")

    for ev in events:
        if not isinstance(ev, dict) or "kind" not in ev:
            raise ValueError("each event must be a dict with 'kind'")
        k = str(ev["kind"])
        if k not in EVENT_PARAMS:
            raise ValueError(f"unsupported gesture event {k!r}")
        _check_fields(ev, ("kind at duration " + EVENT_PARAMS[k]).strip())
        at = _bounded(ev["at"], 0.01, duration - 0.1, "at")
        end = at + _bounded(ev["duration"], 0.13 if k == "blink" else 0.42, duration, "duration")
        if end > duration - 0.009:
            raise ValueError("leave time before the last frame")
        sp = end - at

        def gate(lag=0.0, f=0.31):
            return _step(t, at + lag * sp, at + (f + lag) * sp) - _step(t, end - (f - lag) * sp, end + lag * sp)

        u = np.clip((t - at) / sp, 0.0, 1.0)
        w = gate()

        def val(name, default, lo, hi):
            return _bounded(ev.get(name, default), lo, hi, name)

        if k == "look":
            yv = val("yaw", 25.0, -68.0, 68.0)
            pv = val("pitch", 0.0, -20.0, 40.0)
            gaze -= yv / 47.0 * (gate(-min(0.14, at / sp * 0.94), 0.14) - 0.82 * gate(0.0, 0.36))
            yaw += yv * gate(0.0, 0.36)
            pitch += pv * w
            roll += val("roll", 0.0, -15.0, 15.0) * w
            tilt += 0.34 * yv * gate(min(0.072, (duration - end) / sp * 0.91), 0.38)
        elif k in ("nod", "shake"):
            cyc = val("cycles", 1.0, 1.0, 3.0)
            if int(cyc) != cyc:
                raise ValueError("nod and shake need a whole cycle count")
            if cyc / sp > 2.4:
                raise ValueError("head gesture too fast")
            if k == "nod":
                nod += val("amount", 10.0, 2.0, 22.0) * np.sin(np.pi * cyc * u) ** 2
            else:
                yaw += val("amount", 14.0, 3.0, 30.0) * np.sin(2.0 * np.pi * cyc * u) * gate(0.0, 0.23)
        elif k == "bow":
            bow += val("amount", 19.0, 3.0, 36.0) * gate(0.0, 0.42)
        elif k == "shift":
            shift += _side(ev["side"]) * val("amount", 0.035, 0.0, 0.064) * w
        elif k == "squat":
            depth += val("depth", 0.29, 0.05, 0.40) * gate(0.0, 0.415)
        elif k == "smile":
            smile += val("amount", 0.34, 0.0, 0.6) * w
        elif k == "blink":
            has_explicit_blink = True
            blink = np.maximum(blink, gate(0.0, 0.45))
        elif k == "walk":
            if walk is not None:
                raise ValueError("one walking passage per clip")
            cnt = val("count", 2.0, 2.0, 14.0)
            if int(cnt) != cnt or not 0.42 <= sp / cnt <= 0.92:
                raise ValueError("walk step must last 0.42..0.92 seconds")
            if at < 0.24 or duration - end < 0.28:
                raise ValueError("leave 0.24 s before and 0.28 s after walking")
            walk = (at, sp / cnt, int(cnt), val("stride", 0.39, 0.15, 0.54), _side(ev.get("side", "right")))
        elif k in ("wave", "arm"):
            if sp < 0.86:
                raise ValueError("allow at least 0.86 seconds for an arm gesture")
            arms.append((_side(ev["side"]), k, ev, sp, u, gate(0.0, min(0.4, 0.55 / sp))))
        elif k == "rotate":
            joint = ev["joint"]
            vec_r = np.asarray(ev["xyz"], dtype=np.float64)
            if type(joint) is not int or joint not in (2, 3, 4, 5, 6, 7, 8, 9, 32, 33, 34, 35) or vec_r.shape != (3,) or np.max(np.abs(vec_r)) > 65.0:
                raise ValueError("unsupported joint override")
            custom.append((joint, vec_r, w))

    if auto_blink and not has_explicit_blink:
        # Add natural periodic blinks every ~3.2s
        bt = 0.95
        while bt + 0.18 < duration - 0.05:
            blink = np.maximum(blink, _step(t, bt - 0.07, bt) - _step(t, bt + 0.02, bt + 0.14))
            bt += 3.15

    if np.max(depth) > 0.405 or np.max(np.abs(yaw)) > 78.0:
        raise ValueError("overlapping motions exceed physiological range")

    feet, gap = {}, {}
    travel, load, phase_v, bob, move = zero.copy(), zero.copy(), zero.copy(), zero.copy(), zero.copy()
    for _, _, _, s in SIDES:
        feet[s] = np.column_stack((zero + s * 0.091, zero, zero - s * 0.024))
        gap[s] = zero.copy()
    if walk:
        at, dt, count, stride, lead = walk
        prev = {-1: 0.0, 1: 0.0}
        for i in range(count):
            s = lead * (-1) ** i
            beg = at + i * dt
            stop = beg + 0.91 * dt
            prog = _step(t, beg, stop)
            r_u = np.clip((t - beg) / (stop - beg), 0.0, 1.0)
            dest = min(i + 1, count - 1) * stride
            pulse = np.sin(np.pi * r_u) ** 2
            feet[s][:, 2] += (dest - prev[s]) * prog
            prev[s] = dest
            feet[s][:, 0] += s * 0.008 * pulse
            gap[s] += (0.051 if 0 < i < count - 1 else 0.038) * pulse
            load -= s * 0.046 * (_step(t, beg - 0.24, beg + 0.30 * dt) - _step(t, stop - 0.22, stop + 0.12))
            phase_v += s * (dest - (0.0 if i < 2 else (i - 1) * stride)) * prog
            bob += 0.016 * pulse
        travel = gaussian_filter1d((feet[1][:, 2] + feet[-1][:, 2]) * 0.5, dt * 15.0, mode="nearest")
        travel -= travel[0]
        if abs(travel[-1]) > 1e-9:
            travel *= ((count - 1) * stride) / travel[-1]
        phase_v = gaussian_filter1d(phase_v, 0.094 * 60.0) / stride
        move = _step(t, at - 0.22, at + 0.32) - _step(t, at + dt * count - 0.31, at + dt * count + 0.24)
        load *= _step(t, 0.0, 0.15) - _step(t, duration - 0.13, duration)
        phase_v *= move

    root = np.column_stack((
        0.001 + 0.003 * sway + shift + load,
        0.904 + 0.0016 * breath - 0.021 * move + bob - depth - 0.00033 * bow,
        travel - 0.011 - 0.0026 * bow - 0.27 * depth,
    ))
    D[:, 1] = _orient(1.5 + 0.23 * breath + depth * 43.0 + 0.32 * bow, 0.2 + 0.18 * tilt - 5.0 * phase_v, -36.0 * load - 23.0 * shift)
    D[:, 3] = _orient(2.15 + 0.42 * breath + 3.6 * move + depth * 72.0 + bow + 0.09 * nod, 0.32 + tilt + 6.0 * phase_v, roll * 0.29 + 18.0 * shift + 22.0 * load)
    D[:, 2] = _mix(D[:, 1], D[:, 3], zero + 0.54)
    D[:, 5] = _orient(1.2 + pitch + nod + 0.72 * bow + depth * 22.0 + 0.31 * breath, 0.43 + yaw + 1.4 * phase_v, roll + 0.42 * sway)
    D[:, 4] = _mix(D[:, 3], D[:, 5], zero + 0.48)

    limit = root[:, 1].copy()
    legs = []
    for k_idx, (_, _, l_j, s) in enumerate(SIDES):
        F_pos = feet[s]
        F_pos[:, 1] = rig["sole"][k_idx, 30] + gap[s]
        H_off = D[:, 1] @ (a[l_j] - a[1])
        A_len = mag(a[l_j + 1] - a[l_j])
        B_len = mag(a[l_j + 2] - a[l_j + 1])
        xz = (root + H_off - F_pos)[:, [0, 2]]
        cap = F_pos[:, 1] + np.sqrt(np.maximum(0.0, (A_len + B_len - 0.0014) ** 2 - (xz * xz).sum(1))) - H_off[:, 1]
        limit = np.minimum(cap, limit)
        legs.append((l_j, H_off, F_pos, A_len, B_len, s))
    for _ in range(3):
        limit = np.minimum(limit, _periodic(limit, 1.45))
    root[:, 1] = limit
    for l_j, H_off, F_pos, A_len, B_len, s in legs:
        X_pos = root + H_off
        pole = np.stack([s * (0.145 + depth * 0.41), zero + 0.05, zero + 1.0], axis=1)
        K_pos = _knee(X_pos, F_pos, pole, A_len, B_len)
        for jj, seg in ((l_j, K_pos - X_pos), (l_j + 1, F_pos - K_pos)):
            D[:, jj] = _aim(base[jj] @ (a[jj + 1] - a[jj]), seg) @ base[jj]

    for _, k_sh, _, s in SIDES:
        j = k_sh + 1
        D[:, k_sh] = D[:, 3] @ _spin(2, s * (0.4 * breath + depth * 6.0))
        lift = s * phase_v * 15.0 - 99.0 * depth - 0.25 * bow
        a0 = _orient(lift, -0.12 * tilt, s * (0.7 * breath + depth * 11.0))
        a1 = _orient(lift - 2.0 * move - 64.0 * depth, -0.18 * tilt, s * (0.82 * sway + depth * 4.0))
        D[:, j] = a0 @ base[j]
        D[:, j + 1] = a1 @ base[j + 1]
        D[:, j + 2] = a1 @ base[j + 2]
        q[:, 214 + int(s > 0)] = 0.071 + 0.018 * sway

    for s, k_ev, e_dict, sp, u, w in arms:
        j = 7 if s < 0 else 33

        def _p(key, default, lo, hi):
            return _bounded(e_dict.get(key, default), lo, hi, key)

        if k_ev == "wave":
            size = _p("size", 0.64, 0.1, 1.0)
            cyc = _p("cycles", 1.45, 0.25, 5.0)
            if cyc / sp > 1.8:
                raise ValueError("wave too fast")
            face_yaw = _p("yaw", 0.0, -60.0, 60.0)
            y_u = (u - 0.18) / 0.64
            v = np.sin(2.0 * np.pi * cyc * y_u) * w
            v2 = np.sin(2.0 * np.pi * (cyc * y_u - 0.067)) * w
            lift = 22.0 + 39.0 * size + 1.55 * v
            z_a = 5.0 + 7.0 * (1.0 - size)
            up_v = np.stack([s * np.sin(rad * lift), -np.cos(rad * lift) * np.cos(rad * z_a),
                             np.cos(rad * lift) * np.sin(rad * z_a)], axis=1)
            A_m = _orient(4.0 - 18.0 * size, 0.13 * face_yaw - s * 15.0, s * (lift - 24.5))
            A_m = _aim(A_m @ (a[j + 1] - a[j]), mv(_spin(1, 0.13 * face_yaw), up_v)) @ A_m
            beta = 109.0 + 45.67 * size + 1.56 * v2
            sw = 3.0 - 9.0 * size + (5.8 + 4.6 * size) * v

            def _pointing(b_d, e_d):
                return mv(_spin(1, 0.31 * face_yaw),
                          np.stack([s * np.sin(e_d * rad), -np.cos(e_d * rad) * np.cos(b_d * rad),
                                    np.cos(e_d * rad) * np.sin(b_d * rad)], axis=1))

            fore_v = _pointing(beta, sw)
            palm_v = _pointing(beta + 10.0 + 4.5 * size, sw + 6.2 * v2 - 2.6)
            index_v = mv(_spin(1, face_yaw * 0.77), np.stack([zero - s, -0.136 + 0.043 * v2, zero + 0.013], axis=1))
            index_v = unit(index_v - (index_v * palm_v).sum(1)[:, None] * palm_v)
            rest_h = np.array([[s * 0.79697418, s * 0.03043705, s * 0.60324615],
                               [0.59409165, 0.14077789, -0.79198289],
                               [-0.10902934, 0.98957318, 0.0941139]], dtype=np.float64)
            hand_m = np.stack([s * np.cross(index_v, palm_v), index_v, palm_v], axis=-1) @ rest_h.T
            F_m = _orient(-beta, 0.31 * face_yaw - s * 11.0, -s * (37.8 - sw))
            F_m = _mix(_aim(F_m @ (a[j + 2] - a[j + 1]), fore_v) @ F_m,
                       _aim(hand_m @ (a[j + 2] - a[j + 1]), fore_v) @ hand_m, zero + 0.39)
            q[:, 214 + int(s > 0)] = 12.0 + 0.9 * (0.035 + 0.83 * w)
            D[:, j - 1] = D[:, j - 1] @ _orient(zero, -s * 6.0 * w, s * 3.0 * w)
            rel = tr(D[:, j + 1]) @ D[:, j + 2]
            D[:, j] = _mix(D[:, j], A_m, w)
            D[:, j + 1] = _mix(D[:, j + 1], F_m, w)
            D[:, j + 2] = D[:, j + 1] @ _mix(rel, tr(F_m) @ hand_m, w * w)
        else:
            A_m = _orient(-_p("lift", 25.0, -30.0, 115.0) * w, zero, s * _p("spread", 10.0, -10.0, 70.0) * w)
            B_m = A_m @ _orient(-_p("bend", 18.0, -5.0, 95.0) * w, -s * _p("twist", 0.0, -52.0, 52.0) * w, zero)
            H_m = B_m @ _orient(-_p("wrist", 0.0, -30.0, 30.0) * w, zero, s * _p("roll", 0.0, -30.0, 30.0) * w)
            for idx_i, M_i in enumerate((A_m, B_m, H_m)):
                D[:, j + idx_i] = M_i @ D[:, j + idx_i]

    # PR #5: carry neutral digit frames onto the final palm orientation before joint overrides
    for h_j in (9, 35):
        carry_digits(D.swapaxes(0, 1), h_j, base[h_j])

    for j_ov, vec_r, w in custom:
        Q_m = _orient(*(w * ang for ang in vec_r))
        for k_j in joint_ids:
            p_j = k_j
            while p_j > 0 and p_j != j_ov:
                p_j = parents[p_j]
            if p_j == j_ov:
                D[:, k_j] = Q_m @ D[:, k_j]

    q[:, :3] = root
    facial = np.stack([
        blink,
        blink * 0.995,
        0.105 + 0.08 * np.abs(gaze),
        np.clip(gaze, -0.73, 0.73),
        np.clip(0.075 + pitch * 0.014, -0.18, 0.72),
        zero + 0.065,
        0.315 + smile + 0.012 * breath,
    ], axis=1)
    q[:, 207:214] = facial

    P = np.zeros((n, len(a), 3), dtype=np.float64)
    for j in range(1, len(a)):
        p_j = parents[j]
        P[:, j] = root if j == 1 else P[:, p_j] + D[:, p_j] @ (a[j] - a[p_j])
        if j not in joint_ids:
            D[:, j] = D[:, p_j]
    for num, j in enumerate(joint_ids):
        p_j = parents[j]
        local = bind[p_j].T @ tr(D[:, p_j]) @ D[:, j] @ bind[j]
        x_q = R.from_matrix(local).as_quat()
        if n > 1:
            x_q[1:] *= np.cumprod(np.where((x_q[1:] * x_q[:-1]).sum(1) < 0.0, -1.0, 1.0))[:, None]
        q[:, 3 + 4 * num : 7 + 4 * num] = x_q

    if not np.isfinite(q).all():
        raise ValueError("non-finite channel in composed gesture")
    Q_check = q[:, 3:207].reshape(n, -1, 4)
    if ((Q_check[1:] * Q_check[:-1]).sum(2) < np.cos(rad * 15.0)).any():
        raise ValueError("joint turns too quickly (>15 deg/frame); lengthen the affected event")

    clearance = np.stack([gap[-1], gap[1]], axis=1)
    contacts = clearance <= 0.004
    fps_val = max(12.0, min(120.0, float(fps)))
    poses_out = q[:, :207]
    n_out = max(2, int(round(duration * fps_val)) + 1)
    if n_out != n:
        poses_out = resample_poses(poses_out, n_out)
        idx = np.clip(np.round(np.linspace(0.0, n - 1, n_out)).astype(int), 0, n - 1)
        contacts = contacts[idx]
        facial = facial[idx]
    poses_out = apply_path_modifiers(poses_out, in_place=in_place, loop=False, curve_points=curve_points)

    return {
        "controller": "procedural_compose",
        "label": label,
        "duration": duration,
        "fps": fps_val,
        "poses": poses_out,
        "contacts": contacts,
        "facial": facial,
        "has_walk": walk is not None,
    }
