# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy per-eye vergence gaze solver, renewal-process auto-blink & micro-saccades (zero bpy).

Implements:
- Per-eye head-local world-target gaze with automatic binocular convergence (vergence), smooth
  elliptical ``tanh`` travel clamping, and behind-head / coincident target guards;
- FPS-independent renewal-process blinking in physical seconds with asymmetric closure/hold/reopen
  kinetics, double-blinks, gaze-shift-coupled blinks, and probabilistic capture composition
  ``1 - (1 - b_cap)(1 - b_life)``;
- Piecewise-fixation micro-saccades with fast ballistic jumps and slow physiological ocular drift.
"""

import math

import numpy as np


def _orthonormal_head_frame(right, forward, up):
    """Build a right-handed orthonormal head basis ``(R, F, U)`` with safe fallbacks."""
    u = np.asarray(up, dtype=np.float64)
    un = float(np.linalg.norm(u))
    u = (u / un) if un > 1e-8 else np.array([0.0, 0.0, 1.0])
    f = np.asarray(forward, dtype=np.float64)
    f = f - np.dot(f, u) * u
    fn = float(np.linalg.norm(f))
    f = (f / fn) if fn > 1e-8 else np.array([0.0, -1.0, 0.0])
    r = np.cross(f, u)
    rn = float(np.linalg.norm(r))
    if rn <= 1e-8:
        r = np.asarray(right, dtype=np.float64)
        rn = max(float(np.linalg.norm(r)), 1e-8)
    r = r / rn
    f = np.cross(u, r)
    return r, f, u


def _smooth_ellipse_clamp(yaw, pitch, max_yaw, max_up, max_down):
    """Softly clamp ``(yaw, pitch)`` inside an asymmetric physiological oval via ``tanh``."""
    lim_p = max_up if pitch >= 0.0 else max_down
    nx = yaw / max(max_yaw, 1e-5)
    ny = pitch / max(lim_p, 1e-5)
    rad = math.hypot(nx, ny)
    if rad <= 1e-9:
        return 0.0, 0.0
    # Linear near center (rad < 0.5), smoothly asymptotic to 1.0 at boundary.
    scale = math.tanh(rad) / rad if rad > 0.45 else 1.0
    if rad > 0.45:
        # Smooth C1 transition from linear to tanh saturation.
        t = min(1.0, (rad - 0.45) / 0.55)
        w = t * t * (3.0 - 2.0 * t)
        s_sat = math.tanh(rad) / rad
        scale = (1.0 - w) + w * s_sat
    clamped_r = min(1.0, rad * scale)
    factor = clamped_r / rad
    return (nx * factor) * max_yaw, (ny * factor) * lim_p


def solve_per_eye_gaze(head_right, head_forward, head_up, eye_l_pos, eye_r_pos, target_world, *,
                       max_yaw_deg=32.0, max_pitch_up_deg=22.0, max_pitch_down_deg=28.0,
                       min_vergence_dist=0.12, saccade_offset_rad=(0.0, 0.0)):
    """Solve binocular head-local yaw/pitch angles and normalized ARKit weights for a 3D target.

    Convention (head frame):
      - ``+yaw`` = looking toward character's LEFT (``-head_right`` if ``right = fwd x up`` -> wait:
        with ``fwd = -Y, up = +Z``, ``right = fwd x up = (-1, 0, 0)`` is character's RIGHT!
        Let's keep explicit sign: ``dot(dir, right) > 0`` means toward character's RIGHT -> right eye
        looks OUT, left eye looks IN!).
      - ``+pitch`` = looking UP (``+head_up``).
    """
    r, f, u = _orthonormal_head_frame(head_right, head_forward, head_up)
    el = np.asarray(eye_l_pos, dtype=np.float64)
    er = np.asarray(eye_r_pos, dtype=np.float64)
    tgt = np.asarray(target_world, dtype=np.float64)
    mid = 0.5 * (el + er)

    max_yaw = math.radians(float(max_yaw_deg))
    max_up = math.radians(float(max_pitch_up_deg))
    max_dn = math.radians(float(max_pitch_down_deg))
    sac_yaw, sac_pitch = float(saccade_offset_rad[0]), float(saccade_offset_rad[1])

    # Guard degenerate coincident target and continuously relax behind-head gaze (zero jump!).
    mid_vec = tgt - mid
    mid_dist = float(np.linalg.norm(mid_vec))
    behind = False
    behind_atten = 1.0
    if mid_dist < 1e-4:
        eff_tgt = mid + f * 2.0
    else:
        fwd_proj = float(np.dot(mid_vec / mid_dist, f))
        if fwd_proj < 0.0:
            behind = True
        # Smoothly attenuate gaze toward neutral as target sweeps behind the coronal plane (0 -> -0.65).
        if fwd_proj < 0.0:
            t_b = max(0.0, min(1.0, (fwd_proj + 0.65) / 0.65))
            behind_atten = t_b * t_b * (3.0 - 2.0 * t_b)
        if mid_dist < min_vergence_dist:
            eff_tgt = mid + (mid_vec / mid_dist) * float(min_vergence_dist)
        else:
            eff_tgt = tgt

    out = {}
    for side_key, eye_pos in (("left", el), ("right", er)):
        d = eff_tgt - eye_pos
        dn = float(np.linalg.norm(d))
        if dn < 1e-6:
            yaw_raw, pitch_raw = 0.0, 0.0
        else:
            du = d / dn
            lx = float(np.dot(du, r))  # + toward character right
            ly = float(np.dot(du, f))  # forward (can be negative behind head)
            lz = float(np.dot(du, u))  # + up
            # Continuous angle in [-pi, pi] smoothly attenuated to 0 behind the skull.
            yaw_raw = math.atan2(lx, max(ly, 0.05)) * behind_atten
            pitch_raw = math.atan2(lz, math.hypot(lx, max(ly, 0.05))) * behind_atten
        yaw, pitch = _smooth_ellipse_clamp(yaw_raw + sac_yaw, pitch_raw + sac_pitch, max_yaw, max_up, max_dn)
        out[side_key] = (yaw, pitch)

    yl, pl = out["left"]
    yr, pr = out["right"]
    # Convert yaw/pitch to normalized ARKit [0..1] eyeLook* weights.
    # Remember lx > 0 is character RIGHT -> left eye looks IN, right eye looks OUT.
    arkit = {
        "eyeLookInLeft": float(np.clip(yl / max(max_yaw, 1e-5), 0.0, 1.0)),
        "eyeLookOutLeft": float(np.clip(-yl / max(max_yaw, 1e-5), 0.0, 1.0)),
        "eyeLookUpLeft": float(np.clip(pl / max(max_up, 1e-5), 0.0, 1.0)),
        "eyeLookDownLeft": float(np.clip(-pl / max(max_dn, 1e-5), 0.0, 1.0)),
        "eyeLookOutRight": float(np.clip(yr / max(max_yaw, 1e-5), 0.0, 1.0)),
        "eyeLookInRight": float(np.clip(-yr / max(max_yaw, 1e-5), 0.0, 1.0)),
        "eyeLookUpRight": float(np.clip(pr / max(max_up, 1e-5), 0.0, 1.0)),
        "eyeLookDownRight": float(np.clip(-pr / max(max_dn, 1e-5), 0.0, 1.0)),
    }
    return {
        "left_yaw_rad": yl,
        "left_pitch_rad": pl,
        "right_yaw_rad": yr,
        "right_pitch_rad": pr,
        "vergence_deg": math.degrees(yl - yr),  # Positive when eyes converge inward!
        "arkit": arkit,
        "behind_head": behind,
    }


def _blink_envelope(dt_sec, close_s=0.065, hold_s=0.025, open_s=0.145):
    """Physiological asymmetric blink pulse in ``[0, 1]`` for offset ``dt_sec`` from blink onset."""
    if dt_sec <= 0.0 or dt_sec >= (close_s + hold_s + open_s):
        return 0.0
    if dt_sec < close_s:
        u = dt_sec / close_s
        return float(u * u * (3.0 - 2.0 * u))
    if dt_sec < close_s + hold_s:
        return 1.0
    u = (dt_sec - close_s - hold_s) / open_s
    # Slower smooth exponential-cosine reopening.
    return float(0.5 * (1.0 + math.cos(math.pi * (u ** 0.85))))


def compose_blink_probabilistic(b_capture, b_life):
    """Non-destructive blink composition: ``1 - (1 - b_cap)(1 - b_life)`` in ``[0, 1]``."""
    bc = np.clip(np.asarray(b_capture, dtype=np.float64), 0.0, 1.0)
    bl = np.clip(np.asarray(b_life, dtype=np.float64), 0.0, 1.0)
    return 1.0 - (1.0 - bc) * (1.0 - bl)


def generate_blink_timeline(n_frames, fps, *, rate_per_min=15.0, double_blink_prob=0.14,
                            gaze_jumps_deg=None, gaze_blink_coupling=True, seed=37):
    """Generate an FPS-independent deterministic blink curve ``(n_frames,)`` in ``[0, 1]``.

    Samples inter-blink intervals in physical seconds from a clipped Gamma renewal process
    (avoiding unnatural rapid bursts while preserving lifelike variability), optionally injects
    double-blinks and saccade-coupled blinks when gaze jumps exceed 22 deg.
    """
    n = max(1, int(n_frames))
    f_rate = max(1.0, float(fps))
    times = np.arange(n, dtype=np.float64) / f_rate
    duration = times[-1] if n > 1 else 0.0
    curve = np.zeros(n, dtype=np.float64)
    events = []

    if rate_per_min <= 0.01 and not (gaze_blink_coupling and gaze_jumps_deg is not None):
        return curve, events

    rng = np.random.default_rng(int(seed))
    mean_isi = 60.0 / max(float(rate_per_min), 1.0)
    t_cur = 0.0
    if rate_per_min > 0.01 and duration > 0.0:
        # Initial phase offset so blinks don't always fire at t=0.
        t_cur = float(rng.uniform(0.35 * mean_isi, 0.95 * mean_isi))
        while t_cur < duration:
            amp = float(rng.uniform(0.92, 1.0))
            events.append((t_cur, amp, "spontaneous"))
            if float(rng.random()) < float(double_blink_prob) and (t_cur + 0.24) < duration:
                events.append((t_cur + float(rng.uniform(0.21, 0.28)), float(rng.uniform(0.82, 0.96)), "double"))
            # Gamma(shape=3.0) renewal interval centered at mean_isi, clamped to [0.65s, 2.5*mean_isi].
            isi = float(np.clip(rng.gamma(3.0, mean_isi / 3.0), 0.65, max(1.5, 2.5 * mean_isi)))
            t_cur += isi

    if gaze_blink_coupling and gaze_jumps_deg is not None and len(gaze_jumps_deg) == n:
        last_t = -10.0
        for fi in range(n):
            if float(gaze_jumps_deg[fi]) >= 22.0:
                tf = float(times[fi])
                if tf - last_t >= 0.55 and all(abs(tf - ev[0]) > 0.45 for ev in events):
                    events.append((tf, 0.95, "gaze_coupled"))
                    last_t = tf

    events.sort(key=lambda e: e[0])
    for t0, amp, _kind in events:
        # Evaluate only active window [t0, t0 + 0.26s] for speed.
        i0 = max(0, int(math.floor(t0 * f_rate)))
        i1 = min(n, int(math.ceil((t0 + 0.28) * f_rate)) + 1)
        for fi in range(i0, i1):
            val = amp * _blink_envelope(float(times[fi]) - t0)
            if val > curve[fi]:
                curve[fi] = val
    return np.clip(curve, 0.0, 1.0), events


def generate_micro_saccades(n_frames, fps, *, amplitude_deg=1.4, interval_sec=1.35, seed=37):
    """Generate piecewise-fixation ``(n_frames, 2)`` ``(yaw_rad, pitch_rad)`` micro-saccades."""
    n = max(1, int(n_frames))
    f_rate = max(1.0, float(fps))
    if amplitude_deg <= 1e-4 or n <= 1:
        return np.zeros((n, 2), dtype=np.float64)

    rng = np.random.default_rng(int(seed) + 7919)
    amp_rad = math.radians(float(amplitude_deg))
    mean_iv = max(0.25, float(interval_sec))
    times = np.arange(n, dtype=np.float64) / f_rate
    duration = float(times[-1])

    # Build fixation keyframes (t_start, yaw, pitch) with fast 35ms transitions and subtle drift.
    knots = [(0.0, 0.0, 0.0)]
    t = float(rng.uniform(0.35 * mean_iv, 0.90 * mean_iv))
    while t < duration + mean_iv:
        ang = float(rng.uniform(0.0, 2.0 * math.pi))
        rad = float(rng.uniform(0.35, 1.0)) * amp_rad
        knots.append((t, rad * math.cos(ang), 0.65 * rad * math.sin(ang)))
        t += float(np.clip(rng.gamma(2.5, mean_iv / 2.5), 0.30, 3.0 * mean_iv))

    out = np.zeros((n, 2), dtype=np.float64)
    k_idx = 0
    trans_s = 0.038
    for fi in range(n):
        tf = float(times[fi])
        while k_idx + 1 < len(knots) and knots[k_idx + 1][0] <= tf:
            k_idx += 1
        t_cur, y_cur, p_cur = knots[k_idx]
        if k_idx > 0 and (tf - t_cur) < trans_s:
            _, y_prev, p_prev = knots[k_idx - 1]
            u = (tf - t_cur) / trans_s
            s = u * u * (3.0 - 2.0 * u)
            out[fi, 0] = y_prev * (1.0 - s) + y_cur * s
            out[fi, 1] = p_prev * (1.0 - s) + p_cur * s
        else:
            # Tiny slow ocular drift during fixation (<= 8% amplitude).
            dt = tf - t_cur
            out[fi, 0] = y_cur + 0.07 * amp_rad * math.sin(1.3 * dt + k_idx)
            out[fi, 1] = p_cur + 0.05 * amp_rad * math.cos(1.1 * dt + 0.7 * k_idx)
    return out
