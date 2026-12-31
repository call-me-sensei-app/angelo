# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Ported from Ajian Motion runtime/sparse.js, runtime/dense.js, movement/sparse.py, movement/dense.py (MIT License).
"""Pure-NumPy vectorized PhaseNetwork + Rebuild63 + Motion62 planted-foot sparse pose solver (zero Node.js)."""

import numpy as np

from .bank import load_verified_weights
from .math_np import Rotation as R, bspline_basis_cubic
from .rig import B, T, flex, ids, mag, par, rad, tr, unit, unpack, vec

_OBS_WEIGHTS = np.repeat(np.array([1.0, 0.74, 1.0, 0.74, 0.88, 0.88, 0.9, 1.1, 1.1], dtype=np.float32), 3)
_DILATIONS = (1, 2, 4, 8, 12, 6, 3, 1, 1)


# ---------------------------------------------------------------------------
# Vectorized PhaseNetwork (fp32, exact LayerNorm + temporal shift + SiLU parity)
# ---------------------------------------------------------------------------

class PhaseNetworkNP:
    """Vectorized pure-NumPy inference for Ajian Motion's 636K-param synthetic PhaseNetwork (~2-4 ms CPU)."""

    def __init__(self, weights=None):
        self.W = weights if weights is not None else load_verified_weights()
        self.c = int(len(self.W["first.bias"]))

    def _linear(self, x, tag, silu=False):
        # x: [41, k], weight: [out * k], bias: [out]
        b = self.W[tag + ".bias"]
        out_dim = len(b)
        A = self.W[tag + ".weight"].reshape(out_dim, -1)
        y = x @ A.T + b[None, :]
        if silu:
            y = y / (1.0 + np.exp(-np.clip(y, -60.0, 60.0)))
        return y.astype(np.float32, copy=False)

    def _norm_shift(self, x, tag, d=0):
        # Exact upstream LayerNorm (ddof=0, eps=1e-5) + replicated temporal shift on quarters [0:c/4] and [c/4:c/2]
        c = self.c
        w = self.W[tag + ".weight"]
        b = self.W[tag + ".bias"]
        mean = x.mean(axis=1, keepdims=True)
        var = ((x - mean) ** 2).mean(axis=1, keepdims=True)
        normed = (x - mean) * (1.0 / np.sqrt(var + np.float32(1e-5))) * w[None, :] + b[None, :]
        if d == 0:
            return normed.astype(np.float32, copy=False)
        y = normed.copy()
        q1 = c // 4
        q2 = c // 2
        # Upstream JS: j < c/4 writes to sample = t - d (so y[t] = normed[t + d], clamped at 40 - d)
        y[: 41 - d, :q1] = normed[d:, :q1]
        y[41 - d :, :q1] = normed[40, :q1]
        # Upstream JS: c/4 <= j < c/2 writes to sample = t + d (so y[t] = normed[t - d], clamped at d)
        y[d:, q1:q2] = normed[: 41 - d, q1:q2]
        y[:d, q1:q2] = normed[0, q1:q2]
        return y.astype(np.float32, copy=False)

    def predict(self, obs, keys, sec):
        obs_a = np.asarray(obs, dtype=np.float32)
        keys_a = [int(k) for k in keys]
        max_k = len(keys_a) - 1
        C = self.W["scale"]
        D = self.W["center"]
        channels = np.zeros((41, 176), dtype=np.float32)
        glue = []
        j = 0
        for t in range(41):
            if j < max_k - 1 and t >= keys_a[j + 1]:
                j += 1
            l_v, r_v = obs_a[j], obs_a[j + 1]
            a_k, b_k = keys_a[j], keys_a[j + 1]
            f = float(t - a_k) / float(b_k - a_k)
            q = float(t) / 40.0
            dur = float(b_k - a_k) / 40.0
            dl = float(t - a_k) / 40.0
            dr = float(b_k - t) / 40.0
            d_v = r_v - l_v
            mu = l_v + d_v * f
            v = d_v / C
            channels[t, 0:27] = (mu - D) / (2.0 * C)
            channels[t, 27:54] = (mu - obs_a[0]) / C
            channels[t, 54:81] = v
            channels[t, 81:108] = v / (0.55 + dur * float(sec))
            channels[t, 108:135] = (l_v - D) / (2.0 * C)
            channels[t, 135:162] = (obs_a[max_k] - obs_a[0]) / C
            channels[t, 162:176] = [
                f, 1.0 - f, 4.0 * f * (1.0 - f), dl, dr, q, 1.0 - q, dur, dl * float(sec), dr * float(sec),
                np.sin(f * 3.14159), np.cos(f * 3.14159), np.sin(q * 3.14159), np.cos(q * 3.14159),
            ]
            glue.append((a_k, b_k, f, mu.astype(np.float64)))

        y = self._linear(channels, "first", silu=False)
        for idx, dil in enumerate(_DILATIONS):
            prefix = f"blocks.{idx}."
            h = self._linear(self._norm_shift(y, prefix + "n", dil), prefix + "l", silu=True)
            o = self._linear(h, prefix + "r", silu=False)
            y = y + np.float32(0.52) * o
        y = self._linear(self._linear(self._norm_shift(y, "last.0", 0), "last.1", silu=True), "last.3", silu=False)
        y64 = y.astype(np.float64)
        ac = np.cumsum(0.09 * y64[:, :27], axis=0)
        raw = ac + 0.19 * y64[:, 27:54]
        corr = raw.copy()
        corr[1:-1] = 0.25 * (raw[:-2] + 2.0 * raw[1:-1] + raw[2:])
        C64 = C.astype(np.float64)
        out = np.empty((41, 27), dtype=np.float64)
        for t, (a_k, b_k, f, base) in enumerate(glue):
            out[t] = base + C64 * (corr[t] - (1.0 - f) * corr[a_k] - f * corr[b_k])
        return out


