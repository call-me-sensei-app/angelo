# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic painterly brush dynamics, SplitMix64 counter PRNG, tip mip pyramids & pulled-string stabilizer."""

import math

import numpy as np

from .brush_spec import BUILTIN_TIPS, default_brush_config
from .brush_tips import (  # noqa: F401  re-exported public API
    TipMipSet,
    _TIP_MIP_CACHE,
    build_tip_mips_u16,
    choose_mip,
    clear_tip_mip_cache,
)

# Counter-based PRNG purpose tags: adding a new dynamic never shifts existing random streams!
P_SIZE = 1
P_ANGLE = 2
P_ROUND = 3
P_FLIP_X = 4
P_FLIP_Y = 5
P_SCAT_X = 6
P_SCAT_Y = 7
P_COUNT = 8
P_FLOW = 9
P_OPAC = 10
P_FGBG = 11
P_HUE = 12
P_SAT = 13
P_BRI = 14
P_ROUGH = 15
P_HEIGHT = 16
P_DUAL_SX = 17
P_DUAL_SY = 18
P_DUAL_FLIP = 19
P_DUAL_ANG = 20

_MASK64 = 0xFFFFFFFFFFFFFFFF


def splitmix64(x):
    """64-bit SplitMix finalizer (exact bit behavior across Python / C++ / 3 OSes)."""
    z = (int(x) + 0x9E3779B97F4A7C15) & _MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return (z ^ (z >> 31)) & _MASK64


def rand_u32(seed, dab_idx, purpose):
    h = splitmix64((int(seed) & 0xFFFFFFFF) ^ ((int(dab_idx) & 0xFFFFFFFF) << 32) ^ (int(purpose) * 0x517CC1B727220A95))
    return (h >> 32) & 0xFFFFFFFF


def rand_f01(seed, dab_idx, purpose):
    """Uniform float in [0, 1) from counter-based SplitMix64."""
    return float(rand_u32(seed, dab_idx, purpose)) / 4294967296.0


def rand_signed(seed, dab_idx, purpose):
    """Uniform float in [-1, 1)."""
    return 2.0 * rand_f01(seed, dab_idx, purpose) - 1.0


def _eval_control(ctrl_cfg, pressure, tilt_mag, has_tablet, dab_idx):
    ctrl = str((ctrl_cfg or {}).get("control") or "OFF").upper()
    if ctrl == "PEN_PRESSURE":
        return float(pressure) if has_tablet else 1.0
    if ctrl == "PEN_TILT":
        return float(tilt_mag) if has_tablet else 1.0
    if ctrl == "FADE":
        fade = max(1, int((ctrl_cfg or {}).get("fade") or 25))
        return max(0.0, 1.0 - float(dab_idx) / float(fade))
    return 1.0


def _apply_dyn_factor(ctrl_cfg, pressure, tilt_mag, has_tablet, seed, dab_idx, purpose):
    jitter = max(0.0, min(1.0, float((ctrl_cfg or {}).get("jitter", 0.0))))
    floor = max(0.0, min(1.0, float((ctrl_cfg or {}).get("min", 0.0))))
    c_val = _eval_control(ctrl_cfg, pressure, tilt_mag, has_tablet, dab_idx)
    f = c_val
    if jitter > 0.0:
        f *= 1.0 - jitter * rand_f01(seed, dab_idx, purpose)
    return max(floor, min(1.0, f))


def _rgb_to_hsv(r, g, b):
    mx = max(r, g, b)
    mn = min(r, g, b)
    df = mx - mn
    if df < 1e-7:
        h = 0.0
    elif mx == r:
        h = ((g - b) / df) % 6.0
    elif mx == g:
        h = (b - r) / df + 2.0
    else:
        h = (r - g) / df + 4.0
    h = (h / 6.0) % 1.0
    s = 0.0 if mx < 1e-7 else df / mx
    return h, s, mx


def _hsv_to_rgb(h, s, v):
    h6 = (h % 1.0) * 6.0
    i = int(math.floor(h6))
    f = h6 - i
    p = v * (1.0 - s)
    q = v * (1.0 - f * s)
    t = v * (1.0 - (1.0 - f) * s)
    return (
        (v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)
    )[i % 6]


