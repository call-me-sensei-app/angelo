# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy exact closed-form damped harmonic oscillator solver & runtime physics parameter mapper (no bpy)."""

import math
import numpy as np

from .spec import REGION_SPECS

GRAVITY_WORLD = np.array([0.0, 0.0, -9.80665], dtype=np.float64)


def propagator(omega, zeta, dt):
    """Exact 2x2 state transition matrix for y'' + 2*z*w*y' + w^2*y = 0 over step ``dt``.

    For constant forcing ``f`` over ``dt``, with ``y = x - f / w^2``:
    ``[y_{k+1}, v_{k+1}]^T = A @ [y_k, v_k]^T``.
    Handles underdamped (z < 1), critically damped (|q| < 1e-6 via series), and
    overdamped (z > 1 via overflow-free split exponentials) with zero NaNs.
    """
    w = max(float(omega), 1e-3)
    z = max(float(zeta), 0.0)
    h = max(float(dt), 1e-6)
    d = z * w
    disc = (1.0 - z * z) * (w * w)
    q = disc * h * h
    if abs(q) < 1e-6:
        e = math.exp(-d * h)
        e_c = e * (1.0 - 0.5 * q + (q * q) / 24.0)
        e_s = e * h * (1.0 - q / 6.0 + (q * q) / 120.0)
    elif q > 0.0:
        e = math.exp(-d * h)
        wd = math.sqrt(disc)
        e_c = e * math.cos(wd * h)
        e_s = e * math.sin(wd * h) / wd
    else:
        k = math.sqrt(-disc)
        # d > k >= 0 always since z > 1 -> -(d - k) < 0 and -(d + k) < 0: never overflows.
        p = math.exp(-(d - k) * h)
        m = math.exp(-(d + k) * h)
        e_c = 0.5 * (p + m)
        e_s = (p - m) / (2.0 * k)
    return np.array(
        [[e_c + d * e_s, e_s], [-(w * w) * e_s, e_c - d * e_s]],
        dtype=np.float64,
    )


def soft_limit_asym(x, lim_pos, lim_neg):
    """Smooth asymmetric saturation with unit derivative at 0 on both sides: L± * tanh(x / L±)."""
    arr = np.asarray(x, dtype=np.float64)
    lp = max(float(lim_pos), 1e-6)
    ln = max(float(lim_neg), 1e-6)
    return np.where(arr >= 0.0, lp * np.tanh(arr / lp), ln * np.tanh(arr / ln))


def orthonormalize_rotations(rot_mats):
    """Project (N, 3, 3) matrices onto nearest proper rotation matrices (det = +1) via polar/SVD."""
    R = np.asarray(rot_mats, dtype=np.float64).reshape(-1, 3, 3)
    out = np.empty_like(R)
    for i in range(len(R)):
        u, _s, vt = np.linalg.svd(R[i])
        r = u @ vt
        if np.linalg.det(r) < 0.0:
            u[:, -1] *= -1.0
            r = u @ vt
        out[i] = r
    return out


def detect_cuts(positions, rotations, body_height=1.7):
    """Return boolean mask (N,) where frame i is a cut/teleport from frame i-1."""
    pos = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    rot = np.asarray(rotations, dtype=np.float64).reshape(-1, 3, 3)
    n = len(pos)
    cuts = np.zeros(n, dtype=bool)
    if n < 2:
        return cuts
    jump_thresh = 0.5 * max(0.5, float(body_height))
    cos_120 = -0.5  # angle > 120 deg -> trace(R_prev^T R_cur) = 1 + 2 cos(theta) < 0.0
    for i in range(1, n):
        dp = float(np.linalg.norm(pos[i] - pos[i - 1]))
        if not math.isfinite(dp) or dp > jump_thresh:
            cuts[i] = True
            continue
        rel = rot[i - 1].T @ rot[i]
        tr = float(np.trace(rel))
        cos_ang = 0.5 * (tr - 1.0)
        if not math.isfinite(cos_ang) or cos_ang < cos_120:
            cuts[i] = True
    return cuts