# ---------------------------------------------------------------------------
# Sparse encoder (movement/dense.py Signals + movement/sparse.py)
# ---------------------------------------------------------------------------

def _proper_mean(D):
    return R.from_matrix(D).mean().as_matrix()


def _rotation_center(D):
    A = _proper_mean(D)
    r = R.from_matrix(D @ A.T).as_rotvec()
    return R.from_matrix(A).as_quat(), r


def _axial(D, v):
    A = _proper_mean(D)
    U = A @ unit(v)
    q = R.from_matrix(D @ A.T).as_quat()
    x = q[:, :3] @ U
    t = np.unwrap(2.0 * np.arctan2(x, q[:, 3]))
    t -= np.round(t.mean() / (2.0 * np.pi)) * (2.0 * np.pi)
    return R.from_matrix(A).as_quat(), t


def normalised_descriptor(y):
    p, d = unpack(y[:, :3], y[:, 3:207])

    def _swap(arr):
        return arr[:, [0, 2, 1]]

    H = p[1] + 0.5 * ((p[69] - p[1]) + (p[83] - p[1]))
    side = _swap(p[33] - p[7])[0]
    side[2] = 0.0
    side = unit(side)
    front = np.array([-side[1], side[0], 0.0])
    rot = np.stack([side, front, np.array([0.0, 0.0, 1.0])], axis=1)
    arm = float((mag(p[8] - p[7]) + mag(p[9] - p[8]) + mag(p[34] - p[33]) + mag(p[35] - p[34]))[0] * 0.5)
    chest = 0.5 * (p[7] + p[33]) - H
    halfd = (p[33] - p[7]) * 0.5
    shoulder = halfd * np.clip(0.293 * arm / max(float(mag(halfd[0])), 1e-6), 0.86, 1.45)
    F = [p[9] - p[7], p[8] - p[7], p[35] - p[33], p[34] - p[33],
         chest - shoulder, chest + shoulder, p[5] - H, d[5][:, :, 2] * (0.39 * arm), H - H[:1]]
    return np.column_stack([_swap(a) @ rot / max(arm, 1e-6) for a in F])