def _eval_color_rmh(fg_rgb, rmh_base, color_cfg, pressure, tilt_mag, has_tablet, seed, dab_idx):
    c_idx = dab_idx if bool(color_cfg.get("per_tip", True)) else 0
    bg = color_cfg.get("background") or (0.12, 0.35, 0.42, 1.0)
    fgbg_cfg = color_cfg.get("fg_bg") or {}
    fgbg_j = max(0.0, min(1.0, float(fgbg_cfg.get("jitter", 0.0))))
    fgbg_c = str(fgbg_cfg.get("control") or "OFF").upper()
    mix_t = 0.0
    if fgbg_c != "OFF":
        mix_t = 1.0 - _eval_control(fgbg_cfg, pressure, tilt_mag, has_tablet, c_idx)
    if fgbg_j > 0.0:
        mix_t = max(0.0, min(1.0, mix_t + (rand_f01(seed, c_idx, P_FGBG) - mix_t) * fgbg_j if fgbg_c != "OFF" else fgbg_j * rand_f01(seed, c_idx, P_FGBG)))
    r = float(fg_rgb[0]) * (1.0 - mix_t) + float(bg[0]) * mix_t
    g = float(fg_rgb[1]) * (1.0 - mix_t) + float(bg[1]) * mix_t
    b = float(fg_rgb[2]) * (1.0 - mix_t) + float(bg[2]) * mix_t
    hj = float(color_cfg.get("hue", 0.0))
    sj = float(color_cfg.get("saturation", 0.0))
    bj = float(color_cfg.get("brightness", 0.0))
    pur = float(color_cfg.get("purity", 0.0))
    if hj > 0.0 or sj > 0.0 or bj > 0.0 or abs(pur) > 1e-6:
        h, s, v = _rgb_to_hsv(r, g, b)
        if hj > 0.0:
            h = (h + 0.5 * hj * rand_signed(seed, c_idx, P_HUE)) % 1.0
        if abs(pur) > 1e-6:
            s = max(0.0, min(1.0, s + pur * (1.0 - s if pur > 0 else s)))
        if sj > 0.0:
            s = max(0.0, min(1.0, s + sj * rand_signed(seed, c_idx, P_SAT)))
        if bj > 0.0:
            v = max(0.0, min(1.0, v + bj * rand_signed(seed, c_idx, P_BRI)))
        r, g, b = _hsv_to_rgb(h, s, v)
    rgh = float(rmh_base[0])
    mtl = float(rmh_base[1])
    hgt = float(rmh_base[2])
    rj = float(color_cfg.get("roughness", 0.0))
    hj_p = float(color_cfg.get("height", 0.0))
    if rj > 0.0:
        rgh = max(0.0, min(1.0, rgh + 0.5 * rj * rand_signed(seed, dab_idx, P_ROUGH)))
    if hj_p > 0.0:
        hgt = max(0.0, min(1.0, hgt + 0.5 * hj_p * rand_signed(seed, dab_idx, P_HEIGHT)))
    return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b))), (rgh, mtl, hgt)


def _tangent_basis(normal, dir_hint=None):
    """Smooth orthonormal tangent frame (Duff et al. 2017 — no jump at |n.z| = 0.9)."""
    n = np.asarray(normal, dtype=np.float64)
    nl = float(np.linalg.norm(n))
    n = (n / nl) if nl > 1e-8 else np.array((0.0, 0.0, 1.0), dtype=np.float64)
    if dir_hint is not None:
        d = np.asarray(dir_hint, dtype=np.float64)
        d = d - float(np.dot(d, n)) * n
        dl = float(np.linalg.norm(d))
        if dl > 1e-6:
            t = d / dl
            b = np.cross(n, t)
            return t, b, n
    sign = 1.0 if n[2] >= 0.0 else -1.0
    a = -1.0 / (sign + n[2])
    b_xy = n[0] * n[1] * a
    t = np.array((1.0 + sign * n[0] * n[0] * a, sign * b_xy, -sign * n[0]), dtype=np.float64)
    b = np.array((b_xy, sign + n[1] * n[1] * a, -n[1]), dtype=np.float64)
    return t, b, n


def _mirror_dab_local_x(dab):
    """Mirror a finished SURFACE dab across object-local X (reusing identical color/randomness)."""
    m = dict(dab)
    cx, cy, cz = dab["center"]
    ux, uy, uz = dab["inv_u"]
    vx, vy, vz = dab["inv_v"]
    nx, ny, nz = dab["normal"]
    lo = dab["lo"]
    hi = dab["hi"]
    m["center"] = (-cx, cy, cz)
    m["inv_u"] = (-ux, uy, uz)
    m["inv_v"] = (-vx, vy, vz)
    m["normal"] = (-nx, ny, nz)
    m["lo"] = (-hi[0], lo[1], lo[2])
    m["hi"] = (-lo[0], hi[1], hi[2])
    return m