def compute_accelerations(positions, dt, cuts=None, max_g=8.0, *, loop=False, gravity_scale_units=1.0):
    """Compute world-space accelerations (N, 3) using central diffs (periodic when loop=True), clamped to max_g."""
    pos = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    n = len(pos)
    acc = np.zeros((n, 3), dtype=np.float64)
    if n < 2:
        return acc
    h = max(float(dt), 1e-6)
    inv_h2 = 1.0 / (h * h)
    c_mask = np.zeros(n, dtype=bool) if cuts is None else np.asarray(cuts, dtype=bool)

    if loop and n >= 3 and not np.any(c_mask[1:]):
        acc[1:-1] = (pos[2:] - 2.0 * pos[1:-1] + pos[:-2]) * inv_h2
        seam_gap = float(np.linalg.norm(pos[-1] - pos[0]))
        if seam_gap < 1e-4 * max(1.0, float(gravity_scale_units)):
            # Duplicate endpoint frame (period = N - 1): wrap neighbors across 0 == N - 1
            a_seam = (pos[1] - 2.0 * pos[0] + pos[-2]) * inv_h2
            acc[0] = a_seam
            acc[-1] = a_seam
        else:
            acc[0] = (pos[1] - 2.0 * pos[0] + pos[-1]) * inv_h2
            acc[-1] = (pos[0] - 2.0 * pos[-1] + pos[-2]) * inv_h2
    else:
        # Split into contiguous non-cut segments
        seg_starts = [0] + [i for i in range(1, n) if c_mask[i]]
        seg_ends = seg_starts[1:] + [n]
        for s, e in zip(seg_starts, seg_ends):
            m = e - s
            if m < 3:
                continue
            p = pos[s:e]
            # Central second difference in interior
            acc[s + 1:e - 1] = (p[2:] - 2.0 * p[1:-1] + p[:-2]) * inv_h2
            # One-sided second difference at segment endpoints (never crosses cuts)
            acc[s] = acc[s + 1]
            acc[e - 1] = acc[e - 2]

    max_a = float(max_g) * 9.80665 * max(1e-4, float(gravity_scale_units))
    mag = np.linalg.norm(acc, axis=1)
    over = mag > max_a
    if np.any(over):
        acc[over] *= (max_a / mag[over])[:, None]
    return acc


def solve_oscillator_axis(forcing, omega, zeta, dt, cuts=None, loop=False):
    """Integrate 1D damped harmonic oscillator over ``forcing`` (N,) using exact propagator matrix."""
    f = np.asarray(forcing, dtype=np.float64).reshape(-1)
    n = len(f)
    x_out = np.zeros(n, dtype=np.float64)
    if n == 0:
        return x_out
    w = max(float(omega), 1e-3)
    z = max(float(zeta), 0.0)
    h = max(float(dt), 1e-6)
    A = propagator(w, z, h)
    inv_w2 = 1.0 / (w * w)
    c_mask = np.zeros(n, dtype=bool) if cuts is None else np.asarray(cuts, dtype=bool)

    def _run_from(s0):
        xs = np.empty(n, dtype=np.float64)
        s = np.array([float(s0[0]), float(s0[1])], dtype=np.float64)
        xs[0] = s[0]
        for k in range(n - 1):
            if c_mask[k + 1]:
                # Reset to static equilibrium for the post-cut frame
                s = np.array([f[k + 1] * inv_w2, 0.0], dtype=np.float64)
                xs[k + 1] = s[0]
                continue
            f_step = 0.5 * (f[k] + f[k + 1])
            eq = f_step * inv_w2
            y = np.array([s[0] - eq, s[1]], dtype=np.float64)
            y_next = A @ y
            s = np.array([y_next[0] + eq, y_next[1]], dtype=np.float64)
            xs[k + 1] = s[0]
        return xs, s

    # Initial equilibrium at frame 0 (pre-rolled on first pose)
    s_init = np.array([f[0] * inv_w2, 0.0], dtype=np.float64)

    # Exact periodic loop solve: s_N = A^(N-1) s_0 + b => s_0 = (I - A^(N-1))^-1 b
    if loop and n >= 3 and not np.any(c_mask[1:]) and z > 1e-4:
        # Compute b by integrating one full period (wrapping step from n-1 back to 0) starting from zero state.
        s = np.zeros(2, dtype=np.float64)
        for k in range(n - 1):
            f_step = 0.5 * (f[k] + f[k + 1])
            eq = f_step * inv_w2
            y = np.array([s[0] - eq, s[1]], dtype=np.float64)
            y_next = A @ y
            s = np.array([y_next[0] + eq, y_next[1]], dtype=np.float64)
        b_vec = s
        A_pow = np.linalg.matrix_power(A, n - 1)
        M = np.eye(2, dtype=np.float64) - A_pow
        det = float(np.linalg.det(M))
        if abs(det) > 1e-10:
            s_init = np.linalg.solve(M, b_vec)

    x_out, _ = _run_from(s_init)
    return x_out


