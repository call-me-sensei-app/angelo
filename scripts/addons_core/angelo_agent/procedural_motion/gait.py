# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Ported & extended from Ajian Motion (MIT License, Copyright (c) 2026 Ajian Motion contributors / TY).
"""Pure-NumPy analytic humanoid gait controllers (walk, coordinated_run, sprint) with explicit foot contacts,
preserved 7 facial channels, seamless loop, in-place toggle, and curved-path travel."""

from functools import lru_cache
from math import pi

import numpy as np
from numpy import cos, sin

from .math_np import Rotation as R, cubic_spline, expit, ndtr, pchip_interp
from .rig import (
    B,
    I,
    T,
    Z,
    aim,
    align,
    blend,
    carry_digits,
    chain,
    dot,
    ids,
    mag,
    mv,
    pack,
    par,
    rad,
    swing,
    tr,
    turn,
    unit,
    vec,
)

# ---------------------------------------------------------------------------
# Motor primitives (motor.py + actor.py)
# ---------------------------------------------------------------------------

def diff(e):
    return np.gradient(e, axis=0) * 30.0


def un(v):
    return np.asarray(v)[..., None]


def delay(x, s):
    idx = np.arange(len(x), dtype=np.float64)
    return np.interp(idx - s * 30.0, idx, x)


def phase_cdf(t, mid, width):
    return ndtr((t - mid) * (2.5631 / max(width, 0.012)))


def step(t, start, end):
    x = np.clip((t - start) / (end - start), 0.0, 1.0)
    return x * x * x * (10.0 + x * (6.0 * x - 15.0))


def span(t, a, b, c, d):
    return step(t, a, b) - step(t, c, d)


def bump(t, x, s):
    return np.exp(-0.5 * ((t - x) / s) ** 2)


def soften(a, radius):
    return 0.5 * (a + np.sqrt(a * a + radius * radius))


def softmin(x, y, r=0.003):
    return x - soften(x - y, r)


def bipolar(t, mid, width, recoil=0.032, skew=0.21):
    w = width / (1.0 + 0.31 * skew)
    return (
        (1.0 - skew) * phase_cdf(t, mid - 0.09 * width, w * 0.82)
        + skew * phase_cdf(t, mid + 0.32 * width, 1.39 * w)
        + recoil * (bump(t, mid + 0.83 * width, 0.33 * width) - 0.46 * bump(t, mid + 1.52 * width, 0.36 * width))
    )


def arch(t, a, b, w1=0.35, w2=0.35):
    return bipolar(t, a, w1) - bipolar(t, b, w2)


def md(a, b, t):
    return a + (b - a) * t


def bound(s):
    return np.clip(s, 0.0, 1.0)


def val(key, x):
    return 2.0 * key + 0.9 * bound(x)


def armkey(s):
    return 7 if s == -1 else 33


def ik(j, A, goal, pole, basis1, basis2, margin=0.00008, soft=0.001):
    u = vec(j + 1)
    v = vec(j + 2)
    a = mag(u)
    b = mag(v)
    x = unit(goal - A)
    d = mag(goal - A)
    sp = softmin(d, a + b - margin, soft) if soft else np.minimum(d, a + b - margin)
    sp = np.maximum(sp, abs(a - b) + 0.001)
    p = (a * a - b * b + sp * sp) / (2.0 * sp)
    h = np.sqrt(np.maximum(1e-12, a * a - p * p))
    y = unit(pole - x * un(dot(pole, x)))
    mid = A + x * un(p) + y * un(h)
    end = A + x * un(sp)
    M1 = align(mv(basis1, u), mid - A) @ basis1
    M2 = align(mv(basis2, v), end - mid) @ basis2
    return M1, M2, mid, end


def hand_local(w):
    return (T[w + 1] + T[w + 4] + T[w + 7] + T[w + 10]) * 0.25 - T[w]


def hand_basis(w, direction, index):
    return swing(hand_local(w), T[w + 1] - T[w + 10], direction, index)