def _extract_signals(poses):
    p, d = unpack(poses[:, :3], poses[:, 3:])
    n = len(poses)
    mu, fields, data = {}, {}, {}

    def push(key, arr):
        a = np.asarray(arr, dtype=np.float64).reshape(n, -1)
        fields[key] = a

    def rot_f(j, local=False):
        Dj = d[j] if not local else tr(d[par[j]]) @ d[j]
        zero, r = _rotation_center(Dj)
        mu[j] = zero
        push(f"o{j}", r)

    def twist_f(j):
        zero, a_t = _axial(d[j], vec(j + 1))
        mu[j] = zero
        push(f"r{j}", a_t)

    push("pelvis", p[1])
    for j in (1, 2, 3, 4, 5):
        rot_f(j)
    feet = {}
    for arm, leg in ((7, 69), (33, 83)):
        elbow, wrist, c_j, ankle = arm + 1, arm + 2, arm - 1, leg + 2
        push(f"shoulder{c_j}", p[arm] - p[c_j])
        push(f"dir{arm}", unit(p[elbow] - p[arm]))
        push(f"dir{elbow}", unit(p[wrist] - p[elbow]))
        for j in (c_j, arm, elbow):
            twist_f(j)
        rot_f(wrist, True)
        for fg in range(wrist + 1, wrist + 16):
            rot_f(fg, True)
        if np.max(np.ptp(p[ankle], axis=0)) > 0.085:
            raise ValueError("Sparse stationary solver assumes planted feet (ankle span > 8.5 cm)")
        foot = _proper_mean(d[ankle])
        toe = _proper_mean(d[ankle + 1])
        heel = foot @ np.array([0.0, -T[ankle, 1] + 0.002, -0.028])
        ball = foot @ vec(ankle + 1) + toe @ np.array([0.0, -T[ankle + 1, 1] + 0.002, 0.012])
        fc = np.median(p[ankle], axis=0)
        fc[1] = -min(heel[1], ball[1]) + 0.001
        feet[leg] = dict(anchor=fc, foot=R.from_matrix(foot).as_quat(), toe=R.from_matrix(toe).as_quat())
        push(f"guide{leg}", p[leg + 1] - p[leg])
        push(f"bend{leg}", flex(p, leg + 1) * rad)
        for j in (leg, leg + 1):
            twist_f(j)
    arm_len = float((mag(p[8] - p[7]) + mag(p[9] - p[8]) + mag(p[34] - p[33]) + mag(p[35] - p[34]))[0] * 0.5)
    side = (p[33] - p[7])[0, [0, 2, 1]]
    side[2] = 0.0
    side = unit(side)
    fwd = np.array([-side[1], side[0], 0.0])
    basis = np.stack([side, fwd, np.array([0.0, 0.0, 1.0])], axis=0)[:, [0, 2, 1]]
    return fields, mu, feet, arm_len, basis


# ---------------------------------------------------------------------------
# Rebuild63 + Motion62 pure-NumPy port
# ---------------------------------------------------------------------------

def _qconj(q):
    return np.array([-q[0], -q[1], -q[2], q[3]], dtype=np.float64)


def _qnorm(q):
    return q / max(float(np.linalg.norm(q)), 1e-12)


def _qmul(a, b):
    return np.array([
        a[3] * b[0] + b[3] * a[0] + a[1] * b[2] - a[2] * b[1],
        a[3] * b[1] + b[3] * a[1] + a[2] * b[0] - a[0] * b[2],
        a[3] * b[2] + b[3] * a[2] + a[0] * b[1] - a[1] * b[0],
        a[3] * b[3] - (a[0] * b[0] + a[1] * b[1] + a[2] * b[2]),
    ], dtype=np.float64)


def _qrot(q, x):
    qv = q[:3]
    y = 2.0 * np.cross(qv, x)
    return x + q[3] * y + np.cross(qv, y)


def _qexp(v):
    t = float(np.linalg.norm(v))
    s = 0.5 if t < 1e-9 else np.sin(0.5 * t) / t
    return np.array([v[0] * s, v[1] * s, v[2] * s, np.cos(0.5 * t)], dtype=np.float64)


def _qfrom_to(a, b):
    d = float(np.dot(a, b))
    if d < -0.9999999:
        ax = np.array([0.0, 1.0, 0.0]) if abs(a[1]) < 0.8 else np.array([1.0, 0.0, 0.0])
        c = np.cross(a, ax)
        c /= max(float(np.linalg.norm(c)), 1e-12)
        return np.array([c[0], c[1], c[2], 0.0], dtype=np.float64)
    c = np.cross(a, b)
    return _qnorm(np.array([c[0], c[1], c[2], 1.0 + d], dtype=np.float64))


def _spin_vec(v, x):
    a = float(np.linalg.norm(v))
    if a < 1e-8:
        return x.copy()
    u = v / a
    return x * np.cos(a) + np.cross(u, x) * np.sin(a) + u * (float(np.dot(u, x)) * (1.0 - np.cos(a)))


def _swing_vec(a, b):
    x = a / max(float(np.linalg.norm(a)), 1e-7)
    y = b / max(float(np.linalg.norm(b)), 1e-7)
    n = np.cross(x, y)
    nl = float(np.linalg.norm(n))
    if nl < 1e-12:
        return np.zeros(3, dtype=np.float64)
    return (n / nl) * np.arctan2(nl, float(np.dot(x, y)))