def solve_oscillator_axis_piecewise(
    forcing,
    omega_pos,
    zeta_pos,
    omega_neg,
    zeta_neg,
    dt,
    cuts=None,
    loop=False,
):
    """Integrate 1D piecewise asymmetric damped harmonic oscillator (Cai et al. 2018) with sub-stepped exact propagators.

    Uses ``(omega_pos, zeta_pos)`` when ``x >= 0`` and ``(omega_neg, zeta_neg)`` when ``x < 0``.
    Sub-steps at ``h_sub <= 1/120 s`` for frame-rate invariance across 24-120 fps, zero NaNs,
    and solves exact periodic loop closure (``< 1e-11``) via 2D Newton shooting when ``loop=True``.
    """
    f = np.asarray(forcing, dtype=np.float64).reshape(-1)
    n = len(f)
    if n == 0:
        return np.zeros(0, dtype=np.float64)

    wp = max(float(omega_pos), 1e-3)
    zp = max(float(zeta_pos), 0.0)
    wn = max(float(omega_neg), 1e-3)
    zn = max(float(zeta_neg), 0.0)
    if abs(wp - wn) < 1e-9 and abs(zp - zn) < 1e-9:
        return solve_oscillator_axis(f, wp, zp, dt, cuts=cuts, loop=loop)

    h = max(float(dt), 1e-6)
    sub = max(1, min(16, int(math.ceil(h * 120.0 - 1e-9))))
    h_sub = h / float(sub)

    Ap = propagator(wp, zp, h_sub)
    An = propagator(wn, zn, h_sub)
    ap00, ap01, ap10, ap11 = float(Ap[0, 0]), float(Ap[0, 1]), float(Ap[1, 0]), float(Ap[1, 1])
    an00, an01, an10, an11 = float(An[0, 0]), float(An[0, 1]), float(An[1, 0]), float(An[1, 1])
    inv_wp2 = 1.0 / (wp * wp)
    inv_wn2 = 1.0 / (wn * wn)

    c_mask = np.zeros(n, dtype=bool) if cuts is None else np.asarray(cuts, dtype=bool)
    f_list = [float(v) for v in f]
    c_list = [bool(v) for v in c_mask]

    def _static_eq(f_val):
        return f_val * inv_wp2 if f_val >= 0.0 else f_val * inv_wn2

    def _run_from(x0, v0, *, record=True):
        xs = np.empty(n, dtype=np.float64) if record else None
        x = float(x0)
        v = float(v0)
        if record:
            xs[0] = x
        inv_sub = 1.0 / float(sub)
        for k in range(n - 1):
            if c_list[k + 1]:
                x = _static_eq(f_list[k + 1])
                v = 0.0
                if record:
                    xs[k + 1] = x
                continue
            fk = f_list[k]
            df = f_list[k + 1] - fk
            for j in range(sub):
                f_mid = fk + df * ((j + 0.5) * inv_sub)
                if x > 0.0 or (x == 0.0 and (v > 0.0 or (v == 0.0 and f_mid >= 0.0))):
                    eq = f_mid * inv_wp2
                    dx = x - eq
                    x = ap00 * dx + ap01 * v + eq
                    v = ap10 * dx + ap11 * v
                else:
                    eq = f_mid * inv_wn2
                    dx = x - eq
                    x = an00 * dx + an01 * v + eq
                    v = an10 * dx + an11 * v
            if record:
                xs[k + 1] = x
        return xs, x, v

    sx, sv = _static_eq(f_list[0]), 0.0

    # Exact periodic orbit via linear warm-start + 2D Newton shooting on G(s) = F(s) - s = 0
    if loop and n >= 3 and not any(c_list[1:]) and min(zp, zn) > 1e-4:
        w_avg = 0.5 * (wp + wn)
        z_avg = 0.5 * (zp + zn)
        A_lin = propagator(w_avg, z_avg, h)
        inv_wa2 = 1.0 / (w_avg * w_avg)
        ls = np.zeros(2, dtype=np.float64)
        for k in range(n - 1):
            eq = 0.5 * (f_list[k] + f_list[k + 1]) * inv_wa2
            y = np.array([ls[0] - eq, ls[1]], dtype=np.float64)
            yn = A_lin @ y
            ls = np.array([yn[0] + eq, yn[1]], dtype=np.float64)
        M = np.eye(2, dtype=np.float64) - np.linalg.matrix_power(A_lin, n - 1)
        if abs(float(np.linalg.det(M))) > 1e-10:
            s0 = np.linalg.solve(M, ls)
            sx, sv = float(s0[0]), float(s0[1])

        for _ in range(10):
            _, fx, fv = _run_from(sx, sv, record=False)
            rx, rv = fx - sx, fv - sv
            res_norm = math.hypot(rx, rv)
            if res_norm < 1e-12:
                break
            ex = max(1e-7, 1e-6 * max(1.0, abs(sx)))
            ev = max(1e-7, 1e-6 * max(1.0, abs(sv)))
            _, fx_x, fv_x = _run_from(sx + ex, sv, record=False)
            _, fx_v, fv_v = _run_from(sx, sv + ev, record=False)
            j00 = (fx_x - fx) / ex - 1.0
            j10 = (fv_x - fv) / ex
            j01 = (fx_v - fx) / ev
            j11 = (fv_v - fv) / ev - 1.0
            det = j00 * j11 - j01 * j10
            if abs(det) < 1e-14:
                # Fallback: one fixed-point contraction step
                sx, sv = fx, fv
                continue
            dsx = -(j11 * rx - j01 * rv) / det
            dsv = -(-j10 * rx + j00 * rv) / det
            alpha = 1.0
            improved = False
            for _ls in range(5):
                nx, nv = sx + alpha * dsx, sv + alpha * dsv
                _, nfx, nfv = _run_from(nx, nv, record=False)
                if math.hypot(nfx - nx, nfv - nv) < res_norm:
                    sx, sv = nx, nv
                    improved = True
                    break
                alpha *= 0.5
            if not improved:
                break

    x_out, _, _ = _run_from(sx, sv, record=True)
    return x_out