class Performer:
    def __init__(self, dur, seed, variant=False, version=4, hz=120):
        self.hz = hz
        self.n = round(dur * hz) + 1
        self.t = np.arange(self.n, dtype=np.float64) / hz
        self.z = self.t * 0.0
        self.rng = np.random.default_rng(seed)
        self.variant = variant
        self.version = version
        self.finger_response = version >= 3
        self.natural = float(version >= 1)
        self.D = {i: np.broadcast_to(I, (self.n, 3, 3)).copy() for i in [0] + ids}
        self.chest_lift = self.wave(0.88) * 0.67
        self.breath = np.sin(self.t * 2.0 * pi / 3.81 + self.rng.uniform(0.0, 6.28))
        self.hand = {s: 0.071 + 0.024 * self.wave(0.76) for s in (-1, 1)}
        self.aux = {}
        self.p = {}
        self.expression = None

    def wave(self, hz=1.0):
        omega = hz * pi * 2.0 * self.rng.uniform([0.32, 0.71, 1.2], [0.65, 1.14, 1.93])
        w = np.sin(self.t[:, None] * omega + self.rng.uniform(0.0, 6.283, 3))
        return (w @ np.array([0.78, 0.36, 0.14])) * self.natural

    def V(self, x=0.0, y=0.0, z=0.0):
        return aim(self.z + x, y, z)

    def A(self, x=0.0, y=0.0, z=0.0):
        return turn(self.z + x, y, z)

    def spine(self, x, y, z, hip, back, chest, head, neck=None):
        self.root = self.V(x, y, z)
        self.hip = tuple(self.z + f for f in hip)
        self.head = tuple(self.z + f for f in head)
        self.chest = tuple(self.z + f for f in chest)
        hp, hy, hr = self.hip
        cp, cy, cr = self.chest
        px, py, pr = self.head
        if neck is None:
            neck = (0.58 * cp + 0.28 * px + 0.77 + 0.32 * self.wave(1.1), 0.56 * cy + 0.44 * py, cr * 0.5 + pr * 0.47)
        for j, ang in zip([1, 2, 3, 4, 5], [self.hip, back, self.chest, neck, self.head]):
            self.D[j] = self.A(*ang)

    def feet(self, left, right, angs=None, poles=None):
        if angs is None:
            angs = [(0.0, -10.0, 1.0), (0.0, 10.0, -1.0)]
        if poles is None:
            poles = [-12.0, 12.0]
        self.goal_feet = [left, right]
        D = self.D
        for j, ank in zip([69, 83], self.goal_feet):
            delta = mv(D[1], vec(j))
            h = self.root + delta
            lmax = mag(vec(j + 1)) + mag(vec(j + 2)) - 0.0011
            ceil_y = ank[:, 1] - delta[:, 1] + np.sqrt(np.maximum(1e-4, lmax ** 2 - mag((h - ank)[:, [0, 2]]) ** 2))
            self.root[:, 1] = softmin(self.root[:, 1], ceil_y, 0.0047)
        self.p = chain(self.root, D)
        for j, ank, f, po in zip([69, 83], self.goal_feet, angs, poles):
            A_pos = self.p[j]
            y_ang = po + 0.31 * self.hip[1]
            pole = mv(self.A(y=y_ang), Z)
            D[j], D[j + 1], _, _ = ik(
                j, A_pos, ank, pole, self.A(y=y_ang), self.A(y=0.48 * y_ang + 0.52 * f[1]), margin=0.00025, soft=0.0
            )
            D[j + 2] = self.A(*f)
            D[j + 3] = D[j + 2]
        self.p = chain(self.root, D)

    def planted(self, gap=0.18, stagger=0.0, angle=10.0):
        self.feet(self.V(-gap / 2.0, 0.077, stagger / 2.0), self.V(gap / 2.0, 0.077, -stagger / 2.0),
                  [(0.0, -angle, 1.0), (0.0, angle, -1.0)])

    def shoulder(self, s, rise=0.0, reach=0.0):
        j = 7 if s == -1 else 33
        self.D[j - 1] = self.D[3] @ self.A(0.0, -s * reach, s * (rise + 0.42 * self.breath + 0.24 * self.wave(1.35)))
        self.p[j] = self.p[j - 1] + mv(self.D[j - 1], vec(j))
        return self.p[j]

    def fingers(self, s, curl=0.33, press=0.0, open_hand=0.0, flex_lag=0.0):
        j = 9 if s < 0 else 35
        c = bound(self.z + curl)
        for i in range(4):
            a = j + 1 + 3 * i
            g = (c + 0.018 * self.wave(1.6)) * (0.72 + i * 0.17)
            if flex_lag:
                g = delay(g, flex_lag * (i - 1) * 0.013)
            f0 = -s * ((9.0 + 20.0 * g) + press * 7.0 - 5.0 * open_hand)
            f1 = -s * ((3.0 + 43.0 * g) + press * 4.0 - 4.0 * open_hand)
            f2 = -s * (1.0 + 23.0 * g + press * 4.0)
            if flex_lag:
                f1 = delay(f1, 0.024 * flex_lag)
                f2 = delay(f2, 0.043 * flex_lag)
            tw = (i - 1.25) * (0.68 + open_hand * 2.45)
            self.D[a] = self.D[j] @ self.A(tw, 0.0, f0)
            self.D[a + 1] = self.D[a] @ self.A(0.0, 0.0, f1)
            self.D[a + 2] = self.D[a + 1] @ self.A(0.0, 0.0, f2)
        self.D[j + 13] = self.D[j] @ self.A(6.0 + open_hand * 8.0, -s * 6.0, s * (4.0 - press * 11.0))
        self.D[j + 14] = self.D[j + 13] @ self.A(2.0, -s * 6.0, -s * (3.0 + 4.0 * press))
        self.D[j + 15] = self.D[j + 14] @ self.A(0.0, 0.0, -s * (5.0 + press * 3.0))

    def free(self, s, ang=0.0, spread=0.0, bend=0.0, swivel=0.0, lift=0.0, forward=0.0, bias=0.0, hand=0.0,
             curl=0.32, weight=1.0):
        spread = spread + 3.6
        bias = bias + 0.65
        j = 7 if s < 0 else 33
        cp, cy, cr = self.chest
        self.shoulder(s, lift, forward)
        kin = self.natural
        lag = (delay(cy, 0.113) - cy) * kin
        tw = (cy * 0.93 + lag * 0.73) * weight
        w1 = 0.83 * self.wave(0.82) + 0.27 * self.wave(2.0) + 0.28 * self.breath
        u = ang + 0.71 * w1
        D = self.D
        D[j] = self.A(5.8 + u + 0.012 * diff(delay(cp, 0.12)) * kin, tw - s * (14.8 + swivel),
                      s * (-14.7 + spread + 0.46 * w1) + 0.37 * cr)
        D[j + 1] = self.A(-17.5 + delay(u, 0.052 * kin) - bend + 0.67 * w1, tw - s * (31.0 + swivel * 1.1) + lag * 0.45,
                          s * (-27.3 + spread + bias) + cr * 0.28)
        D[j + 2] = self.A(-3.5 + delay(u, 0.094 * kin) - bend * 0.74 + hand + w1,
                          tw - s * (22.5 + swivel) + lag * 0.68, s * (-24.1 + spread + bias) + cr * 0.34)
        wrist_rest = self.A(-5.3 + 2.0 * delay(w1, 0.04), -s * (3.7 + 1.05 * w1), s * (-2.8 + 1.17 * w1))
        D[j + 2] = D[j + 2] @ wrist_rest
        residual = self.finger_response
        dist = 0.021 * np.tanh(diff(u) / 23.0) + 0.043 * np.tanh(diff(cy) / 49.0) * s if residual else 0.0
        self.fingers(s, curl + 0.024 * w1 + dist, flex_lag=float(residual))

    def finish(self):
        self.p = chain(self.root, self.D)
        q = pack(self.D, self.n)
        return self.root, q


def _face(x, blinks, look=0.0, read=0.08, brow=0.11, talk=0.067, smile=0.312):
    b, z, t = x.breath, x.z, x.t
    blink = z.copy()
    for v in blinks:
        at = v if np.isscalar(v) else v[0]
        dis = 0.0 if np.isscalar(v) else v[1]
        blink = np.maximum(blink, span(t, at - 0.082, at, at + dis, at + 0.128 + dis))
    x.expression = np.stack(
        [blink, blink * 0.996, z + brow + 0.011 * b, z + look + 0.009 * x.wave(0.72),
         z + read, z + talk, z + smile + 0.011 * b],
        axis=1,
    )


# ---------------------------------------------------------------------------
# Foot articulation & locomotion (walk)
# ---------------------------------------------------------------------------

def _herm(keys, values, u):
    return pchip_interp(keys, values, np.clip(u, keys[0], keys[-1]))


@lru_cache(None)
def _solepart(s):
    return np.array(
        [[-0.064, 0.04, 0.0, 0.0], [-0.075, 0.023, 0.0, 0.0], [-0.075, -0.09, 0.0, 0.0],
         [-0.05, -0.104, -0.025, -0.035], [-0.05, -0.104, -0.017, -0.062]],
        dtype=np.float64,
    )


def floor_pitch(s, pitch, toe):
    return -np.min(np.stack([cos(rad * pitch), sin(rad * pitch), cos(rad * toe), sin(rad * toe)], axis=1)
                   @ _solepart(s).T, axis=1) + 0.00033


def rocker(s, ang, toe):
    p = rad * ang
    q = rad * toe
    heel = -0.019 * (1.0 - cos(p)) + 0.0752 * sin(p)
    ball = 0.09666 * (1.0 - cos(p)) + 0.05370 * sin(p) + 0.0518 * (1.0 - cos(q)) + 0.0215 * sin(q)
    return np.where(ang < 0.0, heel, ball)


def rollweight(u, r):
    return md(1.0 - span(u, 0.548, 0.815, 0.854, 0.965), 1.0 - span(u, 0.346, 0.571, 0.812, 0.923), r)