def _make_surface_dab(center, tangent, bitangent, normal, radius, roundness, angle_rad, flip_x, flip_y,
                      flow, opacity, hardness, color, rmh, tip_idx, mip_idx, seq, flags):
    r = max(1e-5, float(radius))
    rnd = max(0.01, min(1.0, float(roundness)))
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    ru = ca * tangent + sa * bitangent
    rv = -sa * tangent + ca * bitangent
    sx = (-1.0 if flip_x else 1.0) / r
    sy = (-1.0 if flip_y else 1.0) / max(1e-5, r * rnd)
    inv_u = (float(ru[0] * sx), float(ru[1] * sx), float(ru[2] * sx))
    inv_v = (float(rv[0] * sy), float(rv[1] * sy), float(rv[2] * sy))
    half_depth = max(1e-4, 0.55 * r)
    # Tight object-space AABB around the oriented splat box
    ext = np.abs(ru) * r + np.abs(rv) * (r * rnd) + np.abs(normal) * half_depth
    c = np.asarray(center, dtype=np.float64)
    return {
        "center": (float(c[0]), float(c[1]), float(c[2])),
        "inv_u": inv_u,
        "inv_v": inv_v,
        "normal": (float(normal[0]), float(normal[1]), float(normal[2])),
        "inv_depth": float(1.0 / half_depth),
        "flow": float(flow),
        "opacity": float(opacity),
        "hardness": float(hardness),
        "color": (float(color[0]), float(color[1]), float(color[2])),
        "rmh": (float(rmh[0]), float(rmh[1]), float(rmh[2])),
        "lo": (float(c[0] - ext[0]), float(c[1] - ext[1]), float(c[2] - ext[2])),
        "hi": (float(c[0] + ext[0]), float(c[1] + ext[1]), float(c[2] + ext[2])),
        "tip": int(tip_idx),
        "mip": int(mip_idx),
        "udim": 0,
        "seq": int(seq),
        "flags": int(flags),
    }


def _make_texel_dab(cx, cy, udim, radius_px, roundness, angle_rad, flip_x, flip_y,
                    flow, opacity, hardness, color, rmh, tip_idx, mip_idx, seq, flags, res):
    r = max(0.5, float(radius_px))
    rnd = max(0.01, min(1.0, float(roundness)))
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    sx = (-1.0 if flip_x else 1.0) / r
    sy = (-1.0 if flip_y else 1.0) / max(0.5, r * rnd)
    inv_u = (float(ca * sx), float(sa * sx), 0.0)
    inv_v = (float(-sa * sy), float(ca * sy), 0.0)
    ext_x = r * abs(ca) + (r * rnd) * abs(sa) + 2.0
    ext_y = r * abs(sa) + (r * rnd) * abs(ca) + 2.0
    x0 = max(0.0, math.floor(cx - ext_x))
    y0 = max(0.0, math.floor(cy - ext_y))
    x1 = min(float(res), math.ceil(cx + ext_x))
    y1 = min(float(res), math.ceil(cy + ext_y))
    return {
        "center": (float(cx), float(cy), 0.0),
        "inv_u": inv_u,
        "inv_v": inv_v,
        "normal": (0.0, 0.0, 1.0),
        "inv_depth": 1.0,
        "flow": float(flow),
        "opacity": float(opacity),
        "hardness": float(hardness),
        "color": (float(color[0]), float(color[1]), float(color[2])),
        "rmh": (float(rmh[0]), float(rmh[1]), float(rmh[2])),
        "lo": (x0, y0, 0.0),
        "hi": (x1, y1, 0.0),
        "tip": int(tip_idx),
        "mip": int(mip_idx),
        "udim": int(udim),
        "seq": int(seq),
        "flags": int(flags),
    }