def quat_from_axis_angle(axis, angle):
    """Return unit quaternion (w, x, y, z) for rotation of ``angle`` rad around ``axis``."""
    ax = np.asarray(axis, dtype=np.float64)
    n = float(np.linalg.norm(ax))
    if n < 1e-9 or abs(float(angle)) < 1e-9:
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)
    ax = ax / n
    half = 0.5 * float(angle)
    s = math.sin(half)
    return np.array([math.cos(half), ax[0] * s, ax[1] * s, ax[2] * s], dtype=np.float64)


def displacement_to_trs(
    disp_local,
    lever_length,
    tilt_share=0.55,
    squash_strength=0.45,
    *,
    allow_translate=True,
    allow_scale=True,
    squash_atten=1.0,
):
    """Map anchor-frame displacement ``disp_local`` (N, 3) (where +Y = outward n, +Z = up, +X = lateral)
    to local ``(loc, quat_wxyz, scale)`` with volume-preserving squash and apex compensation.
    """
    d = np.asarray(disp_local, dtype=np.float64).reshape(-1, 3)
    n_frames = len(d)
    ell = max(float(lever_length), 0.015)
    tau = max(0.0, min(1.0, float(tilt_share)))
    if not allow_translate:
        tau = 1.0
    kappa = max(0.0, min(1.0, float(squash_strength) * float(squash_atten))) if allow_scale else 0.0

    locs = np.zeros((n_frames, 3), dtype=np.float64)
    quats = np.zeros((n_frames, 4), dtype=np.float64)
    quats[:, 0] = 1.0
    scales = np.ones((n_frames, 3), dtype=np.float64)

    n_hat = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    for i in range(n_frames):
        dx, dy, dz = float(d[i, 0]), float(d[i, 1]), float(d[i, 2])
        d_n = dy
        d_t = np.array([dx, 0.0, dz], dtype=np.float64)
        dt_norm = float(np.linalg.norm(d_t))

        # Multi-axis volume-preserving squash-and-stretch (exact det = sx * sy * sz == 1.0):
        # - Outward normal strain (d_n along +Y): outward pull stretches +Y and narrows X/Z.
        # - Vertical bounce strain (d_z along +Z): landing drop (d_z < 0) squashes Z and bulges
        #   outward (+Y) & laterally (X); upward rebound (d_z > 0) elongates Z and narrows X/Y.
        # Bounded cleanly to prevent rim foldover on fitted garments while remaining visibly elastic.
        s_n = max(0.88, min(1.14, 1.0 + 0.65 * kappa * d_n / ell))
        s_v = max(0.88, min(1.12, 1.0 + 0.48 * kappa * dz / ell))
        inv_sn = 1.0 / math.sqrt(s_n)
        inv_sv = 1.0 / math.sqrt(s_v)
        sx = max(0.84, min(1.18, inv_sn * inv_sv))
        sy = max(0.84, min(1.18, s_n * inv_sv))
        sz = max(0.84, min(1.18, inv_sn * s_v))
        vol = sx * sy * sz
        if abs(vol - 1.0) > 1e-9:
            inv_cbrt = vol ** (-1.0 / 3.0)
            sx *= inv_cbrt
            sy *= inv_cbrt
            sz *= inv_cbrt
        scales[i] = (sx, sy, sz)

        # Apex-compensated translation: cancel normal-strain apex shift (s_n - 1)*ell while preserving
        # the vertical-impact outward bulge so landing squash visibly puffs outward.
        if allow_translate:
            loc_y = d_n - (s_n - 1.0) * ell
            locs[i] = ((1.0 - tau) * dx, loc_y, (1.0 - tau) * dz)

        # Tilt rotation around n x d_t so apex swings by tau * |d_t|
        if dt_norm > 1e-9 and tau > 1e-6:
            rot_axis = np.cross(n_hat, d_t)
            angle = math.atan2(tau * dt_norm, ell)
            angle = max(-math.radians(45.0), min(math.radians(45.0), angle))
            quats[i] = quat_from_axis_angle(rot_axis, angle)

    return locs, quats, scales