def footart(s, u, is_run, step_l):
    if not is_run:
        f = np.clip(0.58 + step_l * 0.65, 0.78, 1.14)
        a = f * _herm(
            [0.0, 0.036, 0.102, 0.337, 0.396, 0.45, 0.486, 0.51, 0.54, 0.569, 0.625, 0.68, 0.731, 0.796, 0.856, 0.937, 1.0],
            [-14.4, -7.0, 0.0, 0.0, 2.0, 8.82, 19.47, 29.63, 45.0, 54.0, 59.0, 50.0, 32.0, 10.0, -1.3, -13.0, -14.4],
            u,
        )
        b = f * _herm([0.0, 0.42, 0.48, 0.512, 0.54, 0.57, 0.592, 0.632, 0.662],
                      [0.0, 0.03, 0.92, 5.2, 15.8, 30.35, 39.0, 56.0, 58.0], u)
        ab = a - np.maximum(0.0, a - b) * (1.0 - step(u, 0.632, 0.676))
        lift = f * _herm(
            [0.0, 0.543, 0.561, 0.58, 0.60, 0.625, 0.68, 0.746, 0.802, 0.854, 0.91, 0.945, 0.962, 0.984, 1.0],
            [0.0, 0.0, 0.0036, 0.010, 0.017, 0.028, 0.051, 0.042, 0.022, 0.018, 0.01966, 0.01631, 0.01337, 0.0068, 0.0],
            u,
        )
        adv = cubic_spline(
            [0.542, 0.598, 0.655, 0.71, 0.764, 0.814, 0.86, 0.90, 0.937, 0.972, 1.0],
            [0.0, 0.026, 0.11, 0.261, 0.470, 0.655, 0.806, 0.90794, 0.9655, 0.9958, 1.0],
            np.maximum(0.542, u),
            bc_type="clamped",
        )
        flare = span(u, 0.55, 0.734, 0.825, 0.974)
    else:
        f = np.clip((step_l - 0.716) / 0.22, 0.0, 1.0)
        a = _herm(
            [0.0, 0.055, 0.142, 0.191, 0.25, 0.301, 0.335, 0.382, 0.48, 0.535, 0.64, 0.72, 0.815, 0.911, 0.967, 1.0],
            [-7.6, -0.5, 0.0, 2.7, 11.0, 24.0, 42.0, 58.0, 71.0, 74.0, 63.0, 38.0, 2.0, -14.0, -12.0, -7.6],
            u,
        )
        b = _herm([0.0, 0.21, 0.265, 0.304, 0.34, 0.382, 0.425], [0.0, 0.45, 1.5, 7.0, 19.0, 40.0, 59.0], u)
        ab = a - np.maximum(0.0, a - b) * (1.0 - step(u, 0.389, 0.478))
        lift = _herm(
            [0.0, 0.338, 0.38, 0.43, 0.54, 0.609, 0.684, 0.782, 0.845, 0.90, 0.958, 0.987, 1.0],
            [0.0, 0.0, 0.027, 0.066, 0.121 + 0.055 * f, 0.124 + 0.044 * f, 0.112 + 0.022 * f,
             0.087, 0.073, 0.0615, 0.0275, 0.006, 0.0],
            u,
        )
        adv = cubic_spline(
            [0.34, 0.42, 0.508, 0.587, 0.687, 0.765, 0.85, 0.913, 0.971, 1.0],
            [0.0, 0.026, 0.094, 0.212, 0.43, 0.611, 0.82, 0.93, 0.989, 1.0],
            np.maximum(0.34, u),
            bc_type="clamped",
        )
        flare = span(u, 0.36, 0.548, 0.718, 0.948)
    return a, ab, lift, adv, flare


def _walk_cadence(speed):
    return float(np.clip(1.89 + (0.606 if speed <= 1.2 else 1.041) * (speed - 1.2), 1.46, 2.21))


def _place_legs(x, legs):
    x.feet(*[o["ank"] for o in legs], angs=[(o["a"], o["yaw"], 0.0) for o in legs], poles=[o["pole"] for o in legs])
    for foot, o in zip([71, 85], legs):
        x.D[foot + 1] = x.A(o["b"], o["yaw"], 0.0)
    x.p = chain(x.root, x.D)


def _generate_walk(speed=1.18, duration=4.0, seed=342, hz=120):
    x = Performer(duration, seed, hz=hz)
    t = x.t
    rate = _walk_cadence(speed)
    step_l = speed / rate
    offset = 0.72
    beat = offset + t * rate * 0.5 + 0.0045 * sin(2.3 * t) + 0.0032 * sin(4.13 * t)
    phi = beat * 2.0 * pi
    legs = []
    contacts = []
    for s in (-1, 1):
        cycle = 2.0 * step_l
        u = (beat if s > 0 else beat + 0.5) % 1.0
        k = beat - u
        a, ab, lift, adv, flare = footart(s, u, False, step_l)
        yaw = s * (5.27 + 1.45 * flare + 0.47 * md(sin(3.27 * k), sin(3.27 * (k + 1.0)), adv))
        width = 0.054 + 0.0017 * md(cos(4.12 * k), cos(4.12 * (k + 1.0)), adv)
        z = (k + adv - offset) * cycle + step_l * 0.452
        dx = s * (width + 0.032 * flare)
        piv = rocker(s, a, ab) * rollweight(u, 0.0)
        ank = x.V(dx + piv * sin(rad * yaw), floor_pitch(s, a, ab) + lift, z + piv * cos(rad * yaw))
        legs.append(dict(ank=ank, a=a, b=ab, yaw=yaw, lift=lift, pole=yaw * 0.55 + s * (0.8 + flare * 2.43)))
        contacts.append(lift <= 0.0045)

    z_root = (beat - offset) * 2.0 * step_l - 0.0032 * sin(2.0 * phi - 0.25)
    h = (
        0.8736 - 0.01705 * cos(2.0 * phi - 0.25) + 0.0008 * sin(4.0 * phi - 1.04) + 0.00065 * sin(phi - 0.6)
        - (0.092 if step_l < 0.635 else 0.131) * (step_l - 0.635)
        - 0.072 * max(step_l - 0.635, 0.0) * cos(2.0 * phi - 0.012)
    )
    b = x.breath
    sw = x.wave(0.69)
    p1 = 2.0 * phi
    hip = (2.47 + 0.9 * sin(p1 - 0.78) + 0.28 * b, -7.47 * cos(phi - 0.047) - 0.6 * sin(p1 + 0.3),
           3.05 * sin(phi + 0.31) - 0.29 * sin(p1))
    chest = (2.41 + 0.56 * sin(p1 - 0.69) + 0.34 * b, 4.85 * cos(phi - 0.317) + 0.48 * sin(p1 + 0.25) + 0.76 * sw,
             -1.825 * sin(phi + 0.102))
    head = (1.2 + 0.57 * sin(p1 - 1.44) + 0.34 * b, 1.24 * cos(phi - 0.86) + 0.91 * sw + 1.24 * x.wave(0.51),
            -0.89 * sin(phi - 0.49) + 0.64 * sw)
    back = tuple(md(y0, z0, ratio) for y0, z0, ratio in zip(hip, chest, (0.61, 0.445, 0.46)))
    side = 0.024 * sin(phi - 0.136) + 0.0011 * sin(p1 - 0.62)
    x.spine(side + 0.0017 * sw, h + 0.00054 * b, z_root, hip, back, chest, head)
    _place_legs(x, legs)

    amp = 0.65 + 0.55 * step_l
    arm_sw = x.wave(0.74)
    for s in (-1, 1):
        j = armkey(s)
        u = phi if s > 0 else phi + pi
        q = (1.0 + 0.043 * s + 0.038 * x.wave(0.49) + 0.036 * arm_sw) * amp
        rise = s * 0.49 * arm_sw + 0.81 * sin(u + 0.47) + 0.38 * cos(2.0 * u - 0.44)
        reach = 2.6 - 4.24 * cos(u - 0.246) * q
        x.free(s, ang=0.11 * arm_sw, spread=1.80, bend=0.38 * arm_sw, lift=rise, forward=reach)
        ua = 3.97 + 14.64 * cos(u - 0.304) * q + 0.75 * sin(2.0 * u - 0.2)
        ba = 15.0 - 6.23 * cos(u - 0.02) + 0.84 * s + 1.46 * arm_sw + 0.79 * cos(2.0 * u + 0.28)
        lat = 17.94 + 1.61 * cos(u - 0.12) + 1.1 * sin(2.0 * u + 0.51) + 0.28 * s
        fa = 3.72 + 14.78 * q * cos(u - 0.502) - ba + 0.72 * sin(2.0 * u - 0.66)
        wa = 5.94 + 14.3 * q * cos(u - 0.695) - 0.876 * delay(ba, 0.043 * x.hz / 30.0) + 0.71 * sin(2.0 * u - 0.8)
        inward = 3.92 - 6.4 * cos(u - 0.372)
        arm = x.V(s * sin(lat * rad), -cos(lat * rad) * cos(ua * rad), -cos(lat * rad) * sin(ua * rad))
        fore = x.V(s * (0.196 - 0.066 * sin(-fa * rad)), -cos(fa * rad), -sin(fa * rad))
        palm = x.V(s * (0.172 - 0.099 * sin(-wa * rad)), -cos(wa * rad), -sin(wa * rad))
        tw_m = x.A(0.0, -s * inward, 0.0)
        fore = mv(tw_m, unit(fore))
        palm = mv(tw_m, unit(palm))
        U = x.A(ua, -s * 9.0, -s * 12.0)
        F = x.A(fa, -s * (14.0 + inward), -s * 31.0)
        idx = x.V(-s * (0.28 + 0.08 * arm_sw), sin(-wa * rad), cos(wa * rad))
        mats = [align(mv(U, vec(j + 1)), arm) @ U, align(mv(F, vec(j + 2)), fore) @ F, hand_basis(j + 2, palm, idx)]
        prev = x.D[j + 2].copy()
        for ii, m in enumerate(mats):
            x.D[j + ii] = m
        carry_digits(x.D, j + 2, prev)
    _face(x, [0.84, 3.346], look=0.023 * x.wave(0.62), read=0.11 + 0.058 * arch(t, 0.28, 1.46),
          brow=0.09, talk=0.069, smile=0.33 + 0.046 * x.wave(0.43))
    return x, np.column_stack(contacts)


