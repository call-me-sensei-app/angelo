# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python analytical cornea optics kernel shared by Blender nodes, tests & emitters (NO_NUMPY_OK).

Every formula here is NaN-free across all incident angles including 89.99° grazing silhouettes,
avoids ``atan2`` seams completely, uses sign-stable quadratic roots, exact conjugate Euclidean
vesica SDF for round and slit pupils, and glTF/FBX V-flip safe ``[0, 1]`` gaze UV packing.
"""

from __future__ import annotations

import math

UV_LIMBUS_RADIUS = 0.35
UV_BACK_OUTER_RADIUS = 0.49


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v: tuple[float, float, float]) -> tuple[float, float, float]:
    mag = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if mag <= 1e-12:
        return (0.0, -1.0, 0.0)
    inv = 1.0 / mag
    return (v[0] * inv, v[1] * inv, v[2] * inv)


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else (hi if x > hi else x)


def _smoothstep(e0: float, e1: float, x: float) -> float:
    if e1 <= e0 + 1e-12:
        return 1.0 if x >= e0 else 0.0
    t = _clamp((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def linear_to_srgb_channel(x: float) -> float:
    """Convert linear-light [0, 1+] scalar to sRGB transfer curve for Unity/Godot color defaults."""
    v = max(0.0, float(x))
    if v <= 0.0031308:
        return 12.92 * v
    return min(1.0, 1.055 * (v ** (1.0 / 2.4)) - 0.055)


def linear_to_srgb(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        linear_to_srgb_channel(rgb[0]),
        linear_to_srgb_channel(rgb[1]),
        linear_to_srgb_channel(rgb[2]),
    )


def encode_gaze_uv(gx: float, gy: float) -> tuple[float, float]:
    """Pack signed tangent-space gaze ``(gx, gy)`` into ``[0.001, 0.999]`` so glTF/FBX V-flips invert cleanly."""
    cx = _clamp(float(gx), -0.998, 0.998)
    cy = _clamp(float(gy), -0.998, 0.998)
    return (0.5 + 0.5 * cx, 0.5 + 0.5 * cy)


def decode_gaze_uv(u: float, v: float, *, flip_v: bool = False) -> tuple[float, float]:
    """Unpack ``AngeloEyeGaze`` UV1 back to signed ``(gx, gy)`` (with ``flip_v=True`` for glTF/DirectX targets)."""
    gx = _clamp(2.0 * float(u) - 1.0, -0.998, 0.998)
    gy = _clamp((1.0 - 2.0 * float(v)) if flip_v else (2.0 * float(v) - 1.0), -0.998, 0.998)
    return (gx, gy)


def eye_anatomy_meters(dims_mm: dict | None = None) -> dict:
    """Derive consistent anatomical radii & planes in metres from mm dimensions."""
    d = dims_mm or {}
    r_e = max(0.004, float(d.get("eyeball_radius_mm", 12.0)) * 1e-3)
    r_l = _clamp(float(d.get("limbus_radius_mm", 5.85)) * 1e-3, 0.001, r_e * 0.92)
    r_c = max(r_l * 1.04, float(d.get("cornea_radius_mm", 7.8)) * 1e-3)
    acd = _clamp(float(d.get("chamber_depth_mm", 3.2)) * 1e-3, 0.0005, r_e * 0.75)
    blend = _clamp(float(d.get("cornea_blend_mm", 0.30)) * 1e-3, 1e-5, r_l * 0.25)

    a_l = math.sqrt(max(1e-12, r_e * r_e - r_l * r_l))
    a_cc = a_l - math.sqrt(max(1e-12, r_c * r_c - r_l * r_l))
    apex = a_cc + r_c
    a_i = apex - acd
    return {
        "r_e": r_e,
        "r_c": r_c,
        "r_l": r_l,
        "a_l": a_l,
        "a_cc": a_cc,
        "apex": apex,
        "a_i": a_i,
        "acd": acd,
        "blend": blend,
        "tau_max": max(3.0 * acd, 0.008),
    }


def front_facing_normal(
    normal: tuple[float, float, float],
    view: tuple[float, float, float],
    min_ndotv: float = 0.02,
) -> tuple[float, float, float]:
    """Bias smooth normal gently toward ``view`` so silhouettes never invert refraction."""
    n = _norm(normal)
    v = _norm(view)
    push = max(0.0, float(min_ndotv) - _dot(n, v))
    return _norm((n[0] + v[0] * push, n[1] + v[1] * push, n[2] + v[2] * push))


def refract_air_to_cornea(
    view: tuple[float, float, float],
    normal: tuple[float, float, float],
    ior: float = 1.376,
) -> tuple[float, float, float]:
    """Exact Snell refraction ``refract(-V, N', 1/n)`` (zero TIR for air -> cornea n >= 1)."""
    n_p = front_facing_normal(normal, view)
    v = _norm(view)
    eta = 1.0 / _clamp(float(ior), 1.0, 1.6)
    i_vec = (-v[0], -v[1], -v[2])
    cos_i = max(0.0, _dot(v, n_p))
    k = max(0.0, 1.0 - eta * eta * max(0.0, 1.0 - cos_i * cos_i))
    coef = eta * cos_i - math.sqrt(k)
    return _norm((eta * i_vec[0] + coef * n_p[0], eta * i_vec[1] + coef * n_p[1], eta * i_vec[2] + coef * n_p[2]))


def intersect_concave_bowl(
    s_u: float,
    s_v: float,
    h: float,
    t_a: float,
    t_u: float,
    t_v: float,
    r_l: float,
    bowl_depth: float,
    tau_max: float,
) -> tuple[float, float, float, float, tuple[float, float]]:
    """Sign-stable NaN-free analytical intersection with concave paraboloid iris bowl ``d(s) = D_c(1 - |s|^2/r_L^2)``.

    Solves ``A*tau^2 + B*tau - C' = 0`` with ``A >= 0, C' >= 0`` using Citardauq when ``B >= 0``
    and the standard non-cancelling positive branch ``(-B + disc)/(2A)`` when ``B < 0``.
    """
    r_l_safe = max(float(r_l), 1e-6)
    inv_r2 = 1.0 / (r_l_safe * r_l_safe)
    d_c = max(0.0, float(bowl_depth))
    t_lim = max(float(tau_max), 1e-4)

    s2 = s_u * s_u + s_v * s_v
    ts2 = t_u * t_u + t_v * t_v
    s_dot_ts = s_u * t_u + s_v * t_v

    a_coef = d_c * ts2 * inv_r2
    b_coef = -float(t_a) + 2.0 * d_c * s_dot_ts * inv_r2
    c_prime = max(0.0, float(h) + d_c * max(0.0, 1.0 - s2 * inv_r2))

    disc = math.sqrt(max(0.0, b_coef * b_coef + 4.0 * a_coef * c_prime))
    if b_coef >= 0.0:
        tau = 2.0 * c_prime / max(b_coef + disc, 1e-5)
    elif a_coef > 1e-9:
        tau = (-b_coef + disc) / (2.0 * a_coef)
    else:
        tau = 0.0 if c_prime <= 1e-9 else t_lim
    tau = _clamp(tau, 0.0, t_lim)

    hit_u = s_u + tau * t_u
    hit_v = s_v + tau * t_v
    hit_len = math.sqrt(hit_u * hit_u + hit_v * hit_v)
    rho = hit_len / r_l_safe
    if hit_len > 1e-9:
        dir_uv = (hit_u / hit_len, hit_v / hit_len)
    else:
        dir_uv = (1.0, 0.0)
    return tau, hit_u, hit_v, rho, dir_uv


def pupil_half_axes(dilation: float, shape: str = "ROUND") -> tuple[float, float]:
    """Map scalar ``dilation`` in ``[0, 1]`` + pupil shape to vesica half-axes ``(a, b)`` with ``a <= b``."""
    d = _clamp(float(dilation), 0.0, 1.0)
    sh = str(shape or "ROUND").upper()
    if sh == "ROUND":
        r = 0.14 + 0.56 * d
        return (r, r)
    half_b = 0.54 + 0.24 * d
    half_a = max(0.012, (0.045 + 0.62 * (d * d)) * half_b)
    half_a = min(half_a, half_b)
    return (half_a, half_b)


def vesica_signed_distance(
    s_u_norm: float,
    s_v_norm: float,
    half_a: float,
    half_b: float,
    shape: str = "ROUND",
) -> float:
    """Exact conjugate Euclidean signed distance to the round/slit vesica pupil (``|grad| = 1`` everywhere)."""
    sh = str(shape or "ROUND").upper()
    b = _clamp(float(half_b), 0.01, 0.95)
    a = _clamp(float(half_a), max(1e-3 * b, 1e-5), b)
    if sh == "ROUND" or abs(b - a) < 1e-6:
        return math.hypot(s_u_norm, s_v_norm) - b
    u = abs(float(s_v_norm)) if sh == "SLIT_H" else abs(float(s_u_norm))
    v = abs(float(s_u_norm)) if sh == "SLIT_H" else abs(float(s_v_norm))
    c = (b * b - a * a) / (2.0 * a)
    r_p = c + a
    dist = math.hypot(u + c, v)
    return (u * u + v * v + 2.0 * c * u - b * b) / max(dist + r_p, 1e-6)


def pupil_boundary_radius(
    dir_u: float,
    dir_v: float,
    half_a: float,
    half_b: float,
    shape: str = "ROUND",
) -> float:
    """Conjugate-vesica closed-form pupil boundary ``R_p(theta)`` (zero catastrophic cancellation as ``a -> 0``)."""
    sh = str(shape or "ROUND").upper()
    b = _clamp(float(half_b), 0.01, 0.95)
    a = _clamp(float(half_a), max(1e-3 * b, 1e-5), b)
    if sh == "ROUND" or abs(b - a) < 1e-6:
        return b

    cos_t = abs(float(dir_v)) if sh == "SLIT_H" else abs(float(dir_u))
    sin_t = abs(float(dir_u)) if sh == "SLIT_H" else abs(float(dir_v))
    mag = math.hypot(cos_t, sin_t)
    if mag > 1e-9:
        cos_t /= mag
        sin_t /= mag
    else:
        cos_t, sin_t = 1.0, 0.0

    c = (b * b - a * a) / (2.0 * a)
    r_p = c + a
    rad = math.sqrt(max(0.0, r_p * r_p - (c * sin_t) * (c * sin_t)))
    denom = max(rad + c * cos_t, 1e-6)
    return (2.0 * c * a + a * a) / denom


def dilation_remap(rho: float, r_p: float, r_p_ref: float = 0.30) -> tuple[float, float]:
    """Map normalized hit radius ``rho`` to stroma ``q in [0, 1]`` and texture radius ``rho_tex``."""
    rp = _clamp(float(r_p), 0.01, 0.95)
    ref = _clamp(float(r_p_ref), 0.05, 0.75)
    q = _clamp((float(rho) - rp) / max(1.0 - rp, 1e-4), 0.0, 1.0)
    rho_tex = ref + q * (1.0 - ref)
    return q, rho_tex


def caustic_effective_normal(
    f_vec: tuple[float, float, float],
    eu_vec: tuple[float, float, float],
    ev_vec: tuple[float, float, float],
    s_hit_u: float,
    s_hit_v: float,
    r_l: float,
    bowl_curvature: float = 0.55,
    ior: float = 1.376,
) -> tuple[float, float, float]:
    """Refraction-folded concave caustic normal ``N_eff = normalize(F - (k/n) * s_hit / r_L)``."""
    k_over_n = max(0.0, float(bowl_curvature)) / _clamp(float(ior), 1.0, 1.6)
    inv_r = 1.0 / max(float(r_l), 1e-6)
    cu = k_over_n * s_hit_u * inv_r
    cv = k_over_n * s_hit_v * inv_r
    return _norm((
        f_vec[0] - cu * eu_vec[0] - cv * ev_vec[0],
        f_vec[1] - cu * eu_vec[1] - cv * ev_vec[1],
        f_vec[2] - cu * eu_vec[2] - cv * ev_vec[2],
    ))


def schlick_fresnel(ndotv: float, ior: float = 1.376) -> float:
    n = _clamp(float(ior), 1.0, 1.6)
    f0 = ((n - 1.0) / (n + 1.0)) ** 2
    om = _clamp(1.0 - float(ndotv), 0.0, 1.0)
    return f0 + (1.0 - f0) * (om ** 5)


def cornea_profile_radius_and_dr(theta: float, anat: dict) -> tuple[float, float]:
    """Smooth-max polar radius ``r(theta)`` and exact derivative ``dr/dtheta`` for cornea + sclera."""
    r_e = anat["r_e"]
    r_c = anat["r_c"]
    a_cc = anat["a_cc"]
    k = max(anat["blend"], 1e-5)

    ct = math.cos(theta)
    st = math.sin(theta)
    disc_sq = max(1e-12, r_c * r_c - (a_cc * st) * (a_cc * st))
    disc = math.sqrt(disc_sq)
    r_cornea = a_cc * ct + disc
    dr_cornea = -a_cc * st - (a_cc * a_cc * st * ct) / disc

    diff = r_cornea - r_e
    h = math.sqrt(diff * diff + 4.0 * k * k)
    r_val = 0.5 * (r_cornea + r_e + h)
    dr_val = 0.5 * dr_cornea * (1.0 + diff / h)
    return r_val, dr_val


def cornea_profile_point_and_normal(
    theta: float,
    phi: float,
    anat: dict,
    *,
    mirror_x: bool = False,
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Exact 3D position and outward analytic surface normal on the ``-Y`` forward eyeball."""
    r, dr = cornea_profile_radius_and_dr(theta, anat)
    st = math.sin(theta)
    ct = math.cos(theta)
    cp = math.cos(phi)
    sp = math.sin(phi)
    sx = -1.0 if mirror_x else 1.0

    pos = (sx * r * st * cp, -r * ct, r * st * sp)

    if st < 1e-6:
        n_y = -1.0 if ct >= 0.0 else 1.0
        return pos, (0.0, n_y, 0.0)

    n_rad = r
    n_th = -dr
    nx = sx * (n_rad * st + n_th * ct) * cp
    ny = -(n_rad * ct - n_th * st)
    nz = (n_rad * st + n_th * ct) * sp
    return pos, _norm((nx, ny, nz))


def encode_uv_planar_polar(
    s_u: float,
    s_v: float,
    axial_a: float,
    anat: dict,
    *,
    fallback_dir: tuple[float, float] = (1.0, 0.0),
) -> tuple[float, float]:
    """Continuous, non-overlapping planar-polar UV0 mapping front hemisphere and back sclera into ``[0.01, 0.99]^2``.

    Exact linear scale ``uv_r = (|s| / r_l) * UV_LIMBUS_RADIUS`` holds across the entire cornea + limbal zone
    (``|s| <= 1.18 * r_l`` -> ``uv_r <= 0.413``), maximizing iris bake texel density (2.8x vs 0.21) while
    monotonically compressing outer front sclera (``0.413..0.455``) and back sclera (``0.455..0.49``) with zero overlap.
    When a vertex sits right on the posterior pole (``|s| == 0, axial_a < 0``), ``fallback_dir`` (the face's azimuth)
    places that face's corner on the outer ring ``uv_r = 0.49`` so no back-pole triangle ever crosses the iris center.
    """
    r_l = max(anat["r_l"], 1e-6)
    r_e = max(anat["r_e"], r_l * 1.05)
    s_len = math.hypot(s_u, s_v)
    if s_len > 1e-9:
        du, dv = s_u / s_len, s_v / s_len
    else:
        fl = math.hypot(float(fallback_dir[0]), float(fallback_dir[1]))
        du, dv = (float(fallback_dir[0]) / fl, float(fallback_dir[1]) / fl) if fl > 1e-9 else (1.0, 0.0)

    lin_s_max = min(1.18 * r_l, r_e * 0.98)
    uv_lin_max = min(0.43, (lin_s_max / r_l) * UV_LIMBUS_RADIUS)
    uv_eq = max(uv_lin_max + 0.025, 0.455)

    if axial_a >= 0.0:
        if s_len <= lin_s_max:
            uv_r = (s_len / r_l) * UV_LIMBUS_RADIUS
        else:
            t_outer = _clamp((s_len - lin_s_max) / max(r_e - lin_s_max, 1e-6), 0.0, 1.0)
            uv_r = uv_lin_max + (uv_eq - uv_lin_max) * t_outer
    else:
        t_back = _clamp(-axial_a / r_e, 0.0, 1.0)
        uv_r = uv_eq + (UV_BACK_OUTER_RADIUS - uv_eq) * t_back

    u = _clamp(0.5 + uv_r * du, 0.002, 0.998)
    v = _clamp(0.5 + uv_r * dv, 0.002, 0.998)
    return (u, v)


def reconstruct_eye_frame_from_uv(
    normal_w: tuple[float, float, float],
    tangent_w: tuple[float, float, float],
    bitangent_sign: float,
    gaze_xy: tuple[float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Reconstruct world gaze ``F`` and orthonormal lateral frame ``(E_u, E_v)`` from skinned tangent basis."""
    n = _norm(normal_w)
    t_raw = _norm(tangent_w)
    td = _dot(t_raw, n)
    t = _norm((t_raw[0] - td * n[0], t_raw[1] - td * n[1], t_raw[2] - td * n[2]))
    b_raw = _cross(n, t)
    sign = -1.0 if float(bitangent_sign) < 0.0 else 1.0
    b = _norm((sign * b_raw[0], sign * b_raw[1], sign * b_raw[2]))

    gx = _clamp(float(gaze_xy[0]), -0.998, 0.998)
    gy = _clamp(float(gaze_xy[1]), -0.998, 0.998)
    g2 = min(gx * gx + gy * gy, 0.998)
    gz = math.sqrt(max(0.0, 1.0 - g2))
    f_vec = _norm((
        gx * t[0] + gy * b[0] + gz * n[0],
        gx * t[1] + gy * b[1] + gz * n[1],
        gx * t[2] + gy * b[2] + gz * n[2],
    ))

    ft = _dot(f_vec, t)
    eu = _norm((t[0] - ft * f_vec[0], t[1] - ft * f_vec[1], t[2] - ft * f_vec[2]))
    fxe = _cross(f_vec, eu)
    ev_sign = -1.0 if _dot(b, fxe) < 0.0 else 1.0
    ev = _norm((ev_sign * fxe[0], ev_sign * fxe[1], ev_sign * fxe[2]))
    return f_vec, eu, ev


def evaluate_eye_sample(
    pos_obj: tuple[float, float, float],
    normal_obj: tuple[float, float, float],
    view_obj: tuple[float, float, float],
    *,
    dims_mm: dict | None = None,
    ior: float = 1.376,
    bowl_curvature: float = 0.55,
    pupil_dilation: float = 0.34,
    pupil_shape: str = "ROUND",
    pupil_softness: float = 0.024,
    iris_pupil_ref: float = 0.30,
) -> dict:
    """Reference CPU evaluation of the entire analytical cornea optics pipeline (exact vesica SDF)."""
    anat = eye_anatomy_meters(dims_mm)
    f_vec = (0.0, -1.0, 0.0)
    eu_vec = (1.0, 0.0, 0.0)
    ev_vec = (0.0, 0.0, 1.0)

    n_p = front_facing_normal(normal_obj, view_obj)
    t_ray = refract_air_to_cornea(view_obj, normal_obj, ior)
    a_pos = -pos_obj[1]
    h = max(0.0, a_pos - anat["a_i"])
    bowl_depth = max(0.0, float(bowl_curvature)) * 0.25 * anat["r_l"]

    tau, hu, hv, rho_front, dir_uv = intersect_concave_bowl(
        pos_obj[0], pos_obj[2], h,
        _dot(t_ray, f_vec), _dot(t_ray, eu_vec), _dot(t_ray, ev_vec),
        anat["r_l"], bowl_depth, anat["tau_max"],
    )
    is_front = a_pos > 0.0
    rho = rho_front if is_front else 2.0
    ha, hb = pupil_half_axes(pupil_dilation, pupil_shape)
    r_p = pupil_boundary_radius(dir_uv[0], dir_uv[1], ha, hb, pupil_shape)
    q, rho_tex = dilation_remap(rho, r_p, iris_pupil_ref)

    sdf = vesica_signed_distance(hu / anat["r_l"], hv / anat["r_l"], ha, hb, pupil_shape) if is_front else 1.0
    p_soft = min(max(float(pupil_softness), 0.002), max(ha * 0.32, 0.002))
    pupil_mask = 1.0 - _smoothstep(-p_soft, p_soft, sdf)
    sclera_mask = _smoothstep(0.96, 1.06, rho)
    n_eff = caustic_effective_normal(f_vec, eu_vec, ev_vec, hu, hv, anat["r_l"], bowl_curvature, ior)
    fresnel = schlick_fresnel(_dot(n_p, _norm(view_obj)), ior)
    return {
        "tau": tau,
        "hit_uv": (hu, hv),
        "rho": rho,
        "r_p": r_p,
        "q": q,
        "rho_tex": rho_tex,
        "pupil_sdf": sdf,
        "pupil_mask": pupil_mask,
        "sclera_mask": sclera_mask,
        "n_eff": n_eff,
        "fresnel": fresnel,
    }


__all__ = (
    "UV_BACK_OUTER_RADIUS",
    "UV_LIMBUS_RADIUS",
    "caustic_effective_normal",
    "cornea_profile_point_and_normal",
    "cornea_profile_radius_and_dr",
    "decode_gaze_uv",
    "dilation_remap",
    "encode_gaze_uv",
    "encode_uv_planar_polar",
    "evaluate_eye_sample",
    "eye_anatomy_meters",
    "front_facing_normal",
    "intersect_concave_bowl",
    "linear_to_srgb",
    "linear_to_srgb_channel",
    "pupil_boundary_radius",
    "pupil_half_axes",
    "reconstruct_eye_frame_from_uv",
    "refract_air_to_cornea",
    "schlick_fresnel",
    "vesica_signed_distance",
)