def solve_region_trajectory(
    anchor_pos,
    anchor_rot,
    rest_rot,
    params,
    *,
    fps=24.0,
    body_height=1.7,
    radius=0.08,
    lever_length=0.07,
    medial_gap=None,
    medial_sign=None,
    unit_scale=1.0,
    loop=False,
    cuts=None,
    allow_translate=True,
    allow_scale=True,
    squash_atten=1.0,
    gravity_world=GRAVITY_WORLD,
):
    """Solve one soft-tissue region over a sampled anchor trajectory.

    Anchor frame convention (right-handed, X = Y x Z):
      +Y = outward normal from chest wall / pelvis toward apex
      +Z = anatomical up along torso/pelvis
      +X = lateral axis (medial direction is +X for BREAST_L / GLUTE_R and -X for BREAST_R / GLUTE_L,
           or explicitly overridden via ``medial_sign`` in {+1, -1}).
    """
    pos = np.asarray(anchor_pos, dtype=np.float64).reshape(-1, 3)
    rot = orthonormalize_rotations(anchor_rot)
    r_rest = orthonormalize_rotations(np.asarray(rest_rot, dtype=np.float64).reshape(1, 3, 3))[0]
    n_frames = len(pos)
    fps_val = max(1.0, float(fps))
    dt = 1.0 / fps_val

    if n_frames == 0:
        z3 = np.zeros((0, 3), dtype=np.float64)
        z4 = np.zeros((0, 4), dtype=np.float64)
        return {
            "loc": z3, "quat_wxyz": z4, "scale": z3, "disp_local": z3,
            "cuts": [], "peak_offset_m": 0.0, "settle_time_s": 0.0, "nyquist_clamped": False,
        }

    # Scene-unit / non-meter gravity scaling so 170-cm or scaled scenes behave identically to 1.7m scenes.
    u_sc = max(1e-4, float(unit_scale))
    h_val = max(1e-4, float(body_height))
    if abs(u_sc - 1.0) > 1e-4:
        grav_unit_scale = 1.0 / u_sc
    elif h_val < 0.25 or h_val > 6.0:
        grav_unit_scale = h_val / 1.7
    else:
        grav_unit_scale = 1.0

    # Nyquist safety cap: keep omega <= 2*pi*(fps/4) so discrete frames never alias.
    req_hz = float(params["frequency_hz"])
    max_hz = max(0.5, 0.25 * fps_val)
    eff_hz = min(req_hz, max_hz)
    nyquist_clamped = req_hz > max_hz + 1e-6
    omega = 2.0 * math.pi * eff_hz
    zeta = float(params["damping_ratio"])
    gain = float(params["mass_gain"])
    g_scale = float(params.get("gravity_scale", 1.0))

    cut_mask = detect_cuts(pos, rot, body_height=body_height) if cuts is None else np.asarray(cuts, dtype=bool)
    acc_world = compute_accelerations(
        pos, dt, cuts=cut_mask, max_g=8.0, loop=loop, gravity_scale_units=grav_unit_scale,
    )

    g_vec = np.asarray(gravity_world, dtype=np.float64).reshape(3) * (g_scale * grav_unit_scale)
    g_bind_local = r_rest.T @ g_vec

    # Forcing in anchor frame: f = m * (R^T (g - a_c) - g_bind)
    forcing = np.empty((n_frames, 3), dtype=np.float64)
    for i in range(n_frames):
        forcing[i] = gain * (rot[i].T @ (g_vec - acc_world[i]) - g_bind_local)

    # Resolve inward medial direction (+1 or -1 along local X) before solving so medial wall cushioning
    # and cleavage stop share one consistent anatomical sign.
    if medial_sign is not None and int(medial_sign) in (-1, 1):
        inward_sign = int(medial_sign)
    else:
        kind = str(params.get("kind", "BREAST")).upper()
        side = str(params.get("side", "L")).upper()
        # With X = Y x Z: BREAST (+Y forward) has +X pointing right -> L medial is +X, R medial is -X.
        # GLUTE (+Y rearward) has +X pointing left -> L medial is -X, R medial is +X.
        if kind == "BREAST":
            inward_sign = 1 if side == "L" else -1
        else:
            inward_sign = -1 if side == "L" else 1

    # Anisotropic 3-axis piecewise asymmetric damped oscillator (Scurr et al. 2009 + Cai et al. 2018):
    # - Lateral (X): firmer medially toward sternum/cleavage, freer laterally.
    # - Outward/inward normal (Y): elastic wall resistance inward (-Y) vs freer outward protrusion (+Y).
    # - Vertical (Z): softer downward drop (-Z) with firmer upward elastic rebound (+Z).
    wx_out, zx_out = 1.10 * omega, min(3.0, zeta * 1.08)
    wx_med, zx_med = 1.38 * omega, min(3.0, zeta * 1.25)
    wx_pos, zx_pos = (wx_med, zx_med) if inward_sign > 0 else (wx_out, zx_out)
    wx_neg, zx_neg = (wx_out, zx_out) if inward_sign > 0 else (wx_med, zx_med)

    wy_pos, zy_pos = 1.12 * omega, min(3.0, zeta * 1.08)
    wy_neg, zy_neg = 1.75 * omega, min(3.0, zeta * 1.40)

    wz_pos, zz_pos = 1.12 * omega, min(3.0, zeta * 1.05)
    wz_neg, zz_neg = 0.90 * omega, max(0.02, zeta * 0.92)

    axis_cfg = (
        (wx_pos, zx_pos, wx_neg, zx_neg),
        (wy_pos, zy_pos, wy_neg, zy_neg),
        (wz_pos, zz_pos, wz_neg, zz_neg),
    )
    raw_x = np.empty((n_frames, 3), dtype=np.float64)
    for axis, (wp, zp, wn, zn) in enumerate(axis_cfg):
        raw_x[:, axis] = solve_oscillator_axis_piecewise(
            forcing[:, axis], wp, zp, wn, zn, dt, cuts=cut_mask, loop=loop,
        )

    # Asymmetric anatomical limits (in scene units matching radius)
    r_m = max(0.015 * grav_unit_scale, float(radius))
    lim_out = float(params["limit_out"]) * r_m
    lim_in = float(params["limit_in"]) * r_m
    lim_up = float(params["limit_up"]) * r_m
    lim_down = float(params["limit_down"]) * r_m
    lim_lat = float(params["limit_lat"]) * r_m

    # Medial cleavage / inter-lobe stop: cap inward lateral travel at half the measured gap.
    lim_x_pos = lim_lat
    lim_x_neg = lim_lat
    if medial_gap is not None and float(medial_gap) > 0.0:
        half_gap = max(0.002 * grav_unit_scale, 0.5 * float(medial_gap))
        if inward_sign > 0:
            lim_x_pos = min(lim_x_pos, half_gap)
        else:
            lim_x_neg = min(lim_x_neg, half_gap)

    disp = np.empty_like(raw_x)
    disp[:, 0] = soft_limit_asym(raw_x[:, 0], lim_x_pos, lim_x_neg)
    disp[:, 1] = soft_limit_asym(raw_x[:, 1], lim_out, lim_in)
    disp[:, 2] = soft_limit_asym(raw_x[:, 2], lim_up, lim_down)

    locs, quats, scales = displacement_to_trs(
        disp,
        lever_length=lever_length,
        tilt_share=float(params["tilt_share"]),
        squash_strength=float(params["squash_strength"]),
        allow_translate=allow_translate,
        allow_scale=allow_scale,
        squash_atten=squash_atten,
    )

    norms = np.linalg.norm(disp, axis=1)
    peak_offset_m = float(norms.max()) if len(norms) else 0.0
    # Approximate settle time: last frame exceeding 5% of peak offset (or 0.2 mm scaled)
    thresh = max(0.0002 * grav_unit_scale, 0.05 * peak_offset_m)
    active_idx = np.flatnonzero(norms > thresh)
    settle_time_s = float(active_idx[-1]) * dt if len(active_idx) else 0.0

    return {
        "loc": locs,
        "quat_wxyz": quats,
        "scale": scales,
        "disp_local": disp,
        "cuts": [int(i) for i in np.flatnonzero(cut_mask)],
        "peak_offset_m": round(peak_offset_m, 6),
        "settle_time_s": round(settle_time_s, 4),
        "nyquist_clamped": bool(nyquist_clamped),
        "effective_hz": round(eff_hz, 4),
    }