# ---------------------------------------------------------------------------
# Coordinated run
# ---------------------------------------------------------------------------

def _run_wave(t):
    return 0.68 * sin(2.44 * t + 0.43) + 0.26 * sin(4.12 * t - 0.77) + 0.117 * cos(6.3 * t)


def _generate_run(speed=3.42, duration=4.0, seed=342, hz=120):
    x = Performer(duration, seed, hz=hz)
    x.breath = sin(1.537 * x.t + 0.89)
    rate = 3.01 + 0.445 * (speed - 3.42)
    stance = 0.604 - 0.073 * (speed - 3.42)
    beat = 0.155 + rate * x.t
    phase = pi * beat
    drift = _run_wave(x.t)
    intensity = bound((speed - 2.75) / 1.30)
    lead = 0.559 + 0.086 * intensity + 0.045 * drift
    t, length = x.t, speed / rate

    u = beat % 1.0
    half_air = (1.0 - stance) / (2.0 * rate)
    spring = sin(pi * bound(u / stance))
    support = -9.81 * half_air * stance / (rate * pi) * spring - 0.0083 * spring ** 2
    air = 0.5 * 9.81 * half_air ** 2 * (1.0 - 4.0 * ((u - stance) / (1.0 - stance) - 0.5) ** 2)
    h = 0.850 - 0.07 * (length - 1.098) + np.where(u <= stance, support, air) + 0.00094 * sin(1.56 * t + 0.27)
    lateral = 0.0147 * sin(phase + 0.406) + 0.00184 * sin(2.36 * t)
    forward = speed * t - 0.0062 * sin(2.0 * phase - 0.46)
    twice = 2.0 * phase
    hip = (7.4 + 0.96 * sin(twice - 0.69) + 0.24 * x.breath,
           -6.96 * cos(phase - 0.052) - 0.73 * sin(twice + 0.46), 3.54 * sin(phase + 0.48))
    chest = (7.8 + 0.91 * sin(twice - 0.69) + 0.34 * x.breath,
             (11.9 + 3.4 * intensity) * cos(phase + lead - 0.145) - 0.91 * sin(twice + 0.115) + 0.61 * drift,
             -2.91 * sin(phase + 0.31))
    head = (2.34 + 0.72 * sin(twice - 0.76) + 0.32 * x.breath,
            1.41 * cos(phase + lead - 0.54) + 0.91 * _run_wave(0.82 * t),
            -1.19 * sin(phase - 0.24) + 0.56 * drift)
    back = tuple(md(a0, b0, f) for a0, b0, f in zip(hip, chest, (0.61, 0.445, 0.46)))
    neck = (0.58 * chest[0] + 0.28 * head[0] + 0.77 + 0.32 * drift, md(chest[1], head[1], 0.44),
            0.5 * chest[2] + 0.47 * head[2])
    x.spine(lateral, h, forward, hip, back, chest, head, neck)

    feet = []
    contacts = []
    for side in (-1, 1):
        first = int(side < 0)
        k = 2.0 * np.floor((beat - first) / 2.0) + first
        elapsed = beat - k
        swg = bound((elapsed - stance) / (2.0 - stance))
        uf = 0.338 * bound(elapsed / stance) + 0.662 * swg
        angle, toe, lift, prog, flare = footart(side, uf, True, length)
        prog = bound(prog - 0.018 * bump(swg, 0.81, 0.096) * span(swg, 0.48, 0.70, 0.86, 1.0))
        lift = lift * (1.0 + 0.151 * bump(swg, 0.433, 0.233))
        x0, yaw0 = side * (0.041 + 0.0014 * sin(1.08 * k)), side * (4.04 + 0.49 * sin(1.17 * k))
        x1, yaw1 = side * (0.041 + 0.0014 * sin(1.08 * (k + 2.0))), side * (4.04 + 0.49 * sin(1.17 * (k + 2.0)))
        zf = (k + 0.5 * stance - 0.045 - beat[0] + 2.0 * prog) * length
        yaw = md(yaw0, yaw1, prog) + side * 1.28 * flare
        trn = yaw1 - yaw0
        arc = 2.0 * length * sin(0.5 * rad * trn) * prog * (1.0 - prog)
        out = side * (0.030 + 0.019 * np.abs(trn) / 55.0) * flare - 0.84 * arc
        mid = 0.5 * rad * (yaw0 + yaw1)
        piv = rocker(side, angle, toe) * rollweight(uf, 1.0)
        ank = x.V(md(x0, x1, prog) + out * cos(mid) + piv * sin(rad * yaw),
                  floor_pitch(side, angle, toe) + lift, zf - out * sin(mid) + piv * cos(rad * yaw))
        pole = 0.69 * yaw + side * (1.41 + 2.14 * flare)
        feet.append((ank, (angle, yaw, 0.0), pole, toe))
        contacts.append(elapsed <= stance)
    x.feet(*(f[0] for f in feet), angs=[f[1] for f in feet], poles=[f[2] for f in feet])
    for toe_j, (_, angles, _, pitch) in zip((72, 86), feet):
        x.D[toe_j] = x.A(pitch, angles[1])

    drive = speed / 3.42
    for side in (-1, 1):
        j = armkey(side)
        wv = _run_wave(0.89 * x.t + 0.73 * side)
        theta = phase + (pi if side < 0 else 0.0) + lead + side * 0.032 + 0.045 * wv
        amp = 1.0 + 0.019 * side + 0.037 * wv + 0.024 * drift
        reach = -cos(theta - 0.174)
        lift = side * 0.44 * drift + 0.9 * sin(theta + 0.73) + 0.42 * cos(2.0 * theta - 0.14) + 0.69 * reach
        x.D[j - 1] = x.D[3] @ x.A(0.0, -side * (1.2 + 4.76 * reach * amp), side * (lift + 0.42 * x.breath + 0.24 * wv))
        arm = 16.1 + 4.6 * intensity + (20.1 + 15.9 * drive) * cos(theta) * amp + 1.7 * sin(2.0 * theta + 0.57)
        bend = (88.6 + 5.8 * intensity - (9.85 + 3.77 * drive) * cos(theta + 0.108)
                + 7.86 * cos(2.0 * theta - 0.45) + 2.35 * sin(3.0 * theta + 0.55) + 1.68 * drift)
        outer = rad * (13.2 + 0.79 * intensity + 6.73 * reach - 1.94 * sin(theta + 0.1) - 1.57 * cos(2.0 * theta - 0.48))
        lat = np.clip(-0.13 - (0.44 + 0.085 * drive) * reach + 0.079 * sin(theta - 0.17) - 0.037 * sin(2.0 * theta - 0.67), -0.74, 0.41)
        plane = np.sqrt(1.0 - lat ** 2)
        c = (cos(bend * rad) - sin(outer) * lat) / (cos(outer) * plane)
        fore = arm - np.arccos(np.clip(c, -0.97, 0.97)) / rad
        wrist = rad * (fore - 1.5 - 5.2 * reach + 6.6 * sin(theta - 0.34))
        palm = np.clip(lat - 0.153 + 0.075 * sin(theta - 0.63), -0.81, 0.48)

        def _dir(p_rad, l_lat):
            dep = np.sqrt(1.0 - l_lat ** 2)
            return x.V(side * l_lat, -cos(p_rad) * dep, -sin(p_rad) * dep)

        for k_j, bs, goal in (
            (j, x.A(arm, -side * 12.0, -side * 13.0), _dir(arm * rad, sin(outer))),
            (j + 1, x.A(fore, -side * (16.0 - 21.0 * lat), -side * 30.0), _dir(fore * rad, lat)),
        ):
            x.D[k_j] = align(mv(bs, vec(k_j + 1)), goal) @ bs
        idx = x.V(-side * (0.595 + 0.088 * drift + 0.25 * sin(theta - 0.38)), -sin(wrist), cos(wrist))
        x.D[j + 2] = hand_basis(j + 2, _dir(wrist, palm), idx)
        x.fingers(side, 0.319 + 0.021 * (0.78 * wv + 0.24 * drift + 0.28 * x.breath))
    p = chain(x.root, x.D)
    for side in (-1, 1):
        arm = armkey(side)
        wrist = arm + 2
        frame = x.A(y=x.hip[1])
        probes = [(0, 0.136), (13, 0.122), (14, 0.117), (3, 0.099), (6, 0.097), (12, 0.091)]
        gaps = []
        for jj, rr in probes:
            lat_c, h_c, dep_c = mv(tr(frame), p[wrist + jj] - x.root).T
            gaps.append(0.068 + rr - side * lat_c - 0.073 * ((dep_c - 0.002) / 0.143) ** 2
                        - 0.052 * ((h_c - 0.003) / 0.193) ** 2)
        excess = 0.014 * np.logaddexp.reduce([g / 0.014 for g in gaps])
        excess = excess + 0.0038 * bump(p[wrist][:, 1] - x.root[:, 1], 0.028, 0.108)
        lever = np.maximum(0.294, p[arm][:, 1] - p[wrist][:, 1])
        ang_c = 10.95 * np.tanh(0.023 * np.logaddexp(0.0, excess / 0.023) / (lever * rad * 10.95))
        adj = frame @ x.A(z=side * ang_c) @ tr(frame)
        for jj in range(arm, wrist + 16):
            x.D[jj] = adj @ x.D[jj]

    blink = span((x.t + 0.79) % 3.161, 2.15, 2.228, 2.247, 2.367)
    x.expression = np.column_stack((blink, 0.994 * blink, 0.148 + 0.019 * x.breath,
                                    0.014 * sin(2.4 * x.t + 0.64), x.z + 0.089, x.z + 0.159, 0.32 + 0.033 * drift))
    return x, np.column_stack(contacts)


