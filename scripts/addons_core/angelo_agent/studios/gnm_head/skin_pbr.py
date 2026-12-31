# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy multi-photo 4-map PBR skin synthesizer for GNM & Realistic Heads (zero bpy, cross-platform).

Implements a 100% clean-room, commercial-safe, zero-NN portrait skin PBR baker:
- Exact algebraic conversion from GNM OpenCV pinhole cameras (Y-up, +Z-fwd) to Blender head space (Z-up, -Y-fwd);
- Multi-photo (1-5 views: front + side/3/4 profiles) z-buffered UV projection filtered strictly to skin UDIM 1001;
- CIE Lab exposure/white-balance alignment across side views + 3-band spatial frequency fusion (broad light suppressed,
  mid folds & fine skin/pore detail blended into grazing/side regions);
- Bilateral 3D symmetry fill + CIE Lab anatomical scalp/ear/neck tone blending;
- Donor cheek high-frequency contrast calibration + seamless 3D tri-planar micro-pore/cellular-furrow normal map;
- Anatomically zoned roughness (T-zone, cheeks, moist vermilion lips, drier scalp/neck) + crevice/hemispherical AO map.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ...char_portrait_align_math import (
    default_portrait_landmarks_2d,
    infer_head_landmarks_3d,
    project_points_pinhole,
    solve_portrait_pnp,
)
from ...char_portrait_project_math import (
    _bilinear_sample,
    _build_camera_zbuffer,
    _rasterize_uv_attributes,
    delight_portrait_rgb,
)
from ...image_to_pbr_filters import fft_gaussian_2d, luminance
from .model import _GNM_Y_CENTER_OFFSET

# Exact orthogonal basis change: Blender (Z-up, -Y-fwd) -> GNM (Y-up, +Z-fwd)
# Forward in model.py: p_bl = [x_g, -z_g, y_g - offset]
# Inverse:             p_g  = [x_bl, z_bl + offset, -y_bl]
_A_BL_TO_GNM = np.array(
    (
        (1.0, 0.0, 0.0),
        (0.0, 0.0, 1.0),
        (0.0, -1.0, 0.0),
    ),
    dtype=np.float64,
)
_GNM_OFFSET_VEC = np.array((0.0, float(_GNM_Y_CENTER_OFFSET), 0.0), dtype=np.float64)


def gnm_camera_to_blender_camera(
    R_gnm: Any,
    tvec: Any,
    focal_px: float,
    cx: float,
    cy: float,
    width: int,
    height: int,
    *,
    head_matrix_world: Any | None = None,
) -> dict[str, Any]:
    """Convert a solved GNM-space OpenCV pinhole camera into Blender head local (or world) camera dict.

    Satisfies ``R_bl @ p_bl + t_bl == R_gnm @ p_gnm + tvec`` to floating-point precision.
    """
    Rg = np.asarray(R_gnm, dtype=np.float64).reshape(3, 3)
    tg = np.asarray(tvec, dtype=np.float64).reshape(3)
    R_loc = Rg @ _A_BL_TO_GNM
    t_loc = tg + Rg @ _GNM_OFFSET_VEC

    if head_matrix_world is not None:
        mw = np.asarray(head_matrix_world, dtype=np.float64).reshape(4, 4)
        inv_mw = np.linalg.inv(mw)
        R_bl = R_loc @ inv_mw[:3, :3]
        t_bl = t_loc + R_loc @ inv_mw[:3, 3]
    else:
        R_bl = R_loc
        t_bl = t_loc

    return {
        "R": R_bl,
        "t": t_bl,
        "f": float(focal_px),
        "cx": float(cx),
        "cy": float(cy),
        "width": int(width),
        "height": int(height),
    }


def attach_projected_landmarks(cam: dict[str, Any], verts: np.ndarray) -> dict[str, Any]:
    """Attach canonical 2D projected facial landmarks onto a camera dict so delighting protects sclera & lips."""
    if cam.get("projected_2d") is not None:
        return cam
    try:
        lm3 = infer_head_landmarks_3d(np.asarray(verts, dtype=np.float64))
        uv_px, z = project_points_pinhole(lm3, cam["R"], cam["t"], float(cam["f"]), float(cam["cx"]), float(cam["cy"]))
        if np.all(z > 1e-4):
            cam = dict(cam)
            cam["projected_2d"] = uv_px.tolist()
    except Exception:
        pass
    return cam


def _is_front_hemisphere_camera(cam: dict[str, Any], verts: np.ndarray) -> bool:
    """Verify a frontal camera actually sits on the -Y facial hemisphere looking toward +Y (never behind skull!)."""
    R = np.asarray(cam["R"], dtype=np.float64)
    t = np.asarray(cam["t"], dtype=np.float64)
    cam_pos = -(R.T @ t)
    head_y = float(np.mean(verts[:, 1]))
    # Camera +Z view ray in world coords is R[2, :] — must point generally toward +Y (into face facing -Y)
    view_dir_y = float(R[2, 1])
    return bool(cam_pos[1] < head_y - 0.02 and view_dir_y > 0.35)