def generate_test_bounce_trajectory(
    rest_pos,
    rest_rot,
    *,
    body_height=1.7,
    fps=60.0,
    hops=2,
    hop_period_s=0.5,
    hold_s=1.0,
):
    """Synthesize a smooth vertical hop + settle trajectory for TEST_BOUNCE preview."""
    h_val = max(0.5, min(3.0, float(body_height)))
    amp = 0.06 * h_val
    fps_val = max(15.0, float(fps))
    dt = 1.0 / fps_val
    period = max(0.2, float(hop_period_s))
    n_hops = max(1, int(hops))
    total_t = n_hops * period + max(0.3, float(hold_s))
    n_frames = max(12, int(round(total_t * fps_val)) + 1)

    base_p = np.asarray(rest_pos, dtype=np.float64).reshape(3)
    base_r = orthonormalize_rotations(np.asarray(rest_rot, dtype=np.float64).reshape(1, 3, 3))[0]

    pos = np.repeat(base_p[None, :], n_frames, axis=0)
    rot = np.repeat(base_r[None, :, :], n_frames, axis=0)
    hop_end_t = n_hops * period
    for i in range(n_frames):
        t = i * dt
        if t <= hop_end_t:
            dz = 0.5 * amp * (1.0 - math.cos(2.0 * math.pi * t / period))
            # Subtle counter-sway during hops so lateral motion is visible too
            dx = 0.08 * amp * math.sin(2.0 * math.pi * t / (2.0 * period))
            pos[i, 2] += dz
            pos[i, 0] += dx
    return pos, rot, fps_val