# ---------------------------------------------------------------------------
# Accelerating sprint
# ---------------------------------------------------------------------------

def _sp_ease(t):
    return expit((np.asarray(t, dtype=np.float64) - 0.29) / 0.525)


def _sp_int(t):
    w = (np.asarray(t, dtype=np.float64) - 0.29) / 0.525
    return 0.525 * (np.logaddexp(0.0, w) - np.logaddexp(0.0, -0.29 / 0.525))


def _sp_tempo(t):
    return 3.71 + 0.82 * _sp_ease(t) + 0.027 * sin(5.1 * t + 0.84)


def _sp_zpos(t):
    return 3.16 * t + 5.30 * _sp_int(t) - 0.048 * cos(2.34 * t - 0.105) / 2.34


def _sp_step_time(t):
    return -0.04 + 3.71 * t + 0.82 * _sp_int(t) - 0.027 * cos(5.1 * t + 0.84) / 5.1


def _sp_solve_time(j):
    t = np.asarray(j, dtype=np.float64) / 4.48
    for _ in range(10):
        t = t + (j - _sp_step_time(t)) / _sp_tempo(t)
    return t


def _sp_support(t):
    return 0.0966 + 0.058 * (1.0 - _sp_ease(t)) + 0.00058 * sin(t * 4.39 + 0.63)