def _yaw_rotate_camera(front_cam: dict[str, Any], pivot: np.ndarray, yaw_deg: float, width: int, height: int) -> dict[str, Any]:
    """Build a synthetic side/3/4 profile camera orbiting around ``pivot`` in Blender Z-up head coordinates."""
    ang = math.radians(float(yaw_deg))
    c, s = math.cos(ang), math.sin(ang)
    Rz = np.array(((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0)), dtype=np.float64)
    Rf = np.asarray(front_cam["R"], dtype=np.float64)
    tf = np.asarray(front_cam["t"], dtype=np.float64)
    p = np.asarray(pivot, dtype=np.float64).reshape(3)

    # Rotate camera position around head center by yaw_deg (equivalently rotate head by -yaw_deg in front cam frame)
    R_new = Rf @ Rz
    t_new = tf + Rf @ (p - Rz @ p)
    scale = math.hypot(float(width), float(height)) / max(1.0, math.hypot(float(front_cam["width"]), float(front_cam["height"])))
    return {
        "R": R_new,
        "t": t_new,
        "f": float(front_cam["f"]) * scale,
        "cx": 0.5 * float(width),
        "cy": 0.5 * float(height),
        "width": int(width),
        "height": int(height),
        "yaw_deg": float(yaw_deg),
    }