def convert_to_runtime_params(
    freq_hz,
    zeta,
    lever_length,
    *,
    dt=1.0 / 60.0,
    max_angle_deg=24.0,
    region_key="BREAST_L",
):
    """Convert continuous (freq_hz, zeta) to pole-matched VRM 1.0, Godot, KawaiiPhysics & VRChat PhysBone params.

    Matches discrete Verlet step poles at ``dt`` (1/60 s):
      a = exp(-2*zeta*omega*dt)
      b = 1 + a - 2*sqrt(a)*cos(omega_d*dt)  (cosh when overdamped)
      VRM / Godot: drag = 1 - a, stiffness = b * L / dt
      Kawaii:      Stiffness = b, Damping = 1 - a / (1 - b)
    """
    f = max(0.3, float(freq_hz))
    z = max(0.02, float(zeta))
    L = max(0.015, float(lever_length))
    h = max(1e-4, float(dt))
    w = 2.0 * math.pi * f

    a = math.exp(-2.0 * z * w * h)
    if z < 1.0:
        wd = w * math.sqrt(max(0.0, 1.0 - z * z))
        c_term = math.cos(wd * h)
    else:
        wk = w * math.sqrt(max(0.0, z * z - 1.0))
        c_term = math.cosh(min(wk * h, 20.0))
    b = max(1e-4, min(0.99, 1.0 + a - 2.0 * math.sqrt(max(a, 1e-12)) * c_term))

    # Pole-matched VRM 1.0 / Godot SpringBone with length renormalisation (matches Kawaii damping formula)
    one_minus_b = max(1e-4, 1.0 - b)
    vrm_drag = max(0.01, min(0.99, 1.0 - a / one_minus_b))
    vrm_stiffness = max(0.01, min(4.0, b * L / (h * one_minus_b)))

    kawaii_stiff = max(0.01, min(0.98, b))
    kawaii_damp = max(0.01, min(0.98, 1.0 - a / one_minus_b))

    # VRChat PhysBone v1.1 heuristic starting point (no closed-form published frequency formula)
    pb_pull = max(0.05, min(0.95, 0.12 + 0.14 * f))
    pb_spring = max(0.05, min(0.95, max(0.08, 0.88 - 1.3 * z)))
    pb_stiff = max(0.05, min(0.95, 0.25 + 0.5 * z))
    is_glute = REGION_SPECS.get(str(region_key).upper(), {}).get("kind") == "GLUTE"
    hit_radius = 0.045 if is_glute else 0.035

    return {
        "pole_match": {"dt": round(h, 6), "a": round(a, 6), "b": round(b, 6)},
        "vrm": {
            "stiffness": round(vrm_stiffness, 4),
            "drag_force": round(vrm_drag, 4),
            "gravity_power": 0.0,  # Model rest shape already includes standing sag
            "gravity_dir": [0.0, -1.0, 0.0],
            "hit_radius": hit_radius,
            "center_bone": "",
            "collider_groups": [],
        },
        "godot": {
            "stiffness": round(vrm_stiffness, 4),
            "drag": round(vrm_drag, 4),
            "gravity": 0.0,
            "gravity_direction": [0.0, -1.0, 0.0],
            "radius": hit_radius,
            "extend_end_bone_length": round(L, 5),
        },
        "vrchat": {
            "integration_type": "Advanced",
            "pull": round(pb_pull, 4),
            "spring": round(pb_spring, 4),
            "momentum": round(pb_spring, 4),
            "stiffness": round(pb_stiff, 4),
            "gravity": 0.0,
            "gravity_falloff": 1.0,
            "immobile_type": "AllMotion",
            "immobile": round(0.35 if is_glute else 0.22, 4),
            "max_angle": round(float(max_angle_deg), 2),
            "max_stretch": round(0.08 if is_glute else 0.14, 3),
            "max_squish": round(0.06 if is_glute else 0.10, 3),
            "radius": hit_radius,
            "tuning_note": "Starting preset (VRChat PhysBone has no closed-form frequency formula).",
        },
        "unreal": {
            "experimental": True,
            "kawaii_physics": {
                "Damping": round(kawaii_damp, 4),
                "Stiffness": round(kawaii_stiff, 4),
                "WorldDampingLocation": 0.65,
                "WorldDampingRotation": 0.65,
                "Radius": round(hit_radius * 100.0, 2),  # Unreal centimeters
                "LimitAngle": round(float(max_angle_deg), 2),
                "DummyBoneLength": round(L * 100.0, 2),
            },
            "anim_dynamics": {
                "LinearSpringConstant": round(w * w * 0.08, 2),
                "AngularSpringConstant": round(w * w * 0.12, 2),
                "LinearDamping": round(min(1.0, z * 1.4), 3),
                "AngularDamping": round(min(1.0, z * 1.4), 3),
                "GravityScale": 0.0,
                "BoxExtentCm": [round(hit_radius * 100.0, 2)] * 3,
                "AngularLimitDeg": round(float(max_angle_deg), 2),
            },
        },
    }