def _sp0(t):
    return 1.0 - np.clip((_sp_ease(t) - 0.365) / 0.635, -0.67, 1.0)


def _sp_vertical(t):
    j = np.floor(_sp_step_time(t))
    a = _sp_solve_time(j)
    b = _sp_solve_time(j + 1.0)
    sp = b - a
    ct = _sp_support(a)
    s = (t - a) / ct
    fl = sp - ct
    q = t - a - ct
    fall = 9.81 * 0.5 * q * (fl - q)
    depth = 0.5 * 9.81 * fl * ct / pi
    ground = -depth * sin(s * pi) - (0.0033 + 0.0062 * _sp0(t)) * sin(s * pi) ** 2
    basic = 0.8595 - 0.047 * _sp0(t) + 0.00071 * sin(t * 5.32 - 0.422)
    return basic + np.where(s < 1.0, ground, fall)


def _sp_plant(t, t0, side):
    r = (t - t0) / _sp_support(t0)
    drive = _sp0(t0)
    heel = cubic_spline(
        [0.0, 0.10, 0.23, 0.36, 0.54, 0.69, 0.83, 1.0],
        [9.4 + 6.0 * drive, 5.0 + 3.0 * drive, 3.6 + 3.0 * drive, 5.6 + 3.0 * drive,
         13.3 + 3.0 * drive, 29.8 + 1.8 * drive, 54.0 + drive, 77.8 + 1.6 * drive],
        r,
    )
    toe = cubic_spline(
        [0.0, 0.16, 0.32, 0.56, 0.72, 0.86, 1.0],
        [3.4 + 3.0 * drive, 0.37, 0.06, 0.38, 2.5, 13.4, 39.7 + 3.0 * drive],
        r,
    )
    yaw = side * (3.0 + 0.33 * drive + 0.68 * sin(t0 * 3.63))
    aim_x = 0.043 + 0.0083 * drive + 0.001 * sin(t0 * 2.3)
    aim_z = 0.2475 - 0.143 * drive + 0.0019 * sin(t0 * 4.23)
    rck = rocker(side, heel, toe)
    ank = np.stack([side * aim_x + rck * sin(yaw * rad), floor_pitch(side, heel, toe) + 0.00035,
                    _sp_zpos(t0) + aim_z + rck * cos(yaw * rad)], axis=-1)
    return ank, heel, toe, np.zeros_like(heel) + yaw