def _resample_path(samples, step_len, carry=0.0, max_out=65536):
    """Arc-length resampler returning ``(resampled_samples, new_carry)``."""
    if not samples:
        return [], carry
    step = max(1e-5, float(step_len))
    out = []
    if len(samples) == 1:
        if carry <= 1e-9:
            out.append(dict(samples[0]))
            return out, step
        return [], carry
    dist_left = carry
    if dist_left <= 1e-9:
        out.append(dict(samples[0]))
        dist_left = step
    for a, b in zip(samples[:-1], samples[1:]):
        pa = np.asarray(a["pos"], dtype=np.float64)
        pb = np.asarray(b["pos"], dtype=np.float64)
        seg = pb - pa
        slen = float(np.linalg.norm(seg))
        if slen < 1e-8:
            continue
        t_dir = seg / slen
        explicit_dir = a.get("dir") if a.get("dir_frozen") else None
        cursor = dist_left
        while cursor <= slen and len(out) < max_out:
            f = cursor / slen
            p = pa + seg * f
            na = np.asarray(a.get("normal", (0.0, 0.0, 1.0)), dtype=np.float64)
            nb = np.asarray(b.get("normal", (0.0, 0.0, 1.0)), dtype=np.float64)
            n = na * (1.0 - f) + nb * f
            nl = float(np.linalg.norm(n))
            n = (n / nl) if nl > 1e-8 else np.array((0.0, 0.0, 1.0))
            out.append({
                "pos": tuple(float(v) for v in p),
                "normal": tuple(float(v) for v in n),
                "dir": tuple(float(v) for v in (explicit_dir if explicit_dir is not None else t_dir)),
                "pressure": float(a.get("pressure", 1.0)) * (1.0 - f) + float(b.get("pressure", 1.0)) * f,
                "tilt": (
                    float(a.get("tilt", (0.0, 0.0))[0]) * (1.0 - f) + float(b.get("tilt", (0.0, 0.0))[0]) * f,
                    float(a.get("tilt", (0.0, 0.0))[1]) * (1.0 - f) + float(b.get("tilt", (0.0, 0.0))[1]) * f,
                ),
                "has_tablet": bool(a.get("has_tablet", False) or b.get("has_tablet", False)),
                "udim": int(a.get("udim", 1001)),
            })
            cursor += step
        dist_left = cursor - slen
    return out, max(0.0, dist_left)