def reduce_keyframes(frames, values, tol=1e-4, cut_indices=()):
    """Reduce 1D sampled curve ``(frames, values)`` within ``tol`` via Ramer-Douglas-Peucker, preserving cuts.

    Returns ``(kept_indices, is_constant)``. Always keeps endpoints and frames adjacent to cuts.
    """
    vals = np.asarray(values, dtype=np.float64).reshape(-1)
    n = len(vals)
    if n == 0:
        return [], True
    if n == 1:
        return [0], True
    vmin, vmax = float(vals.min()), float(vals.max())
    if vmax - vmin <= max(1e-7, float(tol) * 0.25):
        return [0], True

    fr = np.asarray(frames, dtype=np.float64).reshape(-1)
    cut_set = {int(c) for c in (cut_indices or ()) if 0 < int(c) < n}
    # Split around cuts so interpolation never blends across a cut
    breaks = sorted({0, n - 1} | cut_set | {c - 1 for c in cut_set if c - 1 >= 0})

    kept = set(breaks)
    for seg_i in range(len(breaks) - 1):
        a, b = breaks[seg_i], breaks[seg_i + 1]
        if b <= a + 1:
            continue
        stack = [(a, b)]
        while stack:
            i0, i1 = stack.pop()
            if i1 <= i0 + 1:
                continue
            t0, t1 = fr[i0], fr[i1]
            v0, v1 = vals[i0], vals[i1]
            span_t = max(t1 - t0, 1e-9)
            t_mid = (fr[i0 + 1:i1] - t0) / span_t
            interp = v0 + t_mid * (v1 - v0)
            errs = np.abs(vals[i0 + 1:i1] - interp)
            rel_max = int(np.argmax(errs))
            if float(errs[rel_max]) > float(tol):
                mid = i0 + 1 + rel_max
                kept.add(mid)
                stack.append((i0, mid))
                stack.append((mid, i1))

    return sorted(kept), False