def _generate_sprint(duration=5.4, seed=18043, hz=120):
    pad = 0.6
    x = Performer(duration + 2.0 * pad, seed, hz=hz)
    x.t -= pad
    t = x.t
    cycles = _sp_step_time(t)
    phi = pi * cycles
    a = _sp0(t)
    hip = (7.2 + 9.85 * a + 0.83 * sin(2.0 * phi + 0.14) + 0.31 * x.breath,
           -8.25 * cos(phi + 0.38) - 0.43 * sin(2.0 * phi + 0.38) + 0.28 * x.wave(0.48), 2.81 * sin(phi + 0.25))
    chest = (12.41 + 18.05 * a + 1.07 * sin(2.0 * phi - 0.39) + 0.55 * x.breath,
             (11.35 + 0.97 * a) * cos(phi + 0.824) - 0.82 * sin(2.0 * phi + 0.1) + 1.07 * x.wave(0.65),
             -3.5 * sin(phi + 0.79) + 0.31 * sin(2.0 * phi + 0.3))
    head = (2.51 + 8.84 * a + 0.64 * sin(2.0 * phi - 1.14) + 0.77 * x.wave(0.9),
            1.89 * cos(phi + 0.34) + 1.44 * x.wave(0.63), -1.18 * sin(phi + 0.16) + 0.57 * x.wave(0.66))
    neck = tuple(a0 * 0.5 + b0 * 0.5 for a0, b0 in zip(chest, head))
    back = tuple(a0 * 0.51 + b0 * 0.49 for a0, b0 in zip(hip, chest))
    x.spine(0.0131 * sin(phi + 0.76) + 0.0007 * sin(2.0 * phi - 0.6) + 0.0022 * x.wave(0.61),
            _sp_vertical(t), _sp_zpos(t), hip, back, chest, head, neck)
    x.p = chain(x.root, x.D)

    legs = []
    contacts = []
    for side, j_leg in ((-1, 69), (1, 83)):
        m = np.floor(cycles).astype(int)
        origin = m - (m - (0 if side == 1 else 1)) % 2
        ank = np.zeros((x.n, 3), dtype=np.float64)
        a_arr = x.z.copy()
        b_arr = x.z.copy()
        yaw_arr = x.z.copy()
        hold = np.zeros(x.n, dtype=bool)
        for k in np.unique(origin):
            start = float(_sp_solve_time(k))
            nxt = float(_sp_solve_time(k + 2))
            stance = (origin == k) & (t < start + _sp_support(start))
            swing_m = (origin == k) & ~stance
            if np.any(stance):
                ank[stance], a_arr[stance], b_arr[stance], yaw_arr[stance] = _sp_plant(t[stance], start, side)
                hold[stance] = True
            if np.any(swing_m):
                ts = t[swing_m]
                off = start + float(_sp_support(start))
                dur_s = nxt - off
                u_s = (ts - off) / dur_s
                eps = 0.00012
                le, ae, be, ye = _sp_plant(np.array([off - eps, off]), start, side)
                ri, ai, bi, yi = _sp_plant(np.array([nxt, nxt + eps]), nxt, side)
                drv = float(_sp0(0.5 * (off + nxt)))
                x0_hip = x.p[j_leg]
                tv = np.array([0.079, 0.17, 0.25, 0.36, 0.48, 0.56, 0.638, 0.727, 0.794, 0.862, 0.928])
                time_v = off + tv * dur_s
                thigh = np.array([-28., -24., -16., 3., 34., 53., 65., 69., 66.4, 57., 44.]) + drv * np.array(
                    [-3., -2., 0., 0.7, 1.5, 1., -0.5, -1., -1.2, -3., -5.65])
                kn = np.array([40., 71., 103., 136., 144., 128., 108., 79., 58., 39., 26.]) + drv * np.array(
                    [4., 2., 0., -3., -6., -5., -4., 0., 3., 9., 17.])
                shin = thigh - kn
                L1, L2 = mag(vec(j_leg + 1)), mag(vec(j_leg + 2))
                vert = L1 * cos(thigh * rad) + L2 * cos(shin * rad)
                fore = L1 * sin(thigh * rad) + L2 * sin(shin * rad)
                hts = np.interp(time_v, t, x0_hip[:, 1]) - vert
                stp = np.interp(time_v, t, x0_hip[:, 2]) - _sp_zpos(time_v) + fore
                inv = (time_v < t[0]) | (time_v > t[-1])
                if inv.any():
                    hts[inv] = _sp_vertical(time_v[inv]) + 0.002 - vert[inv]
                    stp[inv] = fore[inv] + 0.005 + 0.01 * cos(pi * _sp_step_time(time_v[inv])) * side
                wd = side * (np.array([.055, .065, .074, .082, .079, .072, .067, .059, .052, .046, .043]) + 0.007 * drv)
                left_p, right_p = le.copy(), ri.copy()
                left_p[:, 2] -= _sp_zpos(np.array([off - eps, off]))
                right_p[:, 2] -= _sp_zpos(np.array([nxt, nxt + eps]))
                a_s = cubic_spline(
                    np.r_[0.0, tv, 1.0],
                    np.vstack([left_p[-1], np.stack([wd, hts, stp], axis=1), right_p[0]]),
                    u_s,
                    bc_type=((1, (left_p[1] - left_p[0]) * dur_s / eps), (1, (right_p[1] - right_p[0]) * dur_s / eps)),
                )
                a_s[:, 2] += _sp_zpos(ts)

                def _sm(kv, vv, l_v, r_v):
                    return cubic_spline(
                        np.r_[0.0, kv, 1.0], np.r_[l_v[1], vv, r_v[0]], u_s,
                        bc_type=((1, (l_v[1] - l_v[0]) * dur_s / eps), (1, (r_v[1] - r_v[0]) * dur_s / eps)),
                    )

                p_s = _sm([.07, .175, .273, .377, .48, .577, .68, .756, .845, .934],
                          [92., 105., 114., 107., 81., 53., 27., 8., -7., -1.], ae, ai)
                t_s = _sm([.061, .15, .264, .377, .48, .58, .68, .772, .84, .928],
                          [80., 104., 113., 107., 81., 52., 27., 5., -7., -3.5], be, bi)
                y_s = _sm([.20, .44, .683, .86], side * np.array([6.35, 8.91, 3.89, 2.31]), ye, yi)
                flr = floor_pitch(side, p_s, t_s) + 0.00035
                gap = np.hypot(np.maximum(0.0, a_s[:, 1] - flr),
                               (0.012 + 0.038 * max(0.0, drv)) * np.minimum((1.0 - u_s) / 0.07, 1.0) ** 2 * step(u_s, 0.712, 0.871))
                a_s[:, 1] = flr + np.where(gap < 0.009, 0.009 * (np.maximum(gap, 0.0) / 0.009) ** 2 * (2.0 - np.maximum(gap, 0.0) / 0.009), gap)
                ank[swing_m], a_arr[swing_m], b_arr[swing_m], yaw_arr[swing_m] = a_s, p_s, t_s, y_s
        legs.append(dict(ank=ank, a=a_arr, b=b_arr, yaw=yaw_arr,
                         pole=side * (3.31 + 1.53 * cos(cycles * pi - 1.17) * side) - 0.11 * x.hip[1]))
        contacts.append(hold)
    _place_legs(x, legs)

    drive_a = _sp0(t)
    for s in (-1, 1):
        j = armkey(s)
        u = phi if s > 0 else phi + pi
        aa = u + 1.075 - 0.053 * drive_a
        irreg = 0.48 * x.wave(0.64) + 0.54 * sin(2.0 * aa + 0.2)
        reach = 2.12 - 10.52 * cos(aa + 0.093) + 0.45 * x.breath
        rise = 0.97 - 1.67 * cos(aa + 0.33) + 0.57 * irreg
        x.free(s, lift=rise, forward=reach, curl=0.15)
        rot_v = 1.0 + 0.021 * s + 0.021 * x.wave(0.43)
        ua = 6.43 + 8.64 * drive_a + (49.56 + 1.68 * drive_a) * rot_v * cos(aa) + 1.44 * irreg
        ba = 87.94 + 5.84 * drive_a - 25.6 * cos(aa - 0.043) + 4.36 * sin(2.0 * aa + 0.132) + 3.4 * irreg
        fa = ua - ba
        wa = fa + 0.67 + 4.1 * sin(aa - 0.32) + 1.2 * irreg
        clr = step(cos(aa + 0.12), -0.194, 0.671) * (0.885 - 0.164 * sin(aa))
        lat = 4.35 * clr + 18.0 + 3.23 * cos(aa - 0.03) + 1.55 * sin(aa + 0.5) + 0.48 * irreg
        inw = 7.76 - 11.6 * cos(aa - 0.22)
        arm = x.V(s * sin(lat * rad), -cos(lat * rad) * cos(ua * rad), -cos(lat * rad) * sin(ua * rad))
        fore = x.V(s * (0.048 + 0.165 * clr - 0.044 * sin(-fa * rad)), -cos(fa * rad), -sin(fa * rad))
        palm = x.V(s * (0.06 + 0.121 * clr - 0.036 * sin(-wa * rad)), -cos(wa * rad), -sin(wa * rad))
        tw_m = x.A(0.0, -s * inw, 0.0)
        fore, palm = mv(tw_m, unit(fore)), mv(tw_m, unit(palm))
        U, F = x.A(ua, -s * 9.0, -s * 12.0), x.A(fa, -s * (14.0 + inw), -s * 31.0)
        idx = mv(tw_m, x.V(-s * (0.28 + 0.036 * irreg), sin(-wa * rad), cos(wa * rad)))
        prev = x.D[j + 2].copy()
        for ii, mat in enumerate([align(mv(U, vec(j + 1)), arm) @ U, align(mv(F, vec(j + 2)), fore) @ F, hand_basis(j + 2, palm, idx)]):
            x.D[j + ii] = mat
        carry_digits(x.D, j + 2, prev)

    _face(x, [1.247, 4.237], look=0.014 * x.wave(0.58), read=0.021 + 0.17 * drive_a,
          brow=0.03 + 0.020 * sin(2.0 * t),
          talk=0.257 + 0.025 * sin(phi * 2.0 - 0.45) + 0.071 * sin(7.1 * t + 0.56) + 0.057 * step(t, 1.0, 3.0),
          smile=0.136 + 0.021 * cos(t * 3.24))

    i0 = round(pad * hz)
    i1 = round((pad + duration) * hz) + 1
    x.root = x.root[i0:i1].copy()
    x.D = {k: v[i0:i1].copy() for k, v in x.D.items()}
    x.expression = x.expression[i0:i1].copy()
    x.n = len(x.root)
    x.t = np.arange(x.n, dtype=np.float64) / hz
    c_arr = np.column_stack(contacts)[i0:i1].copy()
    return x, c_arr


# ---------------------------------------------------------------------------
# Angelo production extensions: resampling, seamless loop, in-place, curved path
# ---------------------------------------------------------------------------

def resample_poses(poses, n_out):
    """Normalized quaternion linear interpolation resampling ``[T, 207]`` -> ``[n_out, 207]``."""
    x = np.asarray(poses, dtype=np.float64).copy()
    q = x[:, 3:].reshape(len(x), 51, 4)
    if len(x) > 1:
        q[1:] *= np.where((q[1:] * q[:-1]).sum(2) < 0.0, -1.0, 1.0).cumprod(0)[..., None]
    grid = np.linspace(0.0, 1.0, int(n_out))
    t = grid * (len(x) - 1)
    a = np.clip(t.astype(int), 0, len(x) - 2)
    frac = (t - a)[:, None]
    y = x[a] + frac * (x[a + 1] - x[a])
    v = y[:, 3:].reshape(len(y), 51, 4)
    v /= np.maximum(np.linalg.norm(v, axis=2, keepdims=True), 1e-12)
    return y