def _limit_vec(x, r):
    f = float(np.linalg.norm(x)) / max(r, 1e-7)
    return x if f < 1e-6 else x * (np.tanh(f) / f)


def _hermite_eval_fn(times, y, stop=0.10, limit_slope=True):
    times = np.asarray(times, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    n = len(times)
    h = np.diff(times)
    sl = np.diff(y, axis=0) / h[:, None]
    tan = np.zeros_like(y)
    tan[0] = sl[0] * stop
    tan[-1] = sl[-1] * stop
    for i in range(1, n - 1):
        a_s, b_s = sl[i - 1], sl[i]
        r = (h[i] * a_s + h[i - 1] * b_s) / (h[i - 1] + h[i])
        if limit_slope:
            cap = 2.0 * np.minimum(np.abs(a_s), np.abs(b_s))
            tan[i] = np.where(a_s * b_s <= 0.0, 0.0, np.clip(r, -cap, cap))
        else:
            tan[i] = r

    def eval_at(t_val):
        k = int(np.clip(np.searchsorted(times, t_val, side="right") - 1, 0, n - 2))
        f = float(np.clip((t_val - times[k]) / h[k], 0.0, 1.0))
        a_c = f * f * (3.0 - 2.0 * f)
        return y[k] + (y[k + 1] - y[k]) * a_c + h[k] * f * (1.0 - f) * ((1.0 - f) * tan[k] - f * tan[k + 1])

    return eval_at


def _penalized_fitter(duration, grid, x_grid):
    d = len(x_grid)
    U = np.eye(d, dtype=np.float64)
    lam = float(np.clip(0.38 * (3.4 / duration) ** 2, 0.16, 1.1))
    for i in range(d - 2):
        a = 1.0 / (40.0 * (x_grid[i + 1] - x_grid[i]))
        b = 1.0 / (40.0 * (x_grid[i + 2] - x_grid[i + 1]))
        v = np.array([a, -(a + b), b], dtype=np.float64)
        U[i : i + 3, i : i + 3] += lam * np.outer(v, v)
    end_v = np.array([-1.0, 1.0], dtype=np.float64)
    U[0:2, 0:2] += 1.15 * np.outer(end_v, end_v)
    U[d - 2 : d, d - 2 : d] += 1.15 * np.outer(end_v, end_v)
    fixed = sorted(set(int(g) for g in grid))
    active = [i for i in range(d) if i not in fixed]
    if not active:
        return lambda signals: signals.copy()
    U_aa = U[np.ix_(active, active)]
    U_af = U[np.ix_(active, fixed)]
    L = np.linalg.cholesky(U_aa)

    def solve(signals):
        out = signals.copy()
        rhs = signals[active] - U_af @ signals[fixed]
        # Solve L L^T X = rhs
        y_tmp = np.linalg.solve(L, rhs)
        out[active] = np.linalg.solve(L.T, y_tmp)
        return out

    return solve


def _solve_pair(A, B_len, to, hint):
    dist = float(np.clip(np.linalg.norm(to), abs(A - B_len) + 1e-6, A + B_len - 1e-7))
    u = to / max(float(np.linalg.norm(to)), 1e-12)
    proj = (A * A + dist * dist - B_len * B_len) / (2.0 * dist)
    ortho = hint - u * float(np.dot(u, hint))
    if np.linalg.norm(ortho) < 1e-6:
        ortho = np.cross(u, np.array([0.0, 1.0, 0.0]) if abs(u[1]) < 0.95 else np.array([1.0, 0.0, 0.0]))
    ortho = ortho / max(float(np.linalg.norm(ortho)), 1e-12)
    joint = u * proj + ortho * np.sqrt(max(0.0, A * A - proj * proj))
    d1 = joint / max(float(np.linalg.norm(joint)), 1e-12)
    d2 = (u * dist - joint) / max(float(np.linalg.norm(u * dist - joint)), 1e-12)
    return d1, d2


def solve_sparse_poses(key_poses, key_times_norm, duration, *, fps=60, strength=1.0, use_network=True):
    """Solve 3..21 planted-foot sparse poses over ``duration`` seconds using pure-NumPy PhaseNetwork + Rebuild63 + Motion62.

    ``key_poses``: ``[K, 207]`` in LH neutral-rig format.
    ``key_times_norm``: strictly increasing normalized times in ``[0, 1]`` starting at 0 and ending at 1.
    """
    poses_in = np.asarray(key_poses, dtype=np.float64)
    times = np.asarray(key_times_norm, dtype=np.float64)
    duration = float(duration)
    if not 0.1 <= duration <= 30.0:
        raise ValueError("Sparse solver duration must be in [0.1, 30.0] seconds")
    if poses_in.ndim != 2 or poses_in.shape[1] != 207 or not 3 <= len(poses_in) <= 21:
        raise ValueError("Sparse solver requires 3..21 poses of shape [K, 207]")
    if len(times) != len(poses_in) or abs(times[0]) > 1e-6 or abs(times[-1] - 1.0) > 1e-6 or np.diff(times).min() <= 0.01:
        raise ValueError("key_times_norm must start at 0, end at 1, and be strictly increasing")

    # Map normalized times onto distinct 0..40 grid indices
    grid = [0]
    for i in range(1, len(times) - 1):
        idx = int(round(times[i] * 40.0))
        idx = max(grid[-1] + 2, min(40 - 2 * (len(times) - 1 - i), idx))
        grid.append(idx)
    grid.append(40)
    u_times = [g_i / 40.0 for g_i in grid]

    fields, mu, feet, arm_len, basis = _extract_signals(poses_in)
    obs = normalised_descriptor(poses_in)
    net_out = None
    if use_network and float(strength) > 0.0:
        net_out = PhaseNetworkNP().predict(obs, grid, duration)

    x_grid = np.empty(41, dtype=np.float64)
    for j in range(41):
        k = 0
        while k + 2 < len(grid) and j >= grid[k + 1]:
            k += 1
        x_grid[j] = u_times[k] + (u_times[k + 1] - u_times[k]) * (j - grid[k]) / (grid[k + 1] - grid[k])

    solve_fn = _penalized_fitter(duration, grid, x_grid)
    kept = list(fields.keys())
    fields_at = {}
    for k in kept:
        if k.startswith("dir"):
            ref = fields[k].sum(axis=0)
            ref /= max(float(np.linalg.norm(ref)), 1e-7)
            ang_arr = np.array([_swing_vec(ref, p_v) for p_v in fields[k]], dtype=np.float64)
            ang_fn = _hermite_eval_fn(u_times, ang_arr, 0.13)
            fields_at[k] = lambda tv, _af=ang_fn, _rf=ref: _spin_vec(_af(tv), _rf)
        else:
            fields_at[k] = _hermite_eval_fn(u_times, fields[k], 0.13)

    obs_at = _hermite_eval_fn(u_times, obs, 0.13)
    baseline = np.array([obs_at(x_grid[t]) for t in range(41)], dtype=np.float64)
    desc = net_out if net_out is not None else baseline

    def _classify(k_name):
        if k_name == "pelvis":
            return 0
        num = int("".join(ch for ch in k_name if ch.isdigit()))
        if num == 1 or num >= 69:
            return 0
        if 2 <= num <= 3:
            return 1
        if 4 <= num <= 5:
            return 2
        if 6 <= num < 25:
            return 3
        return 4

    groups = ((24, 12, 15), (12, 15, 18), (21, 18), (0, 3), (6, 9))
    to_world = lambda v3: v3 @ basis  # basis rows are world axes
    drives = []
    for t in range(41):
        if t in grid:
            ki = grid.index(t)
            drives.append({k: fields[k][ki].copy() for k in kept})
            continue
        y_t = desc[t]
        i = 0
        while i + 2 < len(grid) and t >= grid[i + 1]:
            i += 1
        a_o, b_o = obs[i], obs[i + 1]
        span_t = u_times[i + 1] - u_times[i]
        l_f = (x_grid[t] - u_times[i]) / span_t
        phase = []
        for area, idxs in enumerate(groups):
            num_s = 0.0
            den_s = 0.0
            for idx_g in idxs:
                wv = b_o[idx_g : idx_g + 3] - a_o[idx_g : idx_g + 3]
                num_s += float(np.dot(wv, y_t[idx_g : idx_g + 3] - a_o[idx_g : idx_g + 3]))
                den_s += float(np.dot(wv, wv))
            target = float(np.clip((num_s + 0.005 * l_f) / (den_s + 0.005), 0.0, 1.0))
            frac = target
            for _ in range(9):
                e_v = frac * frac * (3.0 - 2.0 * frac)
                de = 6.0 * frac * (1.0 - frac)
                frac = float(np.clip(frac + (target - e_v) / max(de, 0.3), 0.0, 1.0))
            gain = (float(strength) * (0.84 if area >= 3 else 0.70) * den_s / (den_s + (0.033 if area >= 3 else 0.007))) if net_out is not None else 0.0
            phase.append(x_grid[t] + gain * (frac - l_f) * span_t)

        row_d = {k: fields_at[k](phase[_classify(k)]).copy() for k in kept}
        if net_out is not None:
            for arm_j, k_off in ((7, 0), (33, 6)):
                e_w = to_world(y_t[k_off + 3 : k_off + 6])
                w_w = to_world(y_t[k_off : k_off + 3])
                for seg_i, raw_v in enumerate((e_w, w_w - e_w)):
                    nm = f"dir{arm_j + seg_i}"
                    vv = row_d[nm] / max(float(np.linalg.norm(row_d[nm])), 1e-7)
                    ql = float(np.linalg.norm(raw_v))
                    conf = float(np.clip((ql - 0.09) / 0.25, 0.0, 1.0))
                    zv = _limit_vec(_swing_vec(vv, raw_v), 1.12)
                    infl = float(strength) * conf * (0.90 - 0.10 * seg_i)
                    row_d[nm] = _spin_vec(zv * infl, vv)
            ref_o = obs_at(phase[1])
            up_fn = lambda v_arr: unit(to_world(v_arr[12:15]) + to_world(v_arr[15:18]))
            rt_fn = lambda v_arr: unit(to_world(v_arr[15:18]) - to_world(v_arr[12:15]))
            A_u, B_u = up_fn(ref_o), up_fn(y_t)
            zw = _swing_vec(A_u, B_u)
            rot_c = _limit_vec(zw + B_u * float(np.dot(B_u, np.cross(_spin_vec(zw, rt_fn(ref_o)), rt_fn(y_t)))), 0.19)
            head_c = _limit_vec(_swing_vec(to_world(obs_at(phase[2])[21:24]), to_world(y_t[21:24])), 0.32)
            root_c = _limit_vec(to_world(y_t[24:27]) - to_world(obs_at(phase[0])[24:27]), 0.083)
            row_d["pelvis"] = row_d["pelvis"] + root_c * (0.81 * float(strength) * arm_len)
            gains = (0.0, 0.16, 0.48, 0.78, 0.57, 0.80)
            for j_s in range(1, 6):
                row_d[f"o{j_s}"] = row_d[f"o{j_s}"] + (rot_c if j_s < 4 else head_c) * (float(strength) * gains[j_s])
            for j_sh in (6, 32):
                row_d[f"shoulder{j_sh}"] = _spin_vec(rot_c * (float(strength) * 0.76), row_d[f"shoulder{j_sh}"])
        drives.append(row_d)

    indexed = []
    off = 0
    for k in kept:
        sz = len(fields[k][0])
        indexed.append((k, off, sz))
        off += sz
    signals = np.array([np.concatenate([d_row[k] for k in kept]) for d_row in drives], dtype=np.float64)
    fitted = solve_fn(signals)
    curve_fn = _hermite_eval_fn(x_grid, fitted, 0.20, limit_slope=False)

    # Motion62 kinematic baker
    offsets = np.array([T[i] - T[par[i]] if par[i] >= 0 else np.zeros(3) for i in range(len(T))], dtype=np.float64)
    lengths = np.linalg.norm(offsets, axis=1)
    axes_u = np.array([o / max(float(np.linalg.norm(o)), 1e-12) for o in offsets], dtype=np.float64)
    B_q = R.from_matrix(B).as_quat()
    neutral_dir = {}
    for j in (6, 7, 8, 32, 33, 34, 69, 70, 83, 84):
        v_r = _qrot(mu[j], axes_u[j + 1])
        neutral_dir[j] = v_r / max(float(np.linalg.norm(v_r)), 1e-12)

    n_frames = max(2, int(round(duration * float(fps))) + 1)
    out_poses = np.zeros((n_frames, 207), dtype=np.float64)
    I_q = np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float64)

    for fi in range(n_frames):
        u_t = fi / float(n_frames - 1)
        vec_t = curve_fn(u_t)
        v_map = {k: vec_t[o_i : o_i + sz] for k, o_i, sz in indexed}
        root = v_map["pelvis"].copy()
        D = {0: I_q}

        def frame_q(j_id):
            return _qmul(_qexp(v_map[f"o{j_id}"]), mu[j_id])

        def shaft_q(j_id, direction):
            q_n = neutral_dir[j_id]
            u_d = direction / max(float(np.linalg.norm(direction)), 1e-12)
            D[j_id] = _qmul(_qfrom_to(q_n, u_d), _qmul(_qexp(q_n * v_map[f"r{j_id}"][0]), mu[j_id]))

        for j_s in range(1, 6):
            D[j_s] = frame_q(j_s)

        def _hip_heights():
            hh_l, caps_l = [], []
            for j_f in (69, 83):
                anc = feet[j_f]["anchor"]
                H_v = _qrot(D[1], offsets[j_f])
                r2 = (root[0] + H_v[0] - anc[0]) ** 2 + (root[2] + H_v[2] - anc[2]) ** 2
                A_l, C_l = lengths[j_f + 1], lengths[j_f + 2]
                b_ang = v_map[f"bend{j_f}"][0]
                d_l = np.sqrt(max(0.0, A_l * A_l + C_l * C_l + 2.0 * A_l * C_l * np.cos(b_ang)))
                hh_l.append(anc[1] - H_v[1] + np.sqrt(max(d_l * d_l - r2, 0.001)))
                caps_l.append(anc[1] - H_v[1] + np.sqrt(max((A_l + C_l - 0.000055) ** 2 - r2, 0.001)))
            return hh_l, caps_l

        hh, caps = _hip_heights()
        flx = 0.5 * (abs(v_map["bend69"][0]) + abs(v_map["bend83"][0]))
        upright = 1.0 / (1.0 + (flx / 0.31) ** 4)
        width = max(0.06, float(_qrot(D[1], offsets[83] - offsets[69])[0]))
        roll = 0.034 * np.tanh((hh[1] - hh[0]) / (0.034 * width)) * upright
        D[1] = _qmul(_qexp(np.array([0.0, 0.0, roll])), D[1])
        hh, caps = _hip_heights()
        smin = lambda a_v, b_v: 0.5 * (a_v + b_v - np.hypot(a_v - b_v, 0.000185))
        keep = 0.42 * (1.0 - 0.97 * upright)
        prefer = keep * root[1] + (1.0 - keep) * 0.5 * (hh[0] + hh[1])
        root[1] = smin(prefer, smin(caps[0], caps[1]))

        for j_f in (69, 83):
            tgt = feet[j_f]
            to_v = tgt["anchor"] - (root + _qrot(D[1], offsets[j_f]))
            p0, p1 = _solve_pair(lengths[j_f + 1], lengths[j_f + 2], to_v, v_map[f"guide{j_f}"])
            shaft_q(j_f, p0)
            shaft_q(j_f + 1, p1)
            D[j_f + 2] = tgt["foot"]
            D[j_f + 3] = tgt["toe"]

        for j_a in (7, 33):
            shaft_q(j_a - 1, v_map[f"shoulder{j_a - 1}"])
            shaft_q(j_a, v_map[f"dir{j_a}"])
            shaft_q(j_a + 1, v_map[f"dir{j_a + 1}"])
            wrist = j_a + 2
            D[wrist] = _qmul(D[wrist - 1], frame_q(wrist))
            for fg in range(wrist + 1, wrist + 16):
                D[fg] = _qmul(D[par[fg]], frame_q(fg))

        out_poses[fi, :3] = root
        for ii, j_id in enumerate(ids):
            k_p = par[j_id]
            q_loc = _qnorm(_qmul(_qconj(B_q[k_p]), _qmul(_qconj(D[k_p]), _qmul(D[j_id], B_q[j_id]))))
            if fi > 0 and float(np.dot(q_loc, out_poses[fi - 1, 3 + 4 * ii : 7 + 4 * ii])) < 0.0:
                q_loc = -q_loc
            out_poses[fi, 3 + 4 * ii : 7 + 4 * ii] = q_loc

    # Both feet are planted throughout stationary sparse solves
    contacts = np.ones((n_frames, 2), dtype=bool)
    return {
        "controller": "procedural_sparse_63",
        "duration": duration,
        "fps": float(fps),
        "input_grid": grid,
        "poses": out_poses,
        "contacts": contacts,
        "used_network": bool(net_out is not None),
    }