def generate_stroke_dabs(samples, brush_cfg, *, base_radius, base_hardness, base_flow, base_opacity,
                         fg_rgb, rmh_base, seed, main_tip_set, dual_tip_set=None,
                         footprint="SURFACE", resolution=512, texels_per_unit=512.0,
                         mirror_x=False, seq_start=0, main_carry=0.0, dual_carry=0.0,
                         initial_dir=None, pressure_gamma=1.0, tilt_gamma=1.0, tilt_aspect_strength=0.65):
    """Expand stroke samples into deterministic finished main (+ dual) dabs ready for C++ or NumPy."""
    cfg = brush_cfg or default_brush_config()
    tip_cfg = cfg.get("tip") or {}
    shp_cfg = cfg.get("shape") or {}
    sct_cfg = cfg.get("scatter") or {}
    trn_cfg = cfg.get("transfer") or {}
    col_cfg = cfg.get("color") or {}
    dual_cfg = cfg.get("dual")

    spacing = max(0.01, float(tip_cfg.get("spacing", 0.25)))
    diam = max(1e-4, 2.0 * float(base_radius))
    # Pressure-aware spacing prevents beaded light tablet strokes
    sz_ctrl = str((shp_cfg.get("size") or {}).get("control") or "OFF").upper()
    step_scale = 1.0
    if sz_ctrl == "PEN_PRESSURE" and samples:
        has_t = any(bool(s.get("has_tablet", False)) for s in samples)
        if has_t:
            avg_p = sum(float(s.get("pressure", 1.0)) for s in samples) / float(len(samples))
            step_scale = max(0.25, min(1.0, avg_p))
    main_step = spacing * diam * step_scale
    main_pts, new_main_carry = _resample_path(samples, main_step, carry=main_carry)

    dabs = []
    seq = int(seq_start)
    init_d = initial_dir
    base_ang = math.radians(float(tip_cfg.get("angle", 0.0)))
    base_rnd = max(0.01, min(1.0, float(tip_cfg.get("roundness", 1.0))))
    base_fx = bool(tip_cfg.get("flip_x", False))
    base_fy = bool(tip_cfg.get("flip_y", False))
    ang_ctrl = str((shp_cfg.get("angle") or {}).get("control") or "OFF").upper()
    ang_jit = max(0.0, min(1.0, float((shp_cfg.get("angle") or {}).get("jitter", 0.0))))
    scat_amt = max(0.0, float(sct_cfg.get("amount", 0.0)))
    scat_both = bool(sct_cfg.get("both_axes", False))
    scat_cnt = max(1, min(16, int(sct_cfg.get("count", 1))))
    scat_cj = max(0.0, min(1.0, float(sct_cfg.get("count_jitter", 0.0))))

    for pt in main_pts:
        d_vec = pt.get("dir")
        if init_d is None and d_vec is not None and float(np.linalg.norm(d_vec)) > 1e-6:
            init_d = d_vec
        has_tab = bool(pt.get("has_tablet", False))
        p_raw = max(0.0, min(1.0, float(pt.get("pressure", 1.0))))
        p_val = (p_raw ** max(0.15, min(6.0, float(pressure_gamma)))) if has_tab else 1.0
        tx, ty = pt.get("tilt", (0.0, 0.0))
        t_mag = min(1.0, math.hypot(tx, ty))
        t_val = (t_mag ** max(0.15, min(6.0, float(tilt_gamma)))) if has_tab else 0.0
        t_ang = math.atan2(ty, tx) if (has_tab and t_mag > 1e-4) else 0.0

        n_dabs = scat_cnt
        if scat_cj > 0.0 and scat_cnt > 1:
            n_dabs = max(1, int(round(scat_cnt * (1.0 - scat_cj * rand_f01(seed, seq, P_COUNT)))))

        s_tan, s_bitan, nrm = _tangent_basis(pt.get("normal", (0.0, 0.0, 1.0)), d_vec if footprint == "SURFACE" else None)
        if footprint == "SURFACE":
            if ang_ctrl == "DIRECTION":
                tan, bitan = s_tan, s_bitan
            elif ang_ctrl == "INITIAL_DIRECTION" and init_d is not None:
                tan, bitan, nrm = _tangent_basis(pt.get("normal", (0.0, 0.0, 1.0)), init_d)
            else:
                tan, bitan, nrm = _tangent_basis(pt.get("normal", (0.0, 0.0, 1.0)), None)
        else:
            tan, bitan = s_tan, s_bitan
        for _ in range(n_dabs):
            sz_f = _apply_dyn_factor(shp_cfg.get("size"), p_val, t_val, has_tab, seed, seq, P_SIZE)
            rnd_f = _apply_dyn_factor(shp_cfg.get("roundness"), p_val, t_val, has_tab, seed, seq, P_ROUND)
            flw_f = _apply_dyn_factor(trn_cfg.get("flow"), p_val, t_val, has_tab, seed, seq, P_FLOW)
            opc_f = _apply_dyn_factor(trn_cfg.get("opacity"), p_val, t_val, has_tab, seed, seq, P_OPAC)
            eff_rad = max(1e-4, float(base_radius) * sz_f)
            eff_rnd = max(0.01, min(1.0, base_rnd * rnd_f / (1.0 + max(0.0, float(tilt_aspect_strength)) * t_val)))
            ang = base_ang
            if ang_ctrl == "DIRECTION" and d_vec is not None:
                ang += math.atan2(d_vec[1], d_vec[0]) if footprint == "TEXEL" else 0.0
            elif ang_ctrl == "INITIAL_DIRECTION" and init_d is not None and footprint == "TEXEL":
                ang += math.atan2(init_d[1], init_d[0])
            elif ang_ctrl == "PEN_TILT" and has_tab:
                ang += t_ang
            elif ang_ctrl == "PEN_PRESSURE" and has_tab:
                ang += p_val * math.pi
            if ang_jit > 0.0:
                ang += ang_jit * math.pi * rand_signed(seed, seq, P_ANGLE)
            fx = base_fx ^ (bool(shp_cfg.get("flip_x_jitter", False)) and rand_f01(seed, seq, P_FLIP_X) >= 0.5)
            fy = base_fy ^ (bool(shp_cfg.get("flip_y_jitter", False)) and rand_f01(seed, seq, P_FLIP_Y) >= 0.5)
            col_rgb, rmh = _eval_color_rmh(fg_rgb, rmh_base, col_cfg, p_val, t_val, has_tab, seed, seq)
            off_perp = scat_amt * diam * 0.5 * rand_signed(seed, seq, P_SCAT_Y) if scat_amt > 0.0 else 0.0
            off_tang = (scat_amt * diam * 0.5 * rand_signed(seed, seq, P_SCAT_X)) if (scat_amt > 0.0 and scat_both) else 0.0
            eff_flow = max(1e-4, min(1.0, float(base_flow) * flw_f))
            eff_opac = max(0.0, min(1.0, float(base_opacity) * opc_f))
            mip = choose_mip(main_tip_set, 2.0 * eff_rad * (1.0 if footprint == "TEXEL" else texels_per_unit))
            if footprint == "SURFACE":
                pos = np.asarray(pt["pos"], dtype=np.float64) + s_bitan * off_perp + s_tan * off_tang
                dab = _make_surface_dab(pos, tan, bitan, nrm, eff_rad, eff_rnd, ang, fx, fy,
                                        eff_flow, eff_opac, base_hardness, col_rgb, rmh, 0, mip, seq, 0)
                dabs.append(dab)
                if mirror_x:
                    dabs.append(_mirror_dab_local_x(dab))
            else:
                # Scatter perpendicular to stroke tangent in TEXEL mode
                if d_vec is not None and math.hypot(d_vec[0], d_vec[1]) > 1e-6:
                    dl2 = math.hypot(d_vec[0], d_vec[1])
                    tx2, ty2 = float(d_vec[0]) / dl2, float(d_vec[1]) / dl2
                else:
                    tx2, ty2 = 1.0, 0.0
                cx = float(pt["pos"][0]) + tx2 * off_tang - ty2 * off_perp
                cy = float(pt["pos"][1]) + ty2 * off_tang + tx2 * off_perp
                dab = _make_texel_dab(cx, cy, int(pt.get("udim", 1001)), eff_rad, eff_rnd, ang, fx, fy,
                                      eff_flow, eff_opac, base_hardness, col_rgb, rmh, 0, mip, seq, 0, resolution)
                dabs.append(dab)
                if mirror_x:
                    dabs.append(_make_texel_dab(float(resolution) - cx, cy, int(pt.get("udim", 1001)), eff_rad, eff_rnd,
                                                -ang, not fx, fy, eff_flow, eff_opac, base_hardness, col_rgb, rmh,
                                                0, mip, seq, 0, resolution))
            seq += 1

    new_dual_carry = dual_carry
    if isinstance(dual_cfg, dict) and dual_tip_set is not None:
        d_rad = max(1e-4, float(base_radius) * float(dual_cfg.get("scale", 0.5)))
        d_diam = 2.0 * d_rad
        d_step = max(0.01, float(dual_cfg.get("spacing", 0.25))) * d_diam
        d_pts, new_dual_carry = _resample_path(samples, d_step, carry=dual_carry)
        d_scat = max(0.0, float(dual_cfg.get("scatter", 0.0)))
        d_both = bool(dual_cfg.get("both_axes", False))
        d_cnt = max(1, min(16, int(dual_cfg.get("count", 1))))
        d_flip = bool(dual_cfg.get("flip", False))
        d_mip = choose_mip(dual_tip_set, d_diam * (1.0 if footprint == "TEXEL" else texels_per_unit))
        for pt in d_pts:
            tan, bitan, nrm = _tangent_basis(pt.get("normal", (0.0, 0.0, 1.0)), pt.get("dir") if footprint == "SURFACE" else None)
            for _ in range(d_cnt):
                off_p = d_scat * d_diam * 0.5 * rand_signed(seed, seq, P_DUAL_SY) if d_scat > 0.0 else 0.0
                off_t = (d_scat * d_diam * 0.5 * rand_signed(seed, seq, P_DUAL_SX)) if (d_scat > 0.0 and d_both) else 0.0
                ang = math.pi * rand_signed(seed, seq, P_DUAL_ANG) if d_scat > 0.0 else 0.0
                fx = d_flip and (rand_f01(seed, seq, P_DUAL_FLIP) >= 0.5)
                if footprint == "SURFACE":
                    pos = np.asarray(pt["pos"], dtype=np.float64) + bitan * off_p + tan * off_t
                    dab = _make_surface_dab(pos, tan, bitan, nrm, d_rad, 1.0, ang, fx, False,
                                            1.0, 1.0, 0.55, (1.0, 1.0, 1.0), rmh_base, 1, d_mip, seq, 1)
                    dabs.append(dab)
                    if mirror_x:
                        dabs.append(_mirror_dab_local_x(dab))
                else:
                    dab = _make_texel_dab(float(pt["pos"][0]) + off_t, float(pt["pos"][1]) + off_p,
                                          int(pt.get("udim", 1001)), d_rad, 1.0, ang, fx, False,
                                          1.0, 1.0, 0.55, (1.0, 1.0, 1.0), rmh_base, 1, d_mip, seq, 1, resolution)
                    dabs.append(dab)
                seq += 1
    return dabs, seq, new_main_carry, new_dual_carry, init_d


from .viewport_hud import PulledStringSmoother  # noqa: E402,F401
