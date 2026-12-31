# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 120 Hz weighted cinematic camera solver (Blender Z-up native).

Implements spatial-temporal decoupled C2 path solving (natural cubic splines + monotonic quintic
Hermite clocks + reversal auto-stops + rolling coast + spherical arm/orbit), decoupled aim/whip-pan/
diopter-focus-pull/log-focal-zoom/roll channels, lagged ``TRAIL`` vs ``FOLLOW`` tracking, 18 physical
camera supports with 2nd-order sub-stepped spring dynamics, mass scaling, cadence-saturated gait +
footsteps, Steadicam/Gimbal low-pass isolation, vehicle road rumble, FPV lookahead banking, and
mid-shot ``pass`` handoffs with 2.0 s pre-roll / 1.0 s post-roll body-delta crossfades.
"""

from __future__ import annotations

import math
import zlib
import numpy as np

from .spec import FRAMING_ALIASES, FRAMING_PROFILES, LENS_KITS, SUPPORT_PROFILES, snap_focal_to_kit

SOLVER_RATE_HZ = 120.0
HANDOFF_LEAD_S = 2.0
HANDOFF_TAIL_S = 1.0
COAST_S = 1.0
REVERSAL_COS = -0.87  # ~150.5 deg reversal inserts an automatic full rest stop
WHIP_DIP_DEG = 0.75
FPV_LOOKAHEAD_S = 0.66
TRAIL_REACTION_S = 0.9
TRAIL_SMOOTH_S = 1.2
TRAIL_ROLL_OUT_S = 1.4


# ---------------------------------------------------------------------------
# Deterministic SplitMix64 PRNG (identical across macOS, Windows, Linux)
# ---------------------------------------------------------------------------
class SplitMix64:
    """Bit-exact 64-bit SplitMix64 PRNG for deterministic operator motion."""

    __slots__ = ("_state",)

    def __init__(self, seed=42):
        self._state = (int(seed) & 0xFFFFFFFFFFFFFFFF) or 0x9E3779B97F4A7C15

    def next_u64(self):
        self._state = (self._state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return z ^ (z >> 31)

    def uniform(self, lo=0.0, hi=1.0):
        u = (self.next_u64() >> 11) * (1.0 / float(1 << 53))
        return lo + (hi - lo) * u

    def phase(self):
        return self.uniform(0.0, 2.0 * math.pi)


# ---------------------------------------------------------------------------
# C2 easing, natural cubic splines & monotonic quintic Hermite clock
# ---------------------------------------------------------------------------
def push_curve(x, span, rise=None, fall=None):
    """Symmetric or asymmetric C2 cubic ease-in / constant cruise / cubic ease-out in ``[0, 1]``."""
    L = max(1e-9, float(span))
    x_arr = np.asarray(x, dtype=np.float64)
    r = float(0.35 * L if rise is None else rise)
    f = float(0.35 * L if fall is None else fall)
    s_tot = r + f
    if s_tot > L:
        sc = L / max(1e-9, s_tot)
        r *= sc
        f *= sc
    cruise = max(0.0, L - r - f)
    # Integral of trapezoidal-smoothstep velocity profile normalized to 1.0:
    # v(u) rises via smoothstep over [0, r], holds 1 over [r, L-f], falls via smoothstep over [L-f, L].
    # Area of smoothstep(0..1) = 0.5 -> total area = 0.5*r + cruise + 0.5*f.
    area = max(1e-9, 0.5 * r + cruise + 0.5 * f)
    out = np.zeros_like(x_arr, dtype=np.float64)

    m_mid = (x_arr > 0.0) & (x_arr < L)
    xm = x_arr[m_mid]
    val = np.zeros_like(xm)

    if r > 1e-12:
        m1 = xm < r
        u1 = xm[m1] / r
        # Integral of (3u^2 - 2u^3) du = u^3 - 0.5*u^4
        val[m1] = r * (u1 ** 3 - 0.5 * (u1 ** 4))
    else:
        m1 = np.zeros_like(xm, dtype=bool)

    m2 = (~m1) & (xm <= L - f)
    val[m2] = 0.5 * r + (xm[m2] - r)

    if f > 1e-12:
        m3 = xm > L - f
        u3 = (xm[m3] - (L - f)) / f
        # Integral of (1 - (3u^2 - 2u^3)) du = u - u^3 + 0.5*u^4
        val[m3] = 0.5 * r + cruise + f * (u3 - u3 ** 3 + 0.5 * (u3 ** 4))

    out[m_mid] = val / area
    out[x_arr >= L] = 1.0
    return float(out) if np.ndim(x) == 0 else out


def _solve_natural_cubic_spline(s_knots, y_knots):
    """Solve natural cubic spline second derivatives M (Thomas tridiagonal solver) for (K,) -> (K, D)."""
    s = np.asarray(s_knots, dtype=np.float64)
    y = np.asarray(y_knots, dtype=np.float64)
    n = len(s)
    if n <= 2:
        return np.zeros_like(y)
    h = np.maximum(1e-9, np.diff(s))
    m_int = n - 2
    a = h[:-1].copy()
    b = 2.0 * (h[:-1] + h[1:])
    c = h[1:].copy()
    rhs = 6.0 * ((y[2:] - y[1:-1]) / h[1:, None] - (y[1:-1] - y[:-2]) / h[:-1, None])

    # Forward elimination
    for i in range(1, m_int):
        w = a[i] / max(1e-12, b[i - 1])
        b[i] -= w * c[i - 1]
        rhs[i] -= w * rhs[i - 1]
    sol = np.zeros_like(rhs)
    sol[-1] = rhs[-1] / max(1e-12, b[-1])
    for i in range(m_int - 2, -1, -1):
        sol[i] = (rhs[i] - c[i] * sol[i + 1]) / max(1e-12, b[i])

    M = np.zeros_like(y)
    M[1:-1] = sol
    return M


def _eval_cubic_spline(s_knots, y_knots, M, s_query):
    """Evaluate natural cubic spline at query arc-lengths ``s_query``."""
    s = np.asarray(s_knots, dtype=np.float64)
    y = np.asarray(y_knots, dtype=np.float64)
    sq = np.clip(np.asarray(s_query, dtype=np.float64), s[0], s[-1])
    idx = np.clip(np.searchsorted(s, sq, side="right") - 1, 0, len(s) - 2)
    h = np.maximum(1e-9, s[idx + 1] - s[idx])
    a = (s[idx + 1] - sq) / h
    b = (sq - s[idx]) / h
    h2_6 = (h * h) / 6.0
    return (
        a[:, None] * y[idx]
        + b[:, None] * y[idx + 1]
        + ((a ** 3 - a) * h2_6)[:, None] * M[idx]
        + ((b ** 3 - b) * h2_6)[:, None] * M[idx + 1]
    )


def _quintic_hermite(d, h, v0, a0, v1, a1, u):
    """C2 quintic Hermite segment over normalized ``u in [0, 1]`` for distance ``d`` and duration ``h``."""
    u2 = u * u
    u3 = u2 * u
    u4 = u3 * u
    u5 = u4 * u
    c0 = 0.0
    c1 = v0 * h
    c2 = 0.5 * a0 * h * h
    # Solve boundary conditions at u=1 for (c3, c4, c5)
    rhs0 = d - c1 - c2
    rhs1 = v1 * h - c1 - 2.0 * c2
    rhs2 = a1 * h * h - 2.0 * c2
    c3 = 10.0 * rhs0 - 4.0 * rhs1 + 0.5 * rhs2
    c4 = -15.0 * rhs0 + 7.0 * rhs1 - rhs2
    c5 = 6.0 * rhs0 - 3.0 * rhs1 + 0.5 * rhs2
    pos = c0 + c1 * u + c2 * u2 + c3 * u3 + c4 * u4 + c5 * u5
    vel = (c1 + 2.0 * c2 * u + 3.0 * c3 * u2 + 4.0 * c4 * u3 + 5.0 * c5 * u4) / max(1e-9, h)
    return pos, vel


def _solve_monotonic_clock(t_knots, s_knots, t_eval, *, ease=0.35, start_rest=True, end_rest=True):
    """Map time ``t_eval`` -> arc-length ``s`` with C2 quintic Hermite clock + 10-round monotonicity guard."""
    tk = np.asarray(t_knots, dtype=np.float64)
    sk = np.asarray(s_knots, dtype=np.float64)
    te = np.asarray(t_eval, dtype=np.float64)
    if len(tk) < 2 or sk[-1] <= 1e-12:
        return np.full_like(te, sk[0] if len(sk) else 0.0)
    if len(tk) == 2:
        span = max(1e-9, tk[1] - tk[0])
        if start_rest and end_rest:
            frac = push_curve(te - tk[0], span, ease * span, ease * span)
        elif start_rest:
            frac = push_curve(te - tk[0], span, ease * span, 0.0)
        elif end_rest:
            frac = push_curve(te - tk[0], span, 0.0, ease * span)
        else:
            frac = np.clip((te - tk[0]) / span, 0.0, 1.0)
        return sk[0] + (sk[1] - sk[0]) * frac

    m = len(tk) - 1
    dt = np.maximum(1e-6, np.diff(tk))
    ds = np.maximum(0.0, np.diff(sk))
    seg_v = ds / dt

    # Initial knot velocities (harmonic/average, clamped to 2.0x / 2.4x segment speed)
    v = np.zeros(len(tk), dtype=np.float64)
    v[0] = 0.0 if start_rest else seg_v[0]
    v[-1] = 0.0 if end_rest else seg_v[-1]
    for i in range(1, len(tk) - 1):
        v_raw = 0.5 * (seg_v[i - 1] + seg_v[i])
        cap_lo = 2.4 if (i == 1 and start_rest) else 2.0
        cap_hi = 2.4 if (i == len(tk) - 2 and end_rest) else 2.0
        v_cap = min(cap_lo * seg_v[i - 1], cap_hi * seg_v[i])
        v[i] = min(max(0.0, v_raw), v_cap)

    a = np.zeros(len(tk), dtype=np.float64)
    for i in range(1, len(tk) - 1):
        a[i] = (seg_v[i] - seg_v[i - 1]) / max(1e-6, 0.5 * (dt[i - 1] + dt[i]))

    # 10-round monotonicity guard (halves interior gain for 8 rounds, zeroes on rounds 8-9)
    u_probe = np.linspace(0.0, 1.0, 24)
    for rnd in range(10):
        bad = False
        for j in range(m):
            _p, vel = _quintic_hermite(ds[j], dt[j], v[j], a[j], v[j + 1], a[j + 1], u_probe)
            if float(vel.min()) < -1e-6:
                bad = True
                if rnd < 8:
                    v[j] *= 0.5
                    v[j + 1] *= 0.5
                    a[j] *= 0.5
                    a[j + 1] *= 0.5
                else:
                    if j > 0:
                        v[j] = min(v[j], seg_v[j])
                        a[j] = 0.0
                    if j + 1 < len(tk) - 1:
                        v[j + 1] = min(v[j + 1], seg_v[j])
                        a[j + 1] = 0.0
        if not bad:
            break

    out = np.zeros_like(te, dtype=np.float64)
    out[te <= tk[0]] = sk[0]
    out[te >= tk[-1]] = sk[-1]
    for j in range(m):
        mask = (te > tk[j]) & (te <= tk[j + 1])
        if np.any(mask):
            u = (te[mask] - tk[j]) / dt[j]
            pos, _vel = _quintic_hermite(ds[j], dt[j], v[j], a[j], v[j + 1], a[j + 1], u)
            out[mask] = sk[j] + np.clip(pos, 0.0, ds[j])
    return out


def solve_course(marks, t_eval, *, arm_pivot=None):
    """Spatial-temporal decoupled C2 path solver with hold & reversal auto-stops (N, 3)."""
    if not marks:
        return np.zeros((len(t_eval), 3), dtype=np.float64), []

    # Expand explicit hold_s into paired stationary marks so holds achieve exact rest.
    expanded = []
    hold_spans = []
    for mk in marks:
        t0 = float(mk["t"])
        pos = np.asarray(mk["position"], dtype=np.float64)
        ease = float(mk.get("ease", 0.35))
        hold_s = max(0.0, float(mk.get("hold_s", 0.0)))
        expanded.append((t0, pos, ease))
        if hold_s > 1e-6:
            expanded.append((t0 + hold_s, pos.copy(), ease))
    expanded.sort(key=lambda item: item[0])

    # Split into runs on exact holds (|dp| < 1e-9) and sharp reversals (dot < -0.87 |p||q|).
    runs = []
    cur = [expanded[0]]
    for i in range(1, len(expanded)):
        t_i, p_i, e_i = expanded[i]
        t_prev, p_prev, _ = cur[-1]
        if t_i <= t_prev + 1e-9:
            continue
        dp = p_i - p_prev
        if float(np.linalg.norm(dp)) < 1e-9:
            if len(cur) >= 2:
                runs.append((cur, True, True))
            hold_spans.append((t_prev, t_i))
            cur = [(t_i, p_i, e_i)]
            continue
        if len(cur) >= 2:
            d_prev = cur[-1][1] - cur[-2][1]
            n1 = float(np.linalg.norm(d_prev))
            n2 = float(np.linalg.norm(dp))
            if n1 > 1e-9 and n2 > 1e-9:
                cos_ang = float(np.dot(d_prev, dp)) / (n1 * n2)
                if cos_ang < REVERSAL_COS:
                    runs.append((cur, True, True))
                    cur = [cur[-1], (t_i, p_i, e_i)]
                    continue
        cur.append((t_i, p_i, e_i))
    if len(cur) >= 2:
        runs.append((cur, True, True))

    te = np.asarray(t_eval, dtype=np.float64)
    out = np.repeat(expanded[0][1][None, :], len(te), axis=0)
    if not runs:
        return out, hold_spans

    # Hold position at last mark after final run; coast only when marks extend outside range.
    t_first = expanded[0][0]
    t_last = expanded[-1][0]
    out[te <= t_first] = expanded[0][1]
    out[te >= t_last] = expanded[-1][1]

    pivot = np.asarray(arm_pivot, dtype=np.float64) if arm_pivot is not None else None

    for run_pts, s_rest, e_rest in runs:
        tk = np.array([p[0] for p in run_pts], dtype=np.float64)
        pk = np.array([p[1] for p in run_pts], dtype=np.float64)
        ease_val = float(run_pts[0][2])
        mask = (te >= tk[0]) & (te <= tk[-1])
        if not np.any(mask):
            continue
        tm = te[mask]

        if pivot is not None:
            # Spherical arm coordinates: (unwrapped_pan_rad, tilt_rad, reach_m)
            rel = pk - pivot[None, :]
            reach = np.maximum(1e-4, np.linalg.norm(rel, axis=-1))
            pan = np.unwrap(np.arctan2(rel[:, 1], rel[:, 0]))
            tilt = np.arcsin(np.clip(rel[:, 2] / reach, -0.9999, 0.9999))
            sph = np.stack([pan, tilt, reach], axis=-1)
            # Chord length in physical arc meters
            seg_d = np.linalg.norm(np.diff(pk, axis=0), axis=-1)
            sk = np.concatenate([[0.0], np.cumsum(seg_d)])
            s_q = _solve_monotonic_clock(tk, sk, tm, ease=ease_val, start_rest=s_rest, end_rest=e_rest)
            M = _solve_natural_cubic_spline(sk, sph)
            sph_q = _eval_cubic_spline(sk, sph, M, s_q)
            r_q = np.maximum(1e-4, sph_q[:, 2])
            cp = np.cos(sph_q[:, 1])
            out[mask] = pivot[None, :] + np.stack([
                r_q * cp * np.cos(sph_q[:, 0]),
                r_q * cp * np.sin(sph_q[:, 0]),
                r_q * np.sin(sph_q[:, 1]),
            ], axis=-1)
        else:
            seg_d = np.linalg.norm(np.diff(pk, axis=0), axis=-1)
            sk = np.concatenate([[0.0], np.cumsum(seg_d)])
            s_q = _solve_monotonic_clock(tk, sk, tm, ease=ease_val, start_rest=s_rest, end_rest=e_rest)
            M = _solve_natural_cubic_spline(sk, pk)
            out[mask] = _eval_cubic_spline(sk, pk, M, s_q)

        # Fill gaps between runs (holds) with the run's end position
        gap_mask = te > tk[-1]
        out[gap_mask] = pk[-1]

    return out, hold_spans


# ---------------------------------------------------------------------------
# Follow / Trail tracking (with operator reaction lag on TRAIL)
# ---------------------------------------------------------------------------
def _tent_smooth_1d(arr, dt, reach_s):
    """Symmetric normalized tent filter of half-width ``reach_s``."""
    half = max(1, int(round(reach_s / max(1e-6, dt))))
    if half <= 1 or len(arr) < 3:
        return arr.copy()
    k = np.arange(-half, half + 1, dtype=np.float64)
    w = np.maximum(0.0, 1.0 - np.abs(k) / float(half + 1))
    w /= np.sum(w)
    pad_mode = "edge"
    if arr.ndim == 1:
        padded = np.pad(arr, half, mode=pad_mode)
        return np.convolve(padded, w, mode="valid")
    out = np.empty_like(arr)
    for ax in range(arr.shape[1]):
        padded = np.pad(arr[:, ax], half, mode=pad_mode)
        out[:, ax] = np.convolve(padded, w, mode="valid")
    return out


def solve_follow_or_trail(target_pos, t_eval, *, mode="FOLLOW", offset=(0.0, -4.5, 1.6), support="SHOULDER"):
    """Compute weighted camera path following or trailing a target trajectory ``(N, 3)``."""
    tgt = np.asarray(target_pos, dtype=np.float64)
    off = np.asarray(offset, dtype=np.float64)
    dt = float(t_eval[1] - t_eval[0]) if len(t_eval) > 1 else (1.0 / SOLVER_RATE_HZ)
    is_vehicle = str(support).upper() in {"VEHICLE", "ARM_CAR"}
    reach = 0.12 if is_vehicle else 0.70

    if str(mode).upper() == "FOLLOW":
        return _tent_smooth_1d(tgt, dt, reach) + off[None, :]

    # TRAIL mode: operator lags behind heading change so the camera swings wide on turns.
    vel = np.gradient(tgt, dt, axis=0)
    speed_xy = np.hypot(vel[:, 0], vel[:, 1])
    heading = np.zeros(len(tgt), dtype=np.float64)
    last_h = math.atan2(-off[1], -off[0]) if math.hypot(off[0], off[1]) > 1e-4 else 0.5 * math.pi
    for i in range(len(tgt)):
        if speed_xy[i] > 0.12:
            last_h = math.atan2(vel[i, 1], vel[i, 0])
        heading[i] = last_h
    heading = np.unwrap(heading)

    react_s = 0.0 if is_vehicle else TRAIL_REACTION_S
    smooth_s = 0.10 if is_vehicle else TRAIL_SMOOTH_S
    lag_steps = min(max(0, len(heading) - 1), int(round(react_s / max(1e-6, dt))))
    if lag_steps > 0:
        heading_lag = np.concatenate([np.full(lag_steps, heading[0]), heading[:-lag_steps]])
    else:
        heading_lag = heading
    heading_smooth = _tent_smooth_1d(heading_lag, dt, smooth_s)

    # Rotate offset's horizontal components into delayed travel heading frame.
    dist_xy = math.hypot(off[0], off[1])
    side_ang = math.atan2(off[0], -off[1]) if dist_xy > 1e-5 else 0.0
    cam_ang = heading_smooth + math.pi + side_ang
    pos = np.empty_like(tgt)
    pos[:, 0] = tgt[:, 0] + dist_xy * np.cos(cam_ang)
    pos[:, 1] = tgt[:, 1] + dist_xy * np.sin(cam_ang)
    pos[:, 2] = tgt[:, 2] + off[2]
    return _tent_smooth_1d(pos, dt, reach)


# ---------------------------------------------------------------------------
# Aim, Late Settle, Overshooting Whip Pans, Diopter Focus Pull & Log Zoom
# ---------------------------------------------------------------------------
def direction_to_yaw_pitch(vec):
    """Map world Z-up direction vectors ``(N, 3)`` -> ``(unwrapped_yaw_rad, pitch_rad)``."""
    v = np.asarray(vec, dtype=np.float64)
    horiz = np.hypot(v[:, 0], v[:, 1])
    yaw = np.unwrap(np.arctan2(v[:, 1], v[:, 0]))
    pitch = np.arctan2(v[:, 2], np.maximum(1e-9, horiz))
    return yaw, np.clip(pitch, -math.radians(89.0), math.radians(89.0))


def _unwrap_angle_near(target, ref):
    return ref + ((target - ref + math.pi) % (2.0 * math.pi) - math.pi)


def solve_aim_and_whips(eye_pos, marks, whips, t_eval, *, head_late_s=0.15, fallback_target=None):
    """Solve decoupled aim ``(yaw_rad, pitch_rad, focus_dist_m)`` with late settle & overshooting whips."""
    te = np.asarray(t_eval, dtype=np.float64)
    n = len(te)

    # Collect aim marks (applying late_looks settle lag to final aim mark).
    aim_marks = []
    for mk in marks or ():
        if mk.get("look_at") is not None:
            aim_marks.append((float(mk["t"]), np.asarray(mk["look_at"], dtype=np.float64)))
            hs = max(0.0, float(mk.get("hold_s", 0.0)))
            if hs > 1e-6:
                aim_marks.append((float(mk["t"]) + hs, np.asarray(mk["look_at"], dtype=np.float64)))
    aim_marks.sort(key=lambda item: item[0])

    if fallback_target is not None and not aim_marks:
        look_pts = np.asarray(fallback_target, dtype=np.float64)
        if look_pts.ndim == 1:
            look_pts = np.repeat(look_pts[None, :], n, axis=0)
    elif aim_marks:
        if len(aim_marks) >= 2 and head_late_s > 1e-6:
            t_last, p_last = aim_marks[-1]
            aim_marks[-1] = (t_last + float(head_late_s), p_last)
        tk = np.array([m[0] for m in aim_marks], dtype=np.float64)
        pk = np.array([m[1] for m in aim_marks], dtype=np.float64)
        # Solve look_at trajectory cleanly via decoupled C2 course
        look_marks = [{"t": float(t), "position": p.tolist(), "ease": 0.35} for t, p in zip(tk, pk)]
        look_pts, _ = solve_course(look_marks, te)
    else:
        look_pts = np.zeros((n, 3), dtype=np.float64)

    diff = look_pts - eye_pos
    aim_dist = np.maximum(0.05, np.linalg.norm(diff, axis=-1))
    yaw, pitch = direction_to_yaw_pitch(diff)

    whip_events = []
    for wh in sorted(whips or (), key=lambda w: float(w["at_s"])):
        t0 = float(wh["at_s"])
        dur = max(0.05, float(wh.get("duration_s", 0.35)))
        kind = str(wh.get("kind", "WHIP")).upper()
        settle_s = 0.0 if kind == "PAN" else max(0.0, float(wh.get("settle_s", 0.5)))
        overshoot_deg = 0.0 if kind == "PAN" else float(wh.get("overshoot_deg", 0.7))
        tgt = np.asarray(wh["look_at"], dtype=np.float64)

        idx0 = int(np.clip(np.searchsorted(te, t0), 0, n - 1))
        y_start = float(yaw[idx0])
        p_start = float(pitch[idx0])
        d_start = float(aim_dist[idx0])

        # Compute target yaw/pitch dynamically from eye_pos at every sample after t0
        vec_t = tgt[None, :] - eye_pos
        d_tgt = np.maximum(0.05, np.linalg.norm(vec_t, axis=-1))
        y_tgt_raw, p_tgt_arr = direction_to_yaw_pitch(vec_t)
        # Unwrap target yaw cleanly relative to y_start
        y_shift = _unwrap_angle_near(float(y_tgt_raw[idx0]), y_start) - float(y_tgt_raw[idx0])
        y_tgt_arr = y_tgt_raw + y_shift
        turn_deg = math.degrees(float(y_tgt_arr[idx0]) - y_start)

        m_after = te >= t0
        x = te[m_after] - t0
        if kind == "PAN":
            u_pan = push_curve(x, dur, 0.35 * dur, 0.35 * dur)
            u_tilt = u_pan
            over_rad = np.zeros_like(u_pan)
        else:
            # BloodGrip whip law: fast pan catch + asynchronous tilt + signed overshoot settling back
            u_pan = push_curve(x, dur, 0.34 * dur, 0.50 * dur)
            tilt_span = dur + settle_s
            u_tilt = push_curve(x, tilt_span, 0.42 * tilt_span, 0.45 * tilt_span)
            back = push_curve(x - 0.65 * dur, max(0.05, settle_s), 0.40 * max(0.05, settle_s), 0.45 * max(0.05, settle_s))
            sign_scale = max(-1.0, min(1.0, turn_deg / 3.0))
            over_rad = math.radians(overshoot_deg * sign_scale) * u_pan * (1.0 - back)

        yaw[m_after] = y_start + (y_tgt_arr[m_after] - y_start) * u_pan + over_rad
        pitch[m_after] = p_start + (p_tgt_arr[m_after] - p_start) * u_tilt
        # Whip/pan also carries focus smoothly to the new target in diopter space
        di0 = 1.0 / max(0.05, d_start)
        di1 = 1.0 / np.maximum(0.05, d_tgt[m_after])
        aim_dist[m_after] = 1.0 / np.maximum(1e-5, di0 + (di1 - di0) * u_pan)
        whip_events.append({
            "at_s": t0, "duration_s": dur, "settle_s": settle_s, "kind": kind, "turn_deg": turn_deg,
        })

    return yaw, pitch, aim_dist, whip_events


def solve_focus_diopter(aim_dist, marks, pulls, t_eval, *, resolved_pull_targets=None):
    """Interpolate camera focus distance linearly in optical diopter space (``1 / d``)."""
    te = np.asarray(t_eval, dtype=np.float64)
    dist = np.maximum(0.05, np.asarray(aim_dist, dtype=np.float64).copy())

    # Apply mark-level explicit focus_m overrides if any.
    mark_focus = [(float(mk["t"]), float(mk["focus_m"])) for mk in (marks or ()) if mk.get("focus_m") is not None]
    if len(mark_focus) == 1:
        dist[:] = max(0.05, mark_focus[0][1])
    elif len(mark_focus) >= 2:
        mark_focus.sort(key=lambda item: item[0])
        for i in range(len(mark_focus) - 1):
            t0, d0 = mark_focus[i]
            t1, d1 = mark_focus[i + 1]
            span = max(1e-6, t1 - t0)
            m = (te >= t0) & (te <= t1)
            u = push_curve(te[m] - t0, span, 0.4 * span, 0.4 * span)
            di = (1.0 / max(0.05, d0)) * (1.0 - u) + (1.0 / max(0.05, d1)) * u
            dist[m] = 1.0 / np.maximum(1e-5, di)
        dist[te < mark_focus[0][0]] = max(0.05, mark_focus[0][1])
        dist[te > mark_focus[-1][0]] = max(0.05, mark_focus[-1][1])

    # Explicit focus pulls (diopter-linear with 0.4*L symmetric ease).
    resolved = resolved_pull_targets or {}
    for idx, pl in enumerate(sorted(pulls or (), key=lambda p: float(p["at_s"]))):
        t0 = float(pl["at_s"])
        dur = max(0.05, float(pl.get("duration_s", 0.6)))
        i0 = int(np.clip(np.searchsorted(te, t0), 0, len(te) - 1))
        d_start = float(dist[i0])
        di_start = 1.0 / max(0.05, d_start)
        m_after = te >= t0
        u = push_curve(te[m_after] - t0, dur, 0.4 * dur, 0.4 * dur)
        if idx in resolved:
            d_tgt = np.maximum(0.05, np.asarray(resolved[idx], dtype=np.float64)[m_after])
            di_tgt = 1.0 / d_tgt
        else:
            d_end = max(0.05, float(pl.get("focus_m") or d_start))
            di_tgt = 1.0 / d_end
        dist[m_after] = 1.0 / np.maximum(1e-5, di_start + (di_tgt - di_start) * u)
    return np.maximum(0.05, dist)


def solve_zoom_log(marks, zooms, t_eval, *, base_focal_mm=35.0):
    """Interpolate focal length in log-focal space ``ln(mm)`` for perceptually uniform zoom rate."""
    te = np.asarray(t_eval, dtype=np.float64)
    log_f = np.full(len(te), math.log(max(6.0, float(base_focal_mm))), dtype=np.float64)

    mk_focals = [(float(mk["t"]), float(mk["focal_mm"])) for mk in (marks or ()) if mk.get("focal_mm") is not None]
    if len(mk_focals) == 1:
        log_f[:] = math.log(max(6.0, mk_focals[0][1]))
    elif len(mk_focals) >= 2:
        mk_focals.sort(key=lambda item: item[0])
        log_f[te <= mk_focals[0][0]] = math.log(max(6.0, mk_focals[0][1]))
        for i in range(len(mk_focals) - 1):
            t0, f0 = mk_focals[i]
            t1, f1 = mk_focals[i + 1]
            span = max(1e-6, t1 - t0)
            m = (te >= t0) & (te <= t1)
            u = push_curve(te[m] - t0, span, 0.35 * span, 0.35 * span)
            log_f[m] = math.log(max(6.0, f0)) * (1.0 - u) + math.log(max(6.0, f1)) * u
        log_f[te >= mk_focals[-1][0]] = math.log(max(6.0, mk_focals[-1][1]))

    for zm in sorted(zooms or (), key=lambda z: float(z["at_s"])):
        t0 = float(zm["at_s"])
        dur = max(0.05, float(zm.get("duration_s", 1.0)))
        f_tgt = max(6.0, float(zm["focal_mm"]))
        i0 = int(np.clip(np.searchsorted(te, t0), 0, len(te) - 1))
        lf0 = float(log_f[i0])
        lf1 = math.log(f_tgt)
        m_after = te >= t0
        u = push_curve(te[m_after] - t0, dur, 0.35 * dur, 0.35 * dur)
        log_f[m_after] = lf0 + (lf1 - lf0) * u

    return np.exp(log_f)


def solve_roll_deg(marks, t_eval):
    """Solve planned camera roll angle in degrees across marks."""
    te = np.asarray(t_eval, dtype=np.float64)
    roll = np.zeros(len(te), dtype=np.float64)
    pts = [(float(mk["t"]), float(mk.get("roll_deg", 0.0))) for mk in (marks or ())]
    if not pts:
        return roll
    pts.sort(key=lambda item: item[0])
    roll[te <= pts[0][0]] = pts[0][1]
    for i in range(len(pts) - 1):
        t0, r0 = pts[i]
        t1, r1 = pts[i + 1]
        span = max(1e-6, t1 - t0)
        m = (te >= t0) & (te <= t1)
        u = push_curve(te[m] - t0, span, 0.35 * span, 0.35 * span)
        roll[m] = r0 + (r1 - r0) * u
    roll[te >= pts[-1][0]] = pts[-1][1]
    return roll


# ---------------------------------------------------------------------------
# Physical Support Dynamics Engine (120 Hz, 2nd-order sub-stepped spring)
# ---------------------------------------------------------------------------
def _spring_integrate(target, dt, hz, damping):
    """Sub-stepped semi-implicit 2nd-order damped spring (exact stability for any ``hz``)."""
    tgt = np.asarray(target, dtype=np.float64)
    if hz <= 1e-4 or len(tgt) < 2:
        return tgt.copy()
    omega = 2.0 * math.pi * float(hz)
    zeta = max(0.05, min(1.5, float(damping)))
    substeps = max(1, int(math.ceil(omega * dt / 0.12)))
    h = dt / float(substeps)
    c_damp = 2.0 * zeta * omega
    k_stiff = omega * omega

    out = np.empty_like(tgt)
    x = tgt[0].copy()
    v = np.zeros_like(x)
    out[0] = x
    for i in range(1, len(tgt)):
        g = tgt[i]
        for _ in range(substeps):
            a = k_stiff * (g - x) - c_damp * v
            v = v + a * h
            x = x + v * h
        out[i] = x
    return out


def _one_pole_lowpass(arr, dt, tau_s):
    """Causal 1st-order exponential low-pass filter with time constant ``tau_s``."""
    x = np.asarray(arr, dtype=np.float64)
    if tau_s <= 1e-6 or len(x) < 2:
        return x.copy()
    alpha = dt / (float(tau_s) + dt)
    out = np.empty_like(x)
    y = x[0].copy()
    out[0] = y
    for i in range(1, len(x)):
        y = y + alpha * (x[i] - y)
        out[i] = y
    return out


def _mass_scaling(support, camera_mass_kg):
    """BloodGrip-style mass scaling ``Weight.of``: heavier rigs swing slower with less tremor."""
    prof = SUPPORT_PROFILES[support]
    usual = float(prof["usual_mass_kg"])
    cap = float(prof["mass_cap"])
    kg = usual if camera_mass_kg is None else float(camera_mass_kg)
    m = max(max(0.1, 1.0 / cap), min(cap, kg / max(0.1, usual)))
    return {
        "swing": m,
        "ring": max(0.4, min(2.2, m ** -0.5)),
        "knock": m ** -0.35,
        "tremor": m ** -0.5,
    }


def _cadence_hz(speed_mps):
    """Biomechanically saturated stride cadence (Hz) matching human walk -> run transition."""
    v = np.maximum(0.0, np.asarray(speed_mps, dtype=np.float64))
    # Stride length shortens smoothly below 1.23 m/s; cadence saturates smoothly above 1.86 Hz.
    stride = np.where(v < 1.23, 0.48 + 0.56 * (v / 1.23), 1.04 + 0.34 * np.sqrt(np.maximum(0.0, v - 1.23)))
    nat = np.where(v > 0.08, v / np.maximum(0.25, stride), 0.0)
    return np.minimum(1.86, nat) + 1.3 * np.tanh(np.maximum(nat - 1.86, 0.0) / 1.3)


def _synth_spectral(t_arr, freqs_hz, amps, rng):
    """Deterministic inharmonic multi-band spectral synthesis (pure NumPy, zero external data)."""
    out = np.zeros(len(t_arr), dtype=np.float64)
    for f, a in zip(freqs_hz, amps):
        out += float(a) * np.sin(2.0 * math.pi * float(f) * t_arr + rng.phase())
    return out


def _compute_support_deltas(
    t_arr,
    pos_plan,
    yaw_plan,
    pitch_plan,
    support,
    operator_cfg,
    whip_events,
):
    """Compute physical camera-body perturbations ``(d_loc_cam_m, d_rot_rad, footsteps)`` at 120 Hz.

    ``d_loc_cam_m`` is ``(N, 3)`` in camera-local ``(right, up, forward)`` meters.
    ``d_rot_rad`` is ``(N, 3)`` in ``(pitch, yaw, roll)`` radians.
    """
    n = len(t_arr)
    dt = float(t_arr[1] - t_arr[0]) if n > 1 else (1.0 / SOLVER_RATE_HZ)
    sup = str(support).upper()
    prof = SUPPORT_PROFILES[sup]
    give = prof["give"]
    cat = prof["category"]

    op = operator_cfg or {}
    shake = float(op.get("shake", 1.0))
    w_breath = float(op.get("breath", 1.0))
    w_steps = float(op.get("steps", 1.0))
    w_resp = float(op.get("response", 1.0))
    w_trem = float(op.get("tremor", 1.0))
    manner = str(op.get("manner", "STEADY")).upper()
    rough_mult = 1.45 if manner == "LOOSE" else 1.0
    ms = _mass_scaling(sup, op.get("camera_mass_kg"))
    rng = SplitMix64(int(op.get("seed", 42)) ^ (zlib.crc32(sup.encode("ascii")) & 0xFFFFFFFF))

    d_loc = np.zeros((n, 3), dtype=np.float64)
    d_rot = np.zeros((n, 3), dtype=np.float64)
    footsteps = []

    if sup in ("VIRTUAL", "LOCK") or shake <= 1e-6:
        return d_loc, d_rot, footsteps

    # World velocity, acceleration & camera-local projection
    vel = np.gradient(pos_plan, dt, axis=0)
    acc = np.gradient(vel, dt, axis=0)
    speed = np.linalg.norm(vel, axis=-1)
    speed_xy = np.hypot(vel[:, 0], vel[:, 1])

    # Camera forward / right / up basis from planned yaw & pitch
    cp = np.cos(pitch_plan)
    fwd = np.stack([cp * np.cos(yaw_plan), cp * np.sin(yaw_plan), np.sin(pitch_plan)], axis=-1)
    right_raw = np.stack([np.sin(yaw_plan), -np.cos(yaw_plan), np.zeros(n)], axis=-1)
    right = right_raw / np.maximum(1e-9, np.linalg.norm(right_raw, axis=-1, keepdims=True))
    up = np.cross(right, fwd)

    a_right = np.sum(acc * right, axis=-1)
    a_up = np.sum(acc * up, axis=-1)
    a_fwd = np.sum(acc * fwd, axis=-1)
    # Lateral cornering acceleration perpendicular to horizontal velocity
    v_hat_x = np.where(speed_xy > 0.1, vel[:, 0] / np.maximum(0.1, speed_xy), right[:, 1])
    v_hat_y = np.where(speed_xy > 0.1, vel[:, 1] / np.maximum(0.1, speed_xy), -right[:, 0])
    # Left-normal in XY: (-vy, vx) -> positive a_lat = turning left
    a_lat = -v_hat_y * acc[:, 0] + v_hat_x * acc[:, 1]

    # --- Layer 1: Mechanical / inertial response (flex, drag, behind lag, nod, lean) ---
    spring_hz = float(give["hz"]) * ms["ring"]
    spring_damp = float(give["damping"])
    g_inv = 1.0 / 9.81

    # Behind lag on longitudinal travel + inertial flex against acceleration
    loc_resp_in = np.stack([
        -float(give["flex"]) * ms["swing"] * np.tanh(a_right * g_inv),
        -float(give["flex"]) * 0.7 * ms["swing"] * np.tanh(a_up * g_inv),
        -float(give["drag"]) * ms["swing"] * np.tanh(a_fwd * g_inv),
    ], axis=-1)
    if float(give["behind_s"]) > 1e-4:
        vel_lag = _one_pole_lowpass(vel, dt, float(give["behind_s"]))
        lag_mult = 0.14 if cat == "FLOATING" else 0.42
        lag_err = (vel_lag - vel) * min(0.22, float(give["behind_s"]) * lag_mult)
        loc_resp_in[:, 0] += np.sum(lag_err * right, axis=-1) * 0.30
        loc_resp_in[:, 2] += np.sum(lag_err * fwd, axis=-1) * 0.40

    nod_rad = math.radians(float(give["nod"])) * np.tanh(a_fwd * g_inv)
    lean_rad = math.radians(float(give["lean"])) * np.tanh(a_right * g_inv)
    # Braking catch multiplier when decelerating strongly along view axis
    braking = np.where(a_fwd < -1.5, 1.35, 1.0)
    rot_resp_in = np.stack([
        -nod_rad * braking * ms["knock"],
        np.zeros(n),
        lean_rad * ms["knock"],
    ], axis=-1)

    loc_resp = _spring_integrate(loc_resp_in, dt, spring_hz, spring_damp)
    rot_resp = _spring_integrate(rot_resp_in, dt, spring_hz, spring_damp)

    # Whip-pan subtle dip on carried rigs
    if cat in ("CARRIED", "FLOATING") and whip_events:
        dip_scale = 1.0 if cat == "CARRIED" else 0.35
        for wh in whip_events:
            if wh["kind"] == "WHIP":
                u = (t_arr - wh["at_s"]) / max(0.05, wh["duration_s"])
                env = np.where((u >= 0.0) & (u <= 1.0), np.sin(math.pi * np.clip(u, 0.0, 1.0)) ** 2, 0.0)
                rot_resp[:, 0] -= math.radians(WHIP_DIP_DEG * dip_scale) * env

    d_loc += (shake * w_resp) * loc_resp
    d_rot += (shake * w_resp) * rot_resp

    # --- Layer 2: Carried & Floating operator breathing, wandering & cadence-locked steps ---
    if cat in ("CARRIED", "FLOATING"):
        step_sc = float(give["step_scale"]) * rough_mult * ms["knock"]
        breath_sc = float(give["breath_scale"]) * rough_mult

        # Exertion ("winded"): 4 s low-pass on running speed boosts breathing amplitude & rate
        exert = _one_pole_lowpass(np.clip((speed_xy - 1.5) / 3.0, 0.0, 1.0), dt, 4.0)
        b_rate = 0.24 + 0.28 * exert
        b_phase = np.cumsum(2.0 * math.pi * b_rate * dt) + rng.phase()
        breath_amp = (1.0 + 1.15 * exert) * breath_sc
        # Standing / subtle 3-mode wandering sway [0.11, 0.19, 0.34] Hz
        wand_x = _synth_spectral(t_arr, (0.11, 0.19, 0.34), (0.0045, 0.0028, 0.0014), rng) * breath_sc
        wand_y = _synth_spectral(t_arr, (0.13, 0.23, 0.37), (0.0024, 0.0016, 0.0009), rng) * breath_sc
        wand_yaw = _synth_spectral(t_arr, (0.11, 0.19, 0.34), (0.0045, 0.0032, 0.0016), rng) * breath_sc

        loc_breath = np.stack([
            wand_x,
            0.0042 * breath_amp * np.sin(b_phase) + wand_y,
            0.0018 * breath_amp * np.cos(b_phase),
        ], axis=-1)
        rot_breath = np.stack([
            math.radians(0.28) * breath_amp * np.sin(b_phase + 0.35),
            wand_yaw,
            math.radians(0.18) * breath_amp * np.cos(b_phase * 0.5 + 0.8),
        ], axis=-1)

        # Cadence-saturated gait oscillator + walk->run crossfade over [1.75, 2.45] m/s
        cad = _cadence_hz(speed_xy)
        step_count = np.cumsum(cad * dt)  # 1.0 per individual footstep
        step_rad = math.pi * step_count  # pi per step -> 2*pi per full L+R stride

        run_mix = np.clip((speed_xy - 1.75) / (2.45 - 1.75), 0.0, 1.0)
        run_mix = run_mix * run_mix * (3.0 - 2.0 * run_mix)
        cross_norm = 1.0 / np.hypot(run_mix, 1.0 - run_mix)

        walk_env = np.where(speed_xy > 0.12, np.minimum(1.0, (speed_xy / 1.4) ** 0.9), 0.0)
        walk_rot_env = np.where(speed_xy > 0.12, np.minimum(1.0, (speed_xy / 1.4) ** 0.35), 0.0)
        run_env = np.sqrt(np.maximum(0.0, speed_xy) / 2.8)

        # Vertical bob peaks twice per stride (cos(2*step_rad)), lateral sway once per stride (sin(step_rad))
        bob = -np.cos(2.0 * step_rad) - 0.18 * np.cos(4.0 * step_rad + 0.4)
        sway = np.sin(step_rad) + 0.12 * np.sin(3.0 * step_rad)
        heel_impact = np.exp(-12.0 * (np.sin(step_rad) ** 2)) - 0.25

        walk_loc_amp = 0.024 * walk_env * (1.0 - run_mix) * cross_norm
        run_loc_amp = 0.048 * run_env * run_mix * cross_norm
        tot_loc_amp = (walk_loc_amp + run_loc_amp) * step_sc

        walk_rot_amp = math.radians(1.45) * walk_rot_env * (1.0 - run_mix) * cross_norm
        run_rot_amp = math.radians(2.85) * run_env * run_mix * cross_norm
        tot_rot_amp = (walk_rot_amp + run_rot_amp) * step_sc

        loc_steps = np.stack([
            0.55 * tot_loc_amp * sway,
            tot_loc_amp * bob,
            0.22 * tot_loc_amp * np.sin(2.0 * step_rad + 0.5),
        ], axis=-1)
        rot_steps = np.stack([
            0.75 * tot_rot_amp * (0.65 * bob + 0.35 * heel_impact),
            0.50 * tot_rot_amp * sway,
            0.60 * tot_rot_amp * np.cos(step_rad),
        ], axis=-1)

        # Floating supports (Steadicam / Gimbal) low-pass isolate carried operator motion at ~2.2 Hz
        if cat == "FLOATING" and float(give["isolation_hz"]) > 0.1:
            iso_tau = 1.0 / (2.0 * math.pi * float(give["isolation_hz"]))
            loc_steps = _one_pole_lowpass(loc_steps, dt, iso_tau)
            rot_steps = _one_pole_lowpass(rot_steps, dt, iso_tau * 1.4)
            rot_steps[:, 2] *= 0.35  # motorized/gimbal horizon stabilization

        d_loc += (shake * w_breath) * loc_breath + (shake * w_steps) * loc_steps
        d_rot += (shake * w_breath) * rot_breath + (shake * w_steps) * rot_steps

        # Extract synced footstep events at integer crossings of step_count (only while moving)
        step_floor = np.floor(step_count).astype(np.int64)
        crossings = np.nonzero(np.diff(step_floor) > 0)[0] + 1
        last_step_pos = None
        for idx in crossings:
            sp = float(speed_xy[idx])
            if sp < 0.25:
                continue
            p_now = pos_plan[idx, :2]
            if last_step_pos is not None and float(np.linalg.norm(p_now - last_step_pos)) <= 0.25:
                continue
            last_step_pos = p_now.copy()
            s_num = int(step_floor[idx])
            footsteps.append({
                "at_s": round(float(t_arr[idx]), 4),
                "foot": "LEFT" if (s_num % 2 == 1) else "RIGHT",
                "gait": "RUN" if sp >= 2.1 else "WALK",
                "speed_mps": round(sp, 3),
            })

    # --- Layer 3: Mounted / Vehicle / Aerial rumble, hover drift & FPV lookahead banking ---
    if float(give["rumble_hz"]) > 0.1 and (float(give["rumble_pos"]) > 0.0 or float(give["rumble_rot"]) > 0.0):
        rhz = float(give["rumble_hz"])
        modes = (0.29 * rhz, 0.47 * rhz, 0.74 * rhz, 1.0 * rhz, 1.46 * rhz)
        m_amps = (0.38, 0.26, 0.18, 0.11, 0.07)
        if cat == "VEHICLE":
            # Speed-coupled road power law (v^0.9 below 14.5 m/s, sqrt(v) above)
            road_pos_env = np.where(speed < 14.5, (speed / 14.5) ** 0.9, np.sqrt(speed / 14.5))
            road_rot_env = np.where(speed < 14.5, (speed / 14.5) ** 0.4, 1.0)
        elif cat == "AERIAL":
            road_pos_env = 0.35 + 0.65 * np.minimum(1.0, speed / 12.0)
            road_rot_env = road_pos_env
        else:
            road_pos_env = np.minimum(1.0, speed / 1.5)
            road_rot_env = road_pos_env

        rp = float(give["rumble_pos"]) * ms["knock"]
        rr = math.radians(float(give["rumble_rot"])) * ms["knock"]
        loc_rumble = np.stack([
            0.45 * rp * road_pos_env * _synth_spectral(t_arr, modes, m_amps, rng),
            rp * road_pos_env * _synth_spectral(t_arr, modes, m_amps, rng),
            0.35 * rp * road_pos_env * _synth_spectral(t_arr, modes, m_amps, rng),
        ], axis=-1)
        rot_rumble = np.stack([
            rr * road_rot_env * _synth_spectral(t_arr, modes, m_amps, rng),
            0.35 * rr * road_rot_env * _synth_spectral(t_arr, modes, m_amps, rng),
            0.70 * rr * road_rot_env * _synth_spectral(t_arr, modes, m_amps, rng),
        ], axis=-1)
        d_loc += shake * loc_rumble
        d_rot += shake * rot_rumble

    # Drone gentle atmospheric hover drift (band-limited 0.05..0.45 Hz)
    if cat == "AERIAL":
        h_scale = 0.048 if sup == "DRONE" else 0.018
        loc_hover = np.stack([
            h_scale * _synth_spectral(t_arr, (0.07, 0.16, 0.31), (0.55, 0.30, 0.15), rng),
            0.75 * h_scale * _synth_spectral(t_arr, (0.09, 0.21, 0.39), (0.55, 0.30, 0.15), rng),
            0.85 * h_scale * _synth_spectral(t_arr, (0.06, 0.14, 0.27), (0.55, 0.30, 0.15), rng),
        ], axis=-1)
        d_loc += (shake * w_breath) * loc_hover

    # FPV acrobatic lookahead banking: atan(a_lat / g) smoothed with 3-pass symmetric pilot lookahead
    if bool(give["banks"]):
        bank_raw = np.arctan(np.clip(a_lat / 9.81, -2.5, 2.5))
        bank_smooth = bank_raw
        for _ in range(3):
            bank_smooth = _tent_smooth_1d(bank_smooth, dt, FPV_LOOKAHEAD_S / 3.0)
        # Positive left turn (a_lat > 0) banks camera left (negative roll in right-hand camera frame)
        d_rot[:, 2] -= bank_smooth * w_resp

    # --- Layer 4: High-frequency micro-tremor ---
    trem_sc = float(give["tremor_scale"]) * ms["tremor"] * rough_mult
    if trem_sc > 1e-4 and w_trem > 1e-4:
        tf = (5.4, 7.8, 10.9, 14.3)
        ta = (0.42, 0.30, 0.18, 0.10)
        rot_trem = math.radians(0.085 * trem_sc) * np.stack([
            _synth_spectral(t_arr, tf, ta, rng),
            _synth_spectral(t_arr, tf, ta, rng),
            0.6 * _synth_spectral(t_arr, tf, ta, rng),
        ], axis=-1)
        d_rot += (shake * w_trem) * rot_trem

    return d_loc, d_rot, footsteps


# ---------------------------------------------------------------------------
# Camera Pose Assembly (Blender Z-up continuous gimbal-free Euler XYZ)
# ---------------------------------------------------------------------------
def yaw_pitch_roll_to_euler_xyz(yaw_rad, pitch_rad, roll_rad):
    """Convert camera aim ``(yaw, pitch, roll)`` in Blender Z-up to continuous unwrapped Euler XYZ ``(N, 3)``."""
    yaw = np.asarray(yaw_rad, dtype=np.float64)
    pitch = np.clip(np.asarray(pitch_rad, dtype=np.float64), -math.radians(89.5), math.radians(89.5))
    roll = np.asarray(roll_rad, dtype=np.float64)
    n = len(yaw)
    eulers = np.zeros((n, 3), dtype=np.float64)
    prev = None

    for i in range(n):
        cy, sy = math.cos(float(yaw[i])), math.sin(float(yaw[i]))
        cp, sp = math.cos(float(pitch[i])), math.sin(float(pitch[i]))
        cr, sr = math.cos(float(roll[i])), math.sin(float(roll[i]))

        # Camera forward (-Z), base right (+X), base up (+Y)
        fx, fy, fz = cp * cy, cp * sy, sp
        r0x, r0y, r0z = sy, -cy, 0.0
        # up0 = cross(r0, f)
        u0x = r0y * fz - r0z * fy
        u0y = r0z * fx - r0x * fz
        u0z = r0x * fy - r0y * fx

        # Apply camera roll clockwise about view axis f
        rx = cr * r0x - sr * u0x
        ry = cr * r0y - sr * u0y
        rz = cr * r0z - sr * u0z
        ux = sr * r0x + cr * u0x
        uy = sr * r0y + cr * u0y
        uz = sr * r0z + cr * u0z
        bx, by, bz = -fx, -fy, -fz

        # Columns of R = [r, u, b] -> M[2, 0] = rz, M[2, 1] = uz, M[2, 2] = bz, M[1, 0] = ry, M[0, 0] = rx
        sb = max(-1.0, min(1.0, -rz))
        b1 = math.asin(sb)
        if abs(math.cos(b1)) > 1e-6:
            a1 = math.atan2(uz, bz)
            c1 = math.atan2(ry, rx)
            b2 = math.pi - b1
            a2 = a1 + math.pi
            c2 = c1 + math.pi
        else:
            a1 = math.atan2(-by, uy)
            c1 = 0.0
            a2, b2, c2 = a1, b1, c1

        if prev is None:
            cand = (a1, b1, c1)
        else:
            def _wrap3(triple):
                return tuple(_unwrap_angle_near(triple[k], prev[k]) for k in range(3))
            w1 = _wrap3((a1, b1, c1))
            w2 = _wrap3((a2, b2, c2))
            d1 = sum((w1[k] - prev[k]) ** 2 for k in range(3))
            d2 = sum((w2[k] - prev[k]) ** 2 for k in range(3))
            cand = w1 if d1 <= d2 else w2
        eulers[i] = cand
        prev = cand

    return eulers


def compute_framing_camera_pose(
    subject_base_xyz,
    *,
    subject_height_m=1.75,
    subject_forward_xy=(0.0, -1.0),
    framing="MEDIUM",
    focal_mm=35.0,
    gate_width_mm=36.0,
    gate_height_mm=None,
    sensor_fit="AUTO",
    squeeze=1.0,
    aspect_ratio=16.0 / 9.0,
    azimuth_deg=None,
    foreground_base_xyz=None,
):
    """Compute exact thin-lens camera position, look-at point, and 3D focus distance for declarative shot sizing."""
    raw_key = str(framing or "MEDIUM").upper()
    f_key = FRAMING_ALIASES.get(raw_key, raw_key)
    if f_key not in FRAMING_PROFILES:
        raise ValueError(f"Unknown framing size {framing!r}; expected one of {tuple(FRAMING_PROFILES.keys())}")
    prof = FRAMING_PROFILES[f_key]
    h_subj = max(0.25, float(subject_height_m))
    h_frame = max(0.12, h_subj * float(prof["frame_height_ratio"]))
    ar = max(0.25, float(aspect_ratio))
    gw = max(1.0, float(gate_width_mm))
    fit = str(sensor_fit or "AUTO").upper()
    if fit == "VERTICAL":
        gate_h = max(1.0, float(gate_height_mm) if gate_height_mm is not None else gw)
    elif fit == "HORIZONTAL":
        gate_h = max(1.0, gw / ar)
    else:  # Blender AUTO: sensor_width spans the larger image dimension
        gate_h = max(1.0, (gw / ar) if ar >= 1.0 else gw)
    dist = max(0.45, (h_frame * float(focal_mm)) / gate_h)

    bx, by, bz = float(subject_base_xyz[0]), float(subject_base_xyz[1]), float(subject_base_xyz[2])
    aim_z = bz + h_subj * float(prof["aim_z_ratio"])

    if f_key == "OVER_SHOULDER" and foreground_base_xyz is not None:
        fgx, fgy, fgz = float(foreground_base_xyz[0]), float(foreground_base_xyz[1]), float(foreground_base_xyz[2])
        vx, vy = fgx - bx, fgy - by
        vn = math.hypot(vx, vy)
        if vn > 1e-4:
            ux, uy = vx / vn, vy / vn
            rx, ry = uy, -ux
            side_sign = 1.0 if (azimuth_deg is None or float(azimuth_deg) >= 0.0) else -1.0
            cam_pos = [
                round(fgx + ux * max(0.65, dist * 0.45) + side_sign * rx * 0.36, 4),
                round(fgy + uy * max(0.65, dist * 0.45) + side_sign * ry * 0.36, 4),
                round(aim_z + 0.04, 4),
            ]
        else:
            cam_pos = [round(bx, 4), round(by - dist, 4), round(aim_z + 0.04, 4)]
    else:
        fx, fy = float(subject_forward_xy[0]), float(subject_forward_xy[1])
        fn = math.hypot(fx, fy)
        if fn < 1e-6:
            fx, fy = 0.0, -1.0
        else:
            fx, fy = fx / fn, fy / fn
        az = math.radians(float(prof["azimuth_deg"] if azimuth_deg is None else azimuth_deg))
        ca, sa = math.cos(az), math.sin(az)
        dir_x = fx * ca - fy * sa
        dir_y = fx * sa + fy * ca
        cam_pos = [round(bx + dir_x * dist, 4), round(by + dir_y * dist, 4), round(aim_z + (0.04 if f_key != "WIDE" else 0.18), 4)]

    look_at = [round(bx, 4), round(by, 4), round(aim_z, 4)]
    focus_3d = math.dist(cam_pos, look_at)
    return {
        "framing": f_key,
        "camera_position": cam_pos,
        "look_at": look_at,
        "focus_m": round(max(0.15, focus_3d), 4),
        "frame_height_m": round(h_frame, 4),
        "gate_height_mm": round(gate_h, 3),
        "squeeze": float(squeeze),
    }


def _apply_kerb_smoothing(pos_plan, dt, *, tau_s=0.22):
    """Smooth localized kerb-scale vertical step impulses while preserving intentional booms and exact endpoints."""
    out = np.asarray(pos_plan, dtype=np.float64).copy()
    n = len(out)
    if n < 7:
        return out
    z = out[:, 2]
    dz_dt = np.gradient(z, dt)
    d2z = np.abs(np.gradient(dz_dt, dt))
    # Trigger ONLY on localized sharp vertical impulses (kerb step corners: high velocity AND sharp vertical accel)
    impulse = (np.abs(dz_dt) >= 0.45) & (d2z >= 6.0)
    if not np.any(impulse):
        return out

    # Zero-phase forward-backward smoothing with edge padding so boundary bias vanishes
    pad = max(4, int(round(3.0 * tau_s / max(1e-6, dt))))
    z_pad = np.pad(z, pad, mode="edge")
    z_f = _one_pole_lowpass(z_pad, dt, tau_s)
    z_b = _one_pole_lowpass(z_f[::-1], dt, tau_s)[::-1]
    z_smooth = z_b[pad : pad + n]

    # Localized smooth cosine blend mask around detected kerb impulses (strictly 0.0 at endpoints z[0], z[-1])
    win_r = max(2, int(round(2.0 * tau_s / max(1e-6, dt))))
    mask = np.zeros(n, dtype=np.float64)
    for idx in np.nonzero(impulse)[0]:
        lo = max(0, int(idx) - win_r)
        hi = min(n - 1, int(idx) + win_r)
        span = np.arange(lo, hi + 1)
        dist = np.abs(span - idx) / max(1.0, float(win_r))
        w = 0.5 * (1.0 + np.cos(math.pi * np.clip(dist, 0.0, 1.0)))
        mask[span] = np.maximum(mask[span], w)

    taper = min(max(2, int(round(0.08 / max(1e-6, dt)))), n // 4)
    if taper >= 2:
        ramp = np.linspace(0.0, 1.0, taper)
        mask[:taper] *= ramp
        mask[-taper:] *= ramp[::-1]
    mask[0] = 0.0
    mask[-1] = 0.0

    out[:, 2] = z + mask * (z_smooth - z)
    return out


# ---------------------------------------------------------------------------
# Top-Level Shot Compiler (with Mid-Shot Pass Handoffs)
# ---------------------------------------------------------------------------
def compile_weighted_shot(
    shot_spec,
    *,
    fps=24.0,
    frame_start=1,
    target_trajectory=None,
    resolved_pull_targets=None,
):
    """Compile a declarative weighted shot at 120 Hz and sample clean frame-rate curves.

    Returns a dictionary with dense 120 Hz ``trace`` (for 96 Hz+ auditing), ``frames`` arrays
    (``positions``, ``eulers_xyz``, ``focals_mm``, ``focus_m``), ``footsteps``, ``plan_trace``,
    ``legs``, and ``metadata``.
    """
    support0 = str(shot_spec.get("support") or "SHOULDER").upper()
    if support0 not in SUPPORT_PROFILES:
        raise ValueError(f"Unknown camera support {support0!r}")
    fps_val = max(1.0, float(fps))
    marks = list(shot_spec.get("marks") or [])
    passes = sorted(list(shot_spec.get("passes") or []), key=lambda p: float(p["at_s"]))
    whips = list(shot_spec.get("whips") or [])
    pulls = list(shot_spec.get("pulls") or [])
    zooms = list(shot_spec.get("zooms") or [])
    op_cfg = dict(shot_spec.get("operator") or {})
    if "seed" not in op_cfg and shot_spec.get("seed") is not None:
        op_cfg["seed"] = int(shot_spec["seed"])
    follow_mode = str(shot_spec.get("follow_mode") or "NONE").upper()
    arm_cfg = shot_spec.get("arm")
    if arm_cfg and passes:
        raise ValueError("Spherical arm/orbit shots cannot be combined with mid-shot support passes")

    # Determine shot duration
    t_end = shot_spec.get("duration_s")
    if t_end is None:
        cands = [0.0]
        for mk in marks:
            cands.append(float(mk["t"]) + max(0.0, float(mk.get("hold_s", 0.0))))
        for ps in passes:
            cands.append(float(ps["at_s"]) + float(ps.get("over_s", 0.5)) + 0.5)
        for wh in whips:
            cands.append(float(wh["at_s"]) + float(wh.get("duration_s", 0.35)) + float(wh.get("settle_s", 0.5)))
        for pl in pulls:
            cands.append(float(pl["at_s"]) + float(pl.get("duration_s", 0.6)))
        for zm in zooms:
            cands.append(float(zm["at_s"]) + float(zm.get("duration_s", 1.0)))
        if target_trajectory is not None and len(target_trajectory) > 1:
            cands.append((len(target_trajectory) - 1) / fps_val)
        t_end = max(1.0, max(cands))
    t_end = max(0.2, float(t_end))

    n_dense = max(12, int(round(t_end * SOLVER_RATE_HZ)) + 1)
    t_dense = np.linspace(0.0, t_end, n_dense, dtype=np.float64)

    # Resolve base lens & gate
    lens_kit = shot_spec.get("lens_kit")
    if lens_kit:
        lk = str(lens_kit).upper()
        if lk not in LENS_KITS:
            raise ValueError(f"Unknown lens_kit {lens_kit!r}")
        base_focal = float(shot_spec.get("focal_mm") or LENS_KITS[lk]["default_focal_mm"])
        if shot_spec.get("snap_focal", True):
            base_focal = snap_focal_to_kit(lk, base_focal)
        gate_w = float(LENS_KITS[lk]["gate_width_mm"])
    else:
        base_focal = float(shot_spec.get("focal_mm") or 35.0)
        gate_w = 36.0

    # Solve planned camera position
    hold_spans = []
    aim_z_off = float(shot_spec.get("aim_z_offset") or 0.0)
    if follow_mode in ("FOLLOW", "TRAIL") and target_trajectory is not None:
        tgt_arr = np.asarray(target_trajectory, dtype=np.float64)
        t_tgt = np.linspace(0.0, t_end, len(tgt_arr), dtype=np.float64)
        tgt_dense = np.stack([np.interp(t_dense, t_tgt, tgt_arr[:, ax]) for ax in range(3)], axis=-1)
        off = tuple(shot_spec.get("follow_offset") or (0.0, -4.5, 1.6))
        pos_plan = solve_follow_or_trail(tgt_dense, t_dense, mode=follow_mode, offset=off, support=support0)
        fallback_look = tgt_dense + np.array([0.0, 0.0, aim_z_off], dtype=np.float64)[None, :]
    else:
        if not marks:
            marks = [
                {"t": 0.0, "position": [0.0, -5.0, 1.6], "look_at": [0.0, 0.0, 1.2]},
                {"t": t_end, "position": [0.0, -2.5, 1.6], "look_at": [0.0, 0.0, 1.2]},
            ]
        arm_pivot = arm_cfg.get("pivot") if isinstance(arm_cfg, dict) else None
        pos_plan, hold_spans = solve_course(marks, t_dense, arm_pivot=arm_pivot)
        fallback_look = None
        if target_trajectory is not None:
            tgt_arr = np.asarray(target_trajectory, dtype=np.float64)
            t_tgt = np.linspace(0.0, t_end, len(tgt_arr), dtype=np.float64)
            fallback_look = np.stack([np.interp(t_dense, t_tgt, tgt_arr[:, ax]) for ax in range(3)], axis=-1)
            if abs(aim_z_off) > 1e-6:
                fallback_look = fallback_look + np.array([0.0, 0.0, aim_z_off], dtype=np.float64)[None, :]

    # Gentle kerb/step vertical lift on low-slung/Trinity rigs (including mid-shot passes or explicit kerb_smooth=True)
    kerb_opt = shot_spec.get("kerb_smooth")
    any_pass_kerb = any(bool(SUPPORT_PROFILES.get(str(ps.get("support", "")).upper(), {}).get("give", {}).get("kerb_smooth", False)) for ps in passes)
    do_kerb = (bool(SUPPORT_PROFILES[support0]["give"].get("kerb_smooth", False)) or any_pass_kerb) if kerb_opt is None else bool(kerb_opt)
    if do_kerb:
        pos_plan = _apply_kerb_smoothing(pos_plan, float(t_dense[1] - t_dense[0]))

    # Decoupled aim, whip pans, diopter focus pulls, log zooms, planned roll
    late_s = shot_spec.get("head_late_s")
    if late_s is None:
        late_s = float(SUPPORT_PROFILES[support0]["head_late_s"])
    yaw_plan, pitch_plan, aim_dist, whip_events = solve_aim_and_whips(
        pos_plan, marks, whips, t_dense, head_late_s=float(late_s), fallback_target=fallback_look,
    )

    # Resample any resolved dynamic pull targets (1D distance or 3D world XYZ) to exact camera-to-target distance
    dense_pull_targets = {}
    if resolved_pull_targets:
        for idx, arr in resolved_pull_targets.items():
            a = np.asarray(arr, dtype=np.float64)
            t_a = np.linspace(0.0, t_end, len(a), dtype=np.float64)
            if a.ndim == 2 and a.shape[1] == 3:
                pt_dense = np.stack([np.interp(t_dense, t_a, a[:, ax]) for ax in range(3)], axis=-1)
                dense_pull_targets[idx] = np.maximum(0.05, np.linalg.norm(pt_dense - pos_plan, axis=-1))
            else:
                dense_pull_targets[idx] = np.maximum(0.05, np.interp(t_dense, t_a, a))

    focus_dense = solve_focus_diopter(aim_dist, marks, pulls, t_dense, resolved_pull_targets=dense_pull_targets)
    focal_dense = solve_zoom_log(marks, zooms, t_dense, base_focal_mm=base_focal)
    roll_plan = np.radians(solve_roll_deg(marks, t_dense))

    # Build support legs for mid-shot handoffs (pass)
    legs = [{"t_start": 0.0, "t_end": t_end, "support": support0, "over_s": 0.0, "manner": op_cfg.get("manner", "STEADY"), "camera_mass_kg": op_cfg.get("camera_mass_kg")}]
    for ps in passes:
        at_s = max(0.05, min(t_end - 0.05, float(ps["at_s"])))
        if at_s <= legs[-1]["t_start"] + 0.05:
            continue
        legs[-1]["t_end"] = at_s
        legs.append({
            "t_start": at_s,
            "t_end": t_end,
            "support": str(ps["support"]).upper(),
            "over_s": max(0.05, float(ps.get("over_s", 0.5))),
            "manner": str(ps.get("manner") or op_cfg.get("manner", "STEADY")).upper(),
            "camera_mass_kg": ps.get("camera_mass_kg", op_cfg.get("camera_mass_kg")),
        })

    # Simulate each leg on extended window (LEAD_S pre-roll + TAIL_S post-roll) and crossfade body deltas
    d_loc_total = np.zeros((n_dense, 3), dtype=np.float64)
    d_rot_total = np.zeros((n_dense, 3), dtype=np.float64)
    all_footsteps = []
    dt_dense = float(t_dense[1] - t_dense[0])

    # Compute smooth crossfade weights per leg
    leg_weights = np.zeros((len(legs), n_dense), dtype=np.float64)
    for li, leg in enumerate(legs):
        w = np.ones(n_dense, dtype=np.float64)
        if li > 0:
            over = float(leg["over_s"])
            t0 = float(leg["t_start"])
            w *= push_curve(t_dense - (t0 - 0.5 * over), over, 0.35 * over, 0.35 * over)
        if li + 1 < len(legs):
            over_n = float(legs[li + 1]["over_s"])
            t1 = float(legs[li + 1]["t_start"])
            w *= (1.0 - push_curve(t_dense - (t1 - 0.5 * over_n), over_n, 0.35 * over_n, 0.35 * over_n))
        leg_weights[li] = w
    w_sum = np.maximum(1e-9, np.sum(leg_weights, axis=0))
    leg_weights /= w_sum[None, :]

    for li, leg in enumerate(legs):
        leg_sup = leg["support"]
        leg_op = dict(op_cfg)
        leg_op["manner"] = leg["manner"]
        if leg.get("camera_mass_kg") is not None:
            leg_op["camera_mass_kg"] = leg["camera_mass_kg"]
        leg_op["seed"] = int(op_cfg.get("seed", 42)) + li * 7919

        # Pre-roll / post-roll padding so spring & lowpass settle cleanly before handoff
        pad_pre = int(round(HANDOFF_LEAD_S / dt_dense)) if len(legs) > 1 else 0
        pad_post = int(round(HANDOFF_TAIL_S / dt_dense)) if len(legs) > 1 else 0
        if pad_pre > 0 or pad_post > 0:
            t_pad = np.concatenate([
                t_dense[0] - np.arange(pad_pre, 0, -1) * dt_dense,
                t_dense,
                t_dense[-1] + np.arange(1, pad_post + 1) * dt_dense,
            ])
            pos_pad = np.pad(pos_plan, ((pad_pre, pad_post), (0, 0)), mode="edge")
            yaw_pad = np.pad(yaw_plan, (pad_pre, pad_post), mode="edge")
            pitch_pad = np.pad(pitch_plan, (pad_pre, pad_post), mode="edge")
            dl_p, dr_p, fsteps_p = _compute_support_deltas(t_pad, pos_pad, yaw_pad, pitch_pad, leg_sup, leg_op, whip_events)
            dl = dl_p[pad_pre : pad_pre + n_dense]
            dr = dr_p[pad_pre : pad_pre + n_dense]
            fsteps = [fs for fs in fsteps_p if leg["t_start"] <= fs["at_s"] <= leg["t_end"]]
        else:
            dl, dr, fsteps = _compute_support_deltas(t_dense, pos_plan, yaw_plan, pitch_plan, leg_sup, leg_op, whip_events)

        d_loc_total += leg_weights[li][:, None] * dl
        d_rot_total += leg_weights[li][:, None] * dr
        for fs in fsteps:
            fs_copy = dict(fs)
            fs_copy["support"] = leg_sup
            fs_copy["frame"] = int(round(frame_start + fs["at_s"] * fps_val))
            all_footsteps.append(fs_copy)

    all_footsteps.sort(key=lambda item: item["at_s"])

    # Combine planned trajectory + physical body deltas in world Z-up
    cp = np.cos(pitch_plan)
    fwd = np.stack([cp * np.cos(yaw_plan), cp * np.sin(yaw_plan), np.sin(pitch_plan)], axis=-1)
    right_raw = np.stack([np.sin(yaw_plan), -np.cos(yaw_plan), np.zeros(n_dense)], axis=-1)
    right = right_raw / np.maximum(1e-9, np.linalg.norm(right_raw, axis=-1, keepdims=True))
    up = np.cross(right, fwd)

    pos_final = (
        pos_plan
        + d_loc_total[:, 0:1] * right
        + d_loc_total[:, 1:2] * up
        + d_loc_total[:, 2:3] * fwd
    )
    pitch_final = np.clip(pitch_plan + d_rot_total[:, 0], -math.radians(89.0), math.radians(89.0))
    yaw_final = yaw_plan + d_rot_total[:, 1]
    roll_final = roll_plan + d_rot_total[:, 2]

    euler_dense = yaw_pitch_roll_to_euler_xyz(yaw_final, pitch_final, roll_final)
    euler_plan_dense = yaw_pitch_roll_to_euler_xyz(yaw_plan, pitch_plan, roll_plan)

    # Sample exact integer timeline frames for Blender F-Curve baking
    n_frames = max(2, int(round(t_end * fps_val)) + 1)
    frame_nums = [int(frame_start) + i for i in range(n_frames)]
    t_frames = np.linspace(0.0, t_end, n_frames, dtype=np.float64)

    pos_frames = np.stack([np.interp(t_frames, t_dense, pos_final[:, ax]) for ax in range(3)], axis=-1)
    euler_frames = np.stack([np.interp(t_frames, t_dense, euler_dense[:, ax]) for ax in range(3)], axis=-1)
    focal_frames = np.interp(t_frames, t_dense, focal_dense)
    focus_frames = np.interp(t_frames, t_dense, focus_dense)

    return {
        "duration_s": round(t_end, 4),
        "fps": fps_val,
        "frame_start": int(frame_start),
        "frame_end": int(frame_nums[-1]),
        "frame_numbers": frame_nums,
        "gate_width_mm": gate_w,
        "lens_kit": str(lens_kit).upper() if lens_kit else None,
        "support": support0,
        "legs": legs,
        "hold_spans": hold_spans,
        "whip_events": whip_events,
        "footsteps": all_footsteps,
        "frames": {
            "positions": pos_frames,
            "eulers_xyz": euler_frames,
            "focals_mm": focal_frames,
            "focus_m": focus_frames,
        },
        "trace": {
            "t": t_dense,
            "positions": pos_final,
            "yaw_rad": yaw_final,
            "pitch_rad": pitch_final,
            "roll_rad": roll_final,
            "eulers_xyz": euler_dense,
            "focals_mm": focal_dense,
            "focus_m": focus_dense,
        },
        "plan_trace": {
            "t": t_dense,
            "positions": pos_plan,
            "yaw_rad": yaw_plan,
            "pitch_rad": pitch_plan,
            "roll_rad": roll_plan,
            "eulers_xyz": euler_plan_dense,
        },
    }