def estimate_multiview_fallback_cameras(
    verts: np.ndarray,
    photo_shapes: list[tuple[int, int]],
    *,
    landmarks_2d: Any | None = None,
    view_yaws_deg: list[float] | None = None,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    """Estimate frontal PnP camera + calibrated profile cameras when GLR-Small cameras are unavailable."""
    v = np.asarray(verts, dtype=np.float64)
    lm3 = infer_head_landmarks_3d(v)
    if not photo_shapes:
        return [], lm3

    h0, w0 = int(photo_shapes[0][0]), int(photo_shapes[0][1])
    lm3_use = lm3
    if landmarks_2d is not None and len(landmarks_2d) >= 6:
        arr = np.asarray(landmarks_2d, dtype=np.float64)
        # Accept normalized [0, 1] or centered [-1, 1] coordinates safely
        if float(np.min(arr)) < 0.0:
            lm2_all = np.column_stack((0.5 + 0.5 * arr[:, 0], 0.5 - 0.5 * arr[:, 1]))
            lm2_all = np.clip(lm2_all, 0.02, 0.98)
        else:
            lm2_all = np.clip(arr, 0.02, 0.98)
        if len(lm2_all) >= 468:
            # Map canonical MediaPipe 468/478 FaceMesh indices to
            # [eye_l (viewer right), eye_r (viewer left), nose_tip, mouth_l, mouth_r, chin].
            eye_l = 0.5 * (lm2_all[362, :2] + lm2_all[263, :2])
            eye_r = 0.5 * (lm2_all[33, :2] + lm2_all[133, :2])
            lm2 = np.stack(
                [eye_l, eye_r, lm2_all[1, :2], lm2_all[291, :2], lm2_all[61, :2], lm2_all[152, :2]],
                axis=0,
            )
            lm3_use = lm3
        elif len(lm2_all) > len(lm3):
            lm2 = lm2_all[: len(lm3), :2].copy()
            lm3_use = lm3
        elif len(lm2_all) < len(lm3):
            lm2 = lm2_all[:, :2].copy()
            lm3_use = lm3[: len(lm2)]
        else:
            lm2 = lm2_all[:, :2].copy()
            lm3_use = lm3
        # Canonicalize viewer-left/right pairs to match infer_head_landmarks_3d ([eye_l (+X = viewer right), eye_r (-X = viewer left), ...])
        # so callers passing viewer-left-first landmarks never induce a 180-deg skull-back PnP pose!
        if len(lm2) >= 2 and lm2[0, 0] < lm2[1, 0]:
            lm2[[0, 1]] = lm2[[1, 0]]
        if len(lm2) >= 5 and lm2[3, 0] < lm2[4, 0]:
            lm2[[3, 4]] = lm2[[4, 3]]
    else:
        lm2 = default_portrait_landmarks_2d()
        lm3_use = lm3

    try:
        cam0 = solve_portrait_pnp(lm3_use, lm2, w0, h0, max_reproj_error_px=45.0)
        if not _is_front_hemisphere_camera(cam0, v):
            cam0 = solve_portrait_pnp(lm3, default_portrait_landmarks_2d(), w0, h0, max_reproj_error_px=80.0)
    except ValueError:
        cam0 = solve_portrait_pnp(lm3, default_portrait_landmarks_2d(), w0, h0, max_reproj_error_px=80.0)
    cam0["yaw_deg"] = 0.0

    cams = [cam0]
    if len(photo_shapes) > 1:
        pivot = np.mean(v, axis=0)
        default_yaws = (55.0, -55.0, 32.0, -32.0)
        n_extra = len(photo_shapes) - 1
        for idx in range(1, len(photo_shapes)):
            hi, wi = int(photo_shapes[idx][0]), int(photo_shapes[idx][1])
            if view_yaws_deg is not None and len(view_yaws_deg) == n_extra:
                yaw = float(view_yaws_deg[idx - 1])
            elif view_yaws_deg is not None and idx < len(view_yaws_deg):
                yaw = float(view_yaws_deg[idx])
            else:
                yaw = float(default_yaws[(idx - 1) % len(default_yaws)])
            cams.append(_yaw_rotate_camera(cam0, pivot, yaw, wi, hi))
    return cams, lm3


# --- Exact Pure-NumPy sRGB <-> CIE Lab (D65) ---

def _srgb_to_linear(srgb: np.ndarray) -> np.ndarray:
    c = np.clip(np.asarray(srgb, dtype=np.float32), 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, np.power((c + 0.055) / 1.055, 2.4)).astype(np.float32)


def _linear_to_srgb(lin: np.ndarray) -> np.ndarray:
    c = np.clip(np.asarray(lin, dtype=np.float32), 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(np.maximum(c, 1e-12), 1.0 / 2.4) - 0.055).astype(np.float32)


def _srgb_to_lab(srgb: np.ndarray) -> np.ndarray:
    lin = _srgb_to_linear(srgb)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    eps = 216.0 / 24389.0
    kap = 24389.0 / 27.0

    def _f(t: np.ndarray) -> np.ndarray:
        return np.where(t > eps, np.cbrt(np.maximum(t, 1e-12)), (kap * t + 16.0) / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_ch = 200.0 * (fy - fz)
    return np.stack((L, a, b_ch), axis=-1).astype(np.float32)


def _lab_to_srgb(lab: np.ndarray) -> np.ndarray:
    arr = np.asarray(lab, dtype=np.float32)
    L, a, b_ch = arr[..., 0], arr[..., 1], arr[..., 2]
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b_ch / 200.0

    eps = 216.0 / 24389.0
    kap = 24389.0 / 27.0

    def _finv(f: np.ndarray) -> np.ndarray:
        f3 = f * f * f
        return np.where(f3 > eps, f3, (116.0 * f - 16.0) / kap)

    x = _finv(fx) * 0.95047
    y = _finv(fy) * 1.00000
    z = _finv(fz) * 1.08883

    r = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    g = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    b = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z
    lin = np.stack((r, g, b), axis=-1)
    return _linear_to_srgb(lin)


def _triplanar_micro_skin_field(pos_map: np.ndarray, nrm_map: np.ndarray, valid: np.ndarray, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Evaluate seamless 3D tri-planar dermal pore + cellular micro-furrow height & roughness variation."""
    res = pos_map.shape[0]
    tile_sz = 128
    rng = np.random.default_rng(int(seed) + 409)
    raw = rng.standard_normal((tile_sz, tile_sz)).astype(np.float32)
    # Band-pass pore dimples + finer cellular micro-furrows (strictly periodic in 2D tile)
    pores_2d = fft_gaussian_2d(raw, 1.15, periodic=True) - fft_gaussian_2d(raw, 2.8, periodic=True)
    pores_2d /= max(float(np.std(pores_2d)), 1e-5)

    # Secondary anisotropic Langer furrow grain
    raw2 = rng.standard_normal((tile_sz, tile_sz)).astype(np.float32)
    furrow_2d = fft_gaussian_2d(raw2, 0.9, periodic=True) - fft_gaussian_2d(raw2, 3.5, periodic=True)
    furrow_2d /= max(float(np.std(furrow_2d)), 1e-5)

    # Subtle negative-skewed pore pits + micro-grain
    micro_tile = np.clip(0.62 * pores_2d - 0.22 * np.maximum(0.0, pores_2d) ** 2 + 0.38 * furrow_2d, -3.0, 3.0).astype(np.float32)
    mottle_tile = fft_gaussian_2d(rng.standard_normal((tile_sz, tile_sz)).astype(np.float32), 5.0, periodic=True)
    mottle_tile /= max(float(np.std(mottle_tile)), 1e-5)

    height = np.zeros((res, res), dtype=np.float32)
    rough_var = np.zeros((res, res), dtype=np.float32)
    vy, vx = np.nonzero(valid)
    if len(vy) == 0:
        return height, rough_var

    pts = pos_map[vy, vx]
    nrm = np.abs(nrm_map[vy, vx])
    w4 = np.power(np.maximum(nrm, 1e-4), 4.0)
    w4 /= np.maximum(np.sum(w4, axis=1, keepdims=True), 1e-8)

    # Physical dermal pore frequency: ~1 tile per 2.2 cm in world meters (auto-scaled to head size)
    head_span = max(0.08, float(np.ptp(pts[:, 2])))
    freq = float(tile_sz) / max(0.014, 0.11 * head_span)

    def _sample_periodic(tile: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        uu = np.mod(u, float(tile_sz))
        vv = np.mod(v, float(tile_sz))
        x0 = np.floor(uu).astype(np.int32) % tile_sz
        y0 = np.floor(vv).astype(np.int32) % tile_sz
        x1 = (x0 + 1) % tile_sz
        y1 = (y0 + 1) % tile_sz
        fx = (uu - np.floor(uu)).astype(np.float32)
        fy = (vv - np.floor(vv)).astype(np.float32)
        return (
            (tile[y0, x0] * (1.0 - fx) + tile[y0, x1] * fx) * (1.0 - fy)
            + (tile[y1, x0] * (1.0 - fx) + tile[y1, x1] * fx) * fy
        )

    px, py, pz = pts[:, 0] * freq, pts[:, 1] * freq, pts[:, 2] * freq
    h_x = _sample_periodic(micro_tile, py, pz)
    h_y = _sample_periodic(micro_tile, px, pz)
    h_z = _sample_periodic(micro_tile, px, py)
    height[vy, vx] = (w4[:, 0] * h_x + w4[:, 1] * h_y + w4[:, 2] * h_z).astype(np.float32)

    m_freq = freq * 0.25
    mx, my, mz = pts[:, 0] * m_freq, pts[:, 1] * m_freq, pts[:, 2] * m_freq
    r_x = _sample_periodic(mottle_tile, my, mz)
    r_y = _sample_periodic(mottle_tile, mx, mz)
    r_z = _sample_periodic(mottle_tile, mx, my)
    rough_var[vy, vx] = (w4[:, 0] * r_x + w4[:, 1] * r_y + w4[:, 2] * r_z).astype(np.float32)
    return height, rough_var


def _compute_vertex_crevice_ao(verts: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Fast pure-NumPy 1-ring + 2-ring concave crevice & anatomical ambient occlusion per vertex in ``[0.25, 1.0]``."""
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    nv = len(v)
    if nv == 0 or len(t) == 0:
        return np.ones(nv, dtype=np.float32)

    # Vertex normals
    fn = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    vn = np.zeros_like(v)
    for ax in range(3):
        w = fn[:, ax]
        vn[:, ax] = (
            np.bincount(t[:, 0], weights=w, minlength=nv)
            + np.bincount(t[:, 1], weights=w, minlength=nv)
            + np.bincount(t[:, 2], weights=w, minlength=nv)
        )
    vlen = np.linalg.norm(vn, axis=1, keepdims=True)
    vn /= np.maximum(vlen, 1e-10)

    # Directed mesh edges -> neighbor mean position (umbrella Laplacian)
    e0 = np.concatenate((t[:, 0], t[:, 1], t[:, 2], t[:, 1], t[:, 2], t[:, 0]))
    e1 = np.concatenate((t[:, 1], t[:, 2], t[:, 0], t[:, 0], t[:, 1], t[:, 2]))
    deg = np.maximum(np.bincount(e0, minlength=nv).astype(np.float64), 1.0)
    nb1 = np.zeros_like(v)
    for ax in range(3):
        nb1[:, ax] = np.bincount(e0, weights=v[e1, ax], minlength=nv) / deg

    # Second-ring average for medium-scale cavities (eye sockets, ear concha, nostril rim, under-chin)
    nb2 = np.zeros_like(v)
    for ax in range(3):
        nb2[:, ax] = np.bincount(e0, weights=nb1[e1, ax], minlength=nv) / deg

    # Positive dot((nb - v), vn) means neighborhood curves IN FRONT of vertex -> concave cavity!
    head_span = max(0.08, float(np.ptp(v[:, 2])))
    conc1 = np.maximum(0.0, np.sum((nb1 - v) * vn, axis=1)) / (0.012 * head_span)
    conc2 = np.maximum(0.0, np.sum((nb2 - v) * vn, axis=1)) / (0.022 * head_span)
    occ = np.clip(0.45 * conc1 + 0.55 * conc2, 0.0, 0.72)

    # Gentle under-chin / neck ambient downward darkening
    down_occ = np.clip((-vn[:, 2] - 0.35) * 0.30, 0.0, 0.22)
    ao = np.clip(1.0 - occ - down_occ, 0.25, 1.0).astype(np.float32)

    # 1 pass smooth so triangle interpolation is velvety
    ao_sm = np.bincount(e0, weights=ao[e1], minlength=nv) / deg
    return np.clip(0.55 * ao + 0.45 * ao_sm, 0.25, 1.0).astype(np.float32)


def _rasterize_vertex_scalar(tris: np.ndarray, tri_uvs: np.ndarray, vert_vals: np.ndarray, res: int, default: float = 1.0) -> np.ndarray:
    """Rasterize per-vertex scalar attribute onto ``(res, res)`` UV map."""
    out = np.full((res, res), float(default), dtype=np.float32)
    t = np.asarray(tris, dtype=np.int32)
    uv = np.asarray(tri_uvs, dtype=np.float64)
    vals = np.asarray(vert_vals, dtype=np.float32)
    for ti in range(len(t)):
        u0, v0 = uv[ti, 0, 0] * (res - 1), uv[ti, 0, 1] * (res - 1)
        u1, v1 = uv[ti, 1, 0] * (res - 1), uv[ti, 1, 1] * (res - 1)
        u2, v2 = uv[ti, 2, 0] * (res - 1), uv[ti, 2, 1] * (res - 1)
        x0 = max(0, int(math.floor(min(u0, u1, u2))))
        x1 = min(res - 1, int(math.ceil(max(u0, u1, u2))))
        y0 = max(0, int(math.floor(min(v0, v1, v2))))
        y1 = min(res - 1, int(math.ceil(max(v0, v1, v2))))
        if x1 < x0 or y1 < y0:
            continue
        denom = (v1 - v2) * (u0 - u2) + (u2 - u1) * (v0 - v2)
        if abs(denom) < 1e-9:
            continue
        yy, xx = np.mgrid[y0 : y1 + 1, x0 : x1 + 1]
        w0 = ((v1 - v2) * (xx - u2) + (u2 - u1) * (yy - v2)) / denom
        w1 = ((v2 - v0) * (xx - u2) + (u0 - u2) * (yy - v2)) / denom
        w2 = 1.0 - w0 - w1
        ins = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(ins):
            continue
        iy, ix = yy[ins], xx[ins]
        a, b, c = int(t[ti, 0]), int(t[ti, 1]), int(t[ti, 2])
        out[iy, ix] = w0[ins] * vals[a] + w1[ins] * vals[b] + w2[ins] * vals[c]
    return out


def _project_single_view(
    pts: np.ndarray,
    nrms: np.ndarray,
    verts: np.ndarray,
    tris: np.ndarray,
    photo_rgb: np.ndarray,
    cam: dict[str, Any],
    *,
    delight_strength: float,
    specular_removal: float,
    z_eps: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project one delighted photo onto UV sample points ``(M, 3)`` returning ``(rgb, weight, valid_mask)``."""
    proj_2d = cam.get("projected_2d")
    lm2_px = np.asarray(proj_2d, dtype=np.float64) if proj_2d is not None else None
    if lm2_px is not None and (lm2_px.ndim != 2 or lm2_px.shape[0] < 5 or lm2_px.shape[1] < 2):
        lm2_px = None
    delit, _ = delight_portrait_rgb(
        photo_rgb,
        delight_strength=delight_strength,
        specular_removal=specular_removal,
        landmarks_2d_px=lm2_px,
    )
    zbuf, sx_z, sy_z = _build_camera_zbuffer(verts, tris, cam)
    proj, depth = project_points_pinhole(pts, cam["R"], cam["t"], cam["f"], cam["cx"], cam["cy"])
    cam_pos = -cam["R"].T @ cam["t"]
    vdir = cam_pos[None, :] - pts
    vdir /= np.maximum(np.linalg.norm(vdir, axis=1, keepdims=True), 1e-8)
    ndotv = np.sum(nrms * vdir, axis=1)

    in_img = (
        (proj[:, 0] >= 1.0)
        & (proj[:, 0] <= float(cam["width"]) - 2.0)
        & (proj[:, 1] >= 1.0)
        & (proj[:, 1] <= float(cam["height"]) - 2.0)
        & (depth > 1e-3)
        & (ndotv > 0.12)
    )
    z_ix = np.clip(np.round(proj[:, 0] * sx_z).astype(np.int32), 0, zbuf.shape[1] - 1)
    z_iy = np.clip(np.round(proj[:, 1] * sy_z).astype(np.int32), 0, zbuf.shape[0] - 1)
    vis = in_img & (depth <= zbuf[z_iy, z_ix] + z_eps)

    m = len(pts)
    out_rgb = np.zeros((m, 3), dtype=np.float32)
    out_w = np.zeros(m, dtype=np.float32)
    if np.any(vis):
        out_rgb[vis] = _bilinear_sample(delit, proj[vis, 0], proj[vis, 1]).astype(np.float32)
        # Cubic facing falloff avoids stretched grazing silhouettes bleeding across cheeks/ears
        w_lin = np.clip((ndotv[vis] - 0.12) / 0.62, 0.0, 1.0)
        out_w[vis] = np.clip(w_lin * w_lin * w_lin, 0.02, 1.0).astype(np.float32)
    return out_rgb, out_w, vis


def synthesize_multiview_skin_pbr(
    verts: np.ndarray,
    tris: np.ndarray,
    tri_uvs: np.ndarray,
    photos_rgb: list[np.ndarray],
    cameras: list[dict[str, Any]],
    *,
    resolution: int = 1024,
    vgroups: dict[str, np.ndarray] | None = None,
    skin_tri_mask: np.ndarray | None = None,
    delight_strength: float = 0.78,
    specular_removal: float = 0.85,
    pore_strength: float = 0.65,
    ao_strength: float = 0.45,
    skin_roughness: float = 0.50,
    lip_roughness: float = 0.33,
    seed: int = 19,
) -> dict[str, Any]:
    """Bake 4-map relightable skin PBR (Base Color, Normal, Roughness, AO) on skin UDIM 1001 from 1-5 photos."""
    res = max(128, min(2048, int(resolution)))
    v = np.asarray(verts, dtype=np.float64)
    t_all = np.asarray(tris, dtype=np.int32)
    uv_all = np.asarray(tri_uvs, dtype=np.float64)

    # Strictly filter to UDIM 1001 skin tile (both U and V within [0, 1] with tiny seam tolerance)
    if skin_tri_mask is not None and len(skin_tri_mask) == len(t_all):
        s_mask = np.asarray(skin_tri_mask, dtype=bool)
    else:
        min_u, max_u = np.min(uv_all[:, :, 0], axis=1), np.max(uv_all[:, :, 0], axis=1)
        min_v, max_v = np.min(uv_all[:, :, 1], axis=1), np.max(uv_all[:, :, 1], axis=1)
        s_mask = (min_u >= -0.02) & (max_u <= 1.02) & (min_v >= -0.02) & (max_v <= 1.02)
    t_skin = t_all[s_mask]
    uv_skin = np.clip(uv_all[s_mask], 0.0, 1.0)
    if len(t_skin) == 0:
        raise ValueError("No valid UDIM 1001 skin triangles found on head mesh UV map")

    pos_map, nrm_map, scale_map, valid = _rasterize_uv_attributes(v, t_skin, uv_skin, res)
    if not np.any(valid):
        raise ValueError("UV rasterization produced zero valid skin texels on UDIM 1001 (check UV map)")
    vy, vx = np.nonzero(valid)
    pts = pos_map[vy, vx]
    nrms = nrm_map[vy, vx]
    z_eps = max(0.004, 0.012 * float(np.ptp(v[:, 1])))

    # Primary view projection
    albedo = np.zeros((res, res, 3), dtype=np.float32)
    vis_w = np.zeros((res, res), dtype=np.float32)
    views_used = 0
    side_contrib_accum = np.zeros((res, res), dtype=np.float32)

    if photos_rgb and cameras:
        cam0_use = attach_projected_landmarks(cameras[0], v)
        rgb0, w0, vis0 = _project_single_view(
            pts, nrms, v, t_all, photos_rgb[0], cam0_use,
            delight_strength=delight_strength, specular_removal=specular_removal, z_eps=z_eps,
        )
        if np.any(vis0):
            albedo[vy[vis0], vx[vis0]] = rgb0[vis0]
            vis_w[vy[vis0], vx[vis0]] = w0[vis0]
            views_used += 1

        # Multi-photo CIE Lab exposure/WB matching + 3-band spatial frequency fusion for side/profile views
        front_vis = vis_w.copy()
        front_lab_0 = _srgb_to_lab(albedo) if views_used > 0 else None
        ref_lab = front_lab_0.copy() if front_lab_0 is not None else None
        sig_broad = max(4.0, res * 0.045)
        sig_mid = max(1.8, res * 0.014)
        for idx in range(1, min(len(photos_rgb), len(cameras))):
            cami_use = attach_projected_landmarks(cameras[idx], v)
            rgbi, wi, visi = _project_single_view(
                pts, nrms, v, t_all, photos_rgb[idx], cami_use,
                delight_strength=delight_strength, specular_removal=specular_removal, z_eps=z_eps,
            )
            if not np.any(visi):
                continue
            views_used += 1
            side_img = np.zeros((res, res, 3), dtype=np.float32)
            side_w = np.zeros((res, res), dtype=np.float32)
            side_img[vy[visi], vx[visi]] = rgbi[visi]
            side_w[vy[visi], vx[visi]] = wi[visi]

            # CIE Lab exposure/WB match: prefer genuine frontal overlap; otherwise use live populated ref_lab (never black!)
            side_lab = _srgb_to_lab(side_img)
            if ref_lab is not None:
                ov_front = (front_vis > 0.25) & (side_w > 0.20)
                if front_lab_0 is not None and int(np.count_nonzero(ov_front)) >= 32:
                    ov_mask, ov_ref = ov_front, front_lab_0
                else:
                    ov_mask, ov_ref = (vis_w > 0.25) & (side_w > 0.20), ref_lab
                if int(np.count_nonzero(ov_mask)) >= 32:
                    for ch in range(3):
                        f_med = float(np.median(ov_ref[ov_mask, ch]))
                        s_med = float(np.median(side_lab[ov_mask, ch]))
                        delta = float(np.clip(f_med - s_med, -22.0, 22.0))
                        side_lab[..., ch] += delta
                    side_img = _lab_to_srgb(side_lab)

            # 3-band decomposition on side view: suppress harsh directional broad lighting, keep mid folds + fine detail!
            w_b = np.maximum(fft_gaussian_2d(side_w, sig_broad, periodic=False), 1e-5)
            w_m = np.maximum(fft_gaussian_2d(side_w, sig_mid, periodic=False), 1e-5)
            side_broad = np.zeros_like(side_img)
            side_mid = np.zeros_like(side_img)
            for ch in range(3):
                side_broad[..., ch] = fft_gaussian_2d(side_img[..., ch] * side_w, sig_broad, periodic=False) / w_b
                side_mid[..., ch] = fft_gaussian_2d(side_img[..., ch] * side_w, sig_mid, periodic=False) / w_m
            band_mid = side_mid - side_broad
            band_fine = side_img - side_mid

            # Base target tone on side pixels: smoothly diffused primary skin tone
            f_wb = np.maximum(fft_gaussian_2d(vis_w, sig_broad * 1.4, periodic=False), 1e-5)
            front_base = np.zeros_like(albedo)
            for ch in range(3):
                front_base[..., ch] = fft_gaussian_2d(albedo[..., ch] * vis_w, sig_broad * 1.4, periodic=False) / f_wb
            # Combine 22% side broad tone + 78% front-matched base + 45% mid folds + 100% fine pores/skin detail
            has_f_base = np.clip(f_wb * 3.0, 0.0, 1.0)[..., None]
            matched_broad = (0.22 * side_broad + 0.78 * front_base) * has_f_base + side_broad * (1.0 - has_f_base)
            fused_side = np.clip(matched_broad + 0.45 * band_mid + band_fine, 0.0, 1.0).astype(np.float32)

            # Normalized weight blend: side-only pixels (vis_w == 0) take 100% fused_side instead of blending against black!
            front_pref = vis_w * 1.35
            side_pref = side_w * 0.90
            denom = front_pref + side_pref
            side_present = side_w > 1e-4
            alpha = np.where(side_present & (denom > 1e-6), side_pref / np.maximum(denom, 1e-6), 0.0).astype(np.float32)
            # In strong frontal zones keep front eyes/lips crisp
            alpha = np.where(front_vis > 0.65, np.minimum(alpha, 0.18), alpha)
            albedo = np.clip(albedo * (1.0 - alpha[..., None]) + fused_side * alpha[..., None], 0.0, 1.0).astype(np.float32)
            side_contrib_accum = np.maximum(side_contrib_accum, alpha)
            vis_w = np.clip(np.maximum(vis_w, side_w * 0.95), 0.0, 1.0).astype(np.float32)
            ref_lab = _srgb_to_lab(albedo)

    # Record true photographic coverage BEFORE bilateral symmetry fill
    observed_uv_frac = float(np.mean(vis_w[valid] > 0.12)) if np.any(valid) else 0.0

    # Geometry-verified bilateral UV symmetry fill (only mirror pixels whose 3D positions are truly L/R mirror symmetric!)
    if np.any(vis_w > 0.25):
        mir_albedo = albedo[:, ::-1, :]
        mir_w = vis_w[:, ::-1]
        mir_pos = pos_map[:, ::-1, :]
        geo_sym = (
            valid
            & valid[:, ::-1]
            & (np.abs(mir_pos[..., 0] + pos_map[..., 0]) < 0.025)
            & (np.abs(mir_pos[..., 2] - pos_map[..., 2]) < 0.025)
            & (np.abs(mir_pos[..., 1] - pos_map[..., 1]) < 0.030)
        )
        sym_need = np.clip((0.35 - vis_w) / 0.35, 0.0, 1.0) * np.clip(mir_w * 1.4, 0.0, 1.0) * geo_sym.astype(np.float32)
        if np.any(sym_need > 0.02):
            albedo = np.clip(albedo * (1.0 - sym_need[..., None]) + mir_albedo * sym_need[..., None], 0.0, 1.0).astype(np.float32)
            vis_w = np.clip(np.maximum(vis_w, sym_need * 0.65), 0.0, 1.0).astype(np.float32)

    # CIE Lab anatomical scalp/ear/neck fill for unobserved regions + UV gutter dilation
    skin_obs = vis_w > 0.25
    if np.any(skin_obs):
        base_rgb = np.median(albedo[skin_obs], axis=0).astype(np.float32)
    else:
        base_rgb = np.array([0.66, 0.50, 0.42], dtype=np.float32)
    base_lab = _srgb_to_lab(base_rgb[None, None, :])[0, 0]

    sig_fill = max(6.0, res * 0.045)
    w_blur = np.maximum(fft_gaussian_2d(vis_w, sig_fill, periodic=False), 1e-5)
    diffused = np.zeros_like(albedo)
    for ch in range(3):
        diffused[..., ch] = fft_gaussian_2d(albedo[..., ch] * vis_w, sig_fill, periodic=False) / w_blur
    near_fill = np.clip(w_blur * 3.8, 0.0, 1.0)[..., None]
    unseen_rgb = diffused * near_fill + base_rgb[None, None, :] * (1.0 - near_fill)

    # Apply subtle CIE Lab anatomical shifts on unseen scalp/neck/ears (scaled by L so dark skin never clips)
    unseen_lab = _srgb_to_lab(unseen_rgb)
    l_scale = float(np.clip(base_lab[0] / 62.0, 0.35, 1.15))
    z_min, z_max = float(v[:, 2].min()), float(v[:, 2].max())
    z_span = max(0.08, z_max - z_min)
    z_norm = (pos_map[..., 2] - z_min) / z_span
    y_norm = pos_map[..., 1] / max(0.05, float(np.ptp(v[:, 1])) * 0.5)

    # Neck (low z): slightly deeper/cooler shadow; Crown/scalp (high z or back +Y): subtly cooler/desaturated
    neck_m = np.clip((0.28 - z_norm) / 0.20, 0.0, 1.0).astype(np.float32) * valid.astype(np.float32)
    scalp_m = np.clip(np.maximum((z_norm - 0.72) / 0.22, (y_norm - 0.25) / 0.55), 0.0, 1.0).astype(np.float32) * valid.astype(np.float32)
    unseen_lab[..., 0] += (-4.2 * neck_m - 1.2 * scalp_m) * l_scale
    unseen_lab[..., 1] += (-0.7 * neck_m - 1.4 * scalp_m) * l_scale
    unseen_lab[..., 2] += (0.4 * neck_m - 1.0 * scalp_m) * l_scale
    if vgroups and "ears" in vgroups and len(vgroups["ears"]) == len(v):
        ear_uv = _rasterize_vertex_scalar(t_skin, uv_skin, vgroups["ears"].astype(np.float32), res, default=0.0)
        unseen_lab[..., 0] += (-2.8 * ear_uv) * l_scale
        unseen_lab[..., 1] += (2.8 * ear_uv) * l_scale
        unseen_lab[..., 2] += (0.8 * ear_uv) * l_scale
    unseen_rgb = _lab_to_srgb(unseen_lab)

    blend_fill = np.clip(vis_w * 2.2, 0.0, 1.0)[..., None]
    albedo = np.clip(albedo * blend_fill + unseen_rgb * (1.0 - blend_fill), 0.0, 1.0).astype(np.float32)

    # Donor cheek micro-detail contrast calibration + 3D tri-planar pore/furrow relief
    luma = luminance(albedo)
    luma_detail = luma - fft_gaussian_2d(luma, max(1.8, res / 130.0), periodic=False)
    if np.any(skin_obs):
        fine_std = float(np.std(luma_detail[skin_obs]))
    else:
        fine_std = 0.015
    contrast_gain = float(np.clip(fine_std / 0.016, 0.55, 1.65))

    tri_h, tri_mottle = _triplanar_micro_skin_field(pos_map, nrm_map, valid, seed=seed)

    # Suppress dermal pores on vermilion lips & eyelids
    pore_mask = np.ones((res, res), dtype=np.float32)
    lip_mask = np.zeros((res, res), dtype=np.float32)
    if vgroups and "upper_lip" in vgroups and "lower_lip" in vgroups and len(vgroups["upper_lip"]) == len(v):
        lip_v = np.clip(vgroups["upper_lip"].astype(np.float32) + vgroups["lower_lip"].astype(np.float32), 0.0, 1.0)
        lip_mask = _rasterize_vertex_scalar(t_skin, uv_skin, lip_v, res, default=0.0)
    else:
        lm3 = infer_head_landmarks_3d(v)
        if len(lm3) >= 5 and np.any(valid):
            lip_c = 0.5 * (lm3[3] + lm3[4])
            lip_w = max(float(np.linalg.norm(lm3[3] - lm3[4])) * 0.58, 0.015)
            d_lip = np.linalg.norm((pos_map - lip_c[None, None, :]) / np.array([lip_w, lip_w, 0.42 * lip_w]), axis=-1)
            lip_mask = (np.clip(1.0 - d_lip, 0.0, 1.0) * valid.astype(np.float32)).astype(np.float32)
    pore_mask *= (1.0 - 0.85 * lip_mask)
    if vgroups and "eye_sockets" in vgroups and len(vgroups["eye_sockets"]) == len(v):
        eye_uv = _rasterize_vertex_scalar(t_skin, uv_skin, vgroups["eye_sockets"].astype(np.float32), res, default=0.0)
        pore_mask *= (1.0 - 0.65 * eye_uv)

    def _dilate_uv_scalar(field: np.ndarray, mask: np.ndarray, passes: int = 4) -> np.ndarray:
        out = field.astype(np.float32, copy=True)
        m = mask.astype(bool, copy=True)
        for _ in range(passes):
            if np.all(m):
                break
            p_f = np.pad(out, 1, mode="edge")
            p_m = np.pad(m.astype(np.float32), 1, mode="constant", constant_values=0.0)
            s_val = p_f[:-2, 1:-1] * p_m[:-2, 1:-1] + p_f[2:, 1:-1] * p_m[2:, 1:-1] + p_f[1:-1, :-2] * p_m[1:-1, :-2] + p_f[1:-1, 2:] * p_m[1:-1, 2:]
            s_cnt = p_m[:-2, 1:-1] + p_m[2:, 1:-1] + p_m[1:-1, :-2] + p_m[1:-1, 2:]
            fill = (~m) & (s_cnt > 0.5)
            if not np.any(fill):
                break
            out[fill] = s_val[fill] / s_cnt[fill]
            m[fill] = True
        return out

    m_norm = scale_map / max(float(np.median(scale_map[valid])) if np.any(valid) else 1.0, 1e-4)
    photo_relief = luma_detail * np.clip(vis_w * 1.6, 0.0, 1.0)
    h_field = (
        (0.55 * tri_h * contrast_gain + 2.1 * photo_relief)
        * float(pore_strength)
        * pore_mask
        * np.clip(1.0 / np.sqrt(m_norm), 0.55, 1.65)
    ).astype(np.float32)
    h_field = _dilate_uv_scalar(h_field, valid, passes=4)
    # OpenGL tangent-space normal map via edge-clamped Sobel gradients (zero wrap-around UV seam cliffs!)
    hp = np.pad(h_field, 1, mode="edge")
    gx = (
        (hp[1:-1, 2:] - hp[1:-1, :-2])
        + 0.5 * (hp[:-2, 2:] - hp[:-2, :-2])
        + 0.5 * (hp[2:, 2:] - hp[2:, :-2])
    ) * 0.5
    gy = (
        (hp[2:, 1:-1] - hp[:-2, 1:-1])
        + 0.5 * (hp[2:, :-2] - hp[:-2, :-2])
        + 0.5 * (hp[2:, 2:] - hp[:-2, 2:])
    ) * 0.5
    nx = -gx * 0.14
    ny = -gy * 0.14
    nz = np.ones_like(nx)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz)
    normal_gl = np.stack((0.5 + 0.5 * (nx / nlen), 0.5 + 0.5 * (ny / nlen), 0.5 + 0.5 * (nz / nlen)), axis=-1).astype(np.float32)

    # Anatomically zoned roughness: matte cheeks, slightly oilier T-zone (nose/forehead), moist lips, drier scalp/neck
    rough = np.full((res, res), float(skin_roughness), dtype=np.float32)
    t_zone = np.zeros((res, res), dtype=np.float32)
    if vgroups and "nose_region" in vgroups and len(vgroups["nose_region"]) == len(v):
        t_zone = _rasterize_vertex_scalar(t_skin, uv_skin, vgroups["nose_region"].astype(np.float32), res, default=0.0)
    else:
        x_abs = np.abs(pos_map[..., 0]) / max(0.05, float(np.ptp(v[:, 0])) * 0.5)
        front_f = np.clip(-pos_map[..., 1] / max(0.04, float(np.ptp(v[:, 1])) * 0.35), 0.0, 1.0)
        t_zone = (np.exp(-(x_abs / 0.28) ** 2) * np.clip((z_norm - 0.38) / 0.25, 0.0, 1.0) * front_f * valid).astype(np.float32)
    rough -= 0.075 * t_zone
    rough += 0.065 * scalp_m + 0.045 * neck_m
    rough += np.clip(0.032 * tri_h + 0.025 * tri_mottle, -0.06, 0.07)
    rough = rough * (1.0 - lip_mask) + float(lip_roughness) * lip_mask
    rough = _dilate_uv_scalar(rough, valid, passes=4)
    rough = np.clip(rough, 0.16, 0.90).astype(np.float32)

    # Crevice & hemispherical ambient occlusion map (dilate into UV gutters BEFORE blur to eliminate white seam halos!)
    v_ao = _compute_vertex_crevice_ao(v, t_all)
    ao_raw = _rasterize_vertex_scalar(t_skin, uv_skin, v_ao, res, default=1.0)
    ao_raw = _dilate_uv_scalar(ao_raw, valid, passes=4)
    ao_smooth = fft_gaussian_2d(ao_raw, max(1.0, res / 256.0), periodic=False)
    ao_map = np.clip(1.0 - float(ao_strength) * (1.0 - ao_smooth), 0.25, 1.0).astype(np.float32)

    vis_frac = float(np.mean(vis_w[valid] > 0.12)) if np.any(valid) else 0.0
    side_frac = float(np.mean(side_contrib_accum[valid] > 0.08)) if np.any(valid) else 0.0
    return {
        "albedo_srgb": albedo,
        "normal_gl": normal_gl,
        "roughness": rough,
        "ao": ao_map,
        "visibility_mask": vis_w,
        "visible_uv_frac": round(vis_frac, 4),
        "observed_uv_frac": round(observed_uv_frac, 4),
        "synthesized_uv_frac": round(max(0.0, 1.0 - observed_uv_frac), 4),
        "side_contrib_frac": round(side_frac, 4),
        "views_used": int(views_used),
        "fine_skin_std": round(fine_std, 5),
        "resolution": int(res),
    }