def _resample_bool_contacts(contacts, n_out):
    idx = np.clip(np.round(np.linspace(0.0, len(contacts) - 1, int(n_out))).astype(int), 0, len(contacts) - 1)
    return contacts[idx].copy()


def _resample_array(arr, n_out):
    grid = np.linspace(0.0, len(arr) - 1, int(n_out))
    a = np.clip(grid.astype(int), 0, len(arr) - 2)
    f = (grid - a)[:, None]
    return arr[a] + f * (arr[a + 1] - arr[a])


def apply_path_modifiers(poses, *, in_place=False, loop=False, curve_points=None):
    """Apply in-place root stripping, seamless cyclic loop closure, or curved path travel in LH (+Y up, +Z fwd)."""
    out = np.asarray(poses, dtype=np.float64).copy()
    n = len(out)
    if n < 2:
        return out
    if loop:
        # Blend last 12% of local joint rotations smoothly back to frame 0 so frame[-1] == frame[0] pose
        q = out[:, 3:].reshape(n, 51, 4)
        q[1:] *= np.where((q[1:] * q[:-1]).sum(2) < 0.0, -1.0, 1.0).cumprod(0)[..., None]
        if (q[-1] * q[0]).sum() < 0.0:
            pass
        k_blend = max(2, min(n // 4, int(round(0.12 * n))))
        w = np.linspace(0.0, 1.0, k_blend)
        w = w * w * (3.0 - 2.0 * w)
        for j in range(51):
            q0 = q[0, j]
            q_end = q[-1, j]
            if np.dot(q0, q_end) < 0.0:
                q0 = -q0
            # Target endpoint equals q0; smoothly distribute residual over trailing window
            delta = q0 - q_end
            q[-k_blend:, j] += w[:, None] * delta[None, :]
        q /= np.maximum(np.linalg.norm(q, axis=2, keepdims=True), 1e-12)
        out[:, 3:] = q.reshape(n, -1)
        # Match root X and Y smoothly at seam while preserving forward Z travel
        for ax in (0, 1):
            delta_r = out[0, ax] - out[-1, ax]
            out[-k_blend:, ax] += w * delta_r

    if in_place:
        # Remove linear forward progression along Z while keeping cyclic bob/sway
        z_lin = np.linspace(out[0, 2], out[-1, 2], n)
        out[:, 2] = out[:, 2] - z_lin + out[0, 2]
        return out

    if curve_points is not None and len(curve_points) >= 2:
        pts = np.asarray(curve_points, dtype=np.float64)
        if pts.shape[1] == 2:
            # 2D (x, z) path in LH horizontal plane
            pts3 = np.column_stack([pts[:, 0], np.zeros(len(pts)), pts[:, 1]])
        else:
            pts3 = pts[:, :3]
        segs = np.diff(pts3, axis=0)
        seg_len = np.linalg.norm(segs, axis=1)
        cum = np.concatenate([[0.0], np.cumsum(seg_len)])
        total_len = float(cum[-1])
        if total_len > 1e-6:
            z0 = out[0, 2]
            travel = np.clip(out[:, 2] - z0, 0.0, total_len)
            px = np.interp(travel, cum, pts3[:, 0])
            py = np.interp(travel, cum, pts3[:, 1])
            pz = np.interp(travel, cum, pts3[:, 2])
            # Tangent heading angle around +Y (0 = +Z)
            tx = np.gradient(px)
            tz = np.gradient(pz)
            yaw_rad = np.arctan2(tx, tz)
            lat = out[:, 0] - out[0, 0]
            # Perpendicular right vector in XZ plane: (cos(yaw), 0, -sin(yaw))
            out[:, 0] = px + lat * np.cos(yaw_rad)
            out[:, 1] = out[:, 1] + py
            out[:, 2] = pz - lat * np.sin(yaw_rad)
            # Rotate hips root quaternion (joint 0) by world yaw around +Y
            q_hips = out[:, 3:7]
            R_yaw = R.from_rotvec(np.column_stack([np.zeros(n), yaw_rad, np.zeros(n)])).as_matrix()
            R_hips = R.from_quat(q_hips).as_matrix()
            q_new = R.from_matrix(R_yaw @ R_hips).as_quat()
            q_new[1:] *= np.where((q_new[1:] * q_new[:-1]).sum(1) < 0.0, -1.0, 1.0).cumprod(0)[:, None]
            out[:, 3:7] = q_new
    return out


def generate_gait(kind="walk", *, speed=None, seconds=None, fps=60, seed=342,
                  in_place=False, loop=False, curve_points=None):
    """Generate a procedural humanoid gait clip (LH neutral rig) with foot contacts and 7 facial channels."""
    kind = str(kind).strip().lower()
    if kind not in ("walk", "run", "sprint"):
        raise ValueError(f"Unsupported gait kind {kind!r} (expected walk, run, or sprint)")
    dur = float(seconds if seconds is not None else (5.4 if kind == "sprint" else 4.0))
    if not 1.0 <= dur <= 12.0:
        raise ValueError("Gait duration must be in [1.0, 12.0] seconds")
    fps_val = max(12.0, min(120.0, float(fps)))

    if kind == "walk":
        spd = float(speed if speed is not None else 1.18)
        if not 0.85 <= spd <= 1.48:
            raise ValueError("Walk speed must be in [0.85, 1.48] m/s")
        if loop:
            # Snap duration to nearest whole stride cycle (2 steps) for seamless looping
            rate = _walk_cadence(spd)
            stride_dur = 2.0 / rate
            n_cycles = max(1, int(round(dur / stride_dur)))
            dur = n_cycles * stride_dur
        actor, contacts = _generate_walk(spd, dur, seed=seed, hz=120)
    elif kind == "run":
        spd = float(speed if speed is not None else 3.42)
        if not 1.92 <= spd <= 4.05:
            raise ValueError("Run speed must be in [1.92, 4.05] m/s")
        if loop:
            rate = 3.01 + 0.445 * (spd - 3.42)
            stride_dur = 2.0 / rate
            n_cycles = max(1, int(round(dur / stride_dur)))
            dur = n_cycles * stride_dur
        actor, contacts = _generate_run(spd, dur, seed=seed, hz=120)
    else:
        spd = None
        actor, contacts = _generate_sprint(dur, seed=seed if seed != 342 else 18043, hz=120)

    root, q = actor.finish()
    poses_hi = np.column_stack((root, q.reshape(len(root), -1)))
    n_out = max(2, int(round(dur * fps_val)) + 1)
    poses = resample_poses(poses_hi, n_out)
    poses = apply_path_modifiers(poses, in_place=in_place, loop=loop, curve_points=curve_points)
    contacts_out = _resample_bool_contacts(contacts, n_out)
    facial_out = _resample_array(actor.expression, n_out)
    return {
        "controller": f"procedural_{kind}",
        "kind": kind,
        "speed": spd,
        "duration": dur,
        "fps": fps_val,
        "poses": poses,
        "contacts": contacts_out,
        "facial": facial_out,
        "in_place": bool(in_place),
        "loop": bool(loop),
    }
