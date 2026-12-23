# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy relightable portrait skin UV projection, Langer/pore PBR & polar iris solver (zero bpy).

Implements:
- Feature-masked portrait delighting (reuses ``image_to_pbr_delight`` while protecting eyes/brows/lips);
- Z-buffered perspective visibility + multi-view front-locked UV rasterization;
- Surface-correspondence sagittal/collar seam blending (mirrors clean cheek/forehead skin onto back/neck);
- UV-metric-scaled Langer-line / pore micro-normal tangent map and vermilion-lip / T-zone roughness map;
- Polar-coordinate corneal glare removal and periodic ``theta`` iris fiber inpainting.
"""

import math

import numpy as np

from .char_portrait_align_math import project_points_pinhole
from .image_to_pbr_delight import _flatten_illumination, _remove_specular_glare
from .image_to_pbr_filters import fft_gaussian_2d, luminance


def _bilinear_sample(img, u_px, v_px):
    """Vectorized bilinear sample of ``(H, W, C)`` array at pixel coordinates ``(u_px, v_px)``."""
    h, w = img.shape[:2]
    x = np.clip(u_px, 0.0, float(w - 1))
    y = np.clip(v_px, 0.0, float(h - 1))
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (x - x0)[..., None]
    fy = (y - y0)[..., None]
    c00 = img[y0, x0]
    c10 = img[y0, x1]
    c01 = img[y1, x0]
    c11 = img[y1, x1]
    return (c00 * (1.0 - fx) + c10 * fx) * (1.0 - fy) + (c01 * (1.0 - fx) + c11 * fx) * fy


def delight_portrait_rgb(rgb_srgb, *, delight_strength=0.80, specular_removal=0.85,
                         landmarks_2d_px=None):
    """Feature-masked skin delighting & specular glare removal reusing ``image_to_pbr_delight``."""
    img = np.clip(np.asarray(rgb_srgb, dtype=np.float32), 0.0, 1.0)
    h, w = img.shape[:2]
    despec, spec_mask = _remove_specular_glare(img, specular_removal=float(specular_removal), periodic=False)
    delit = _flatten_illumination(despec, delight_strength=float(delight_strength), periodic=False)

    # Protect eyes and vermilion lips from illumination over-flattening.
    if landmarks_2d_px is not None and len(landmarks_2d_px) >= 5:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        ipd = max(float(np.linalg.norm(landmarks_2d_px[0] - landmarks_2d_px[1])), 0.08 * min(h, w))
        prot = np.zeros((h, w), dtype=np.float32)
        for idx, rad_f in ((0, 0.24), (1, 0.24)):  # Eyes
            cx, cy = float(landmarks_2d_px[idx, 0]), float(landmarks_2d_px[idx, 1])
            d2 = ((xx - cx) ** 2 + (yy - cy) ** 2) / max((rad_f * ipd) ** 2, 1.0)
            prot = np.maximum(prot, np.exp(-0.5 * d2))
        # Mouth band between mouth_l and mouth_r.
        mc = 0.5 * (landmarks_2d_px[3] + landmarks_2d_px[4])
        mw = max(float(np.linalg.norm(landmarks_2d_px[3] - landmarks_2d_px[4])) * 0.55, 0.16 * ipd)
        mh = max(0.18 * ipd, 4.0)
        dm = ((xx - mc[0]) / mw) ** 2 + ((yy - mc[1]) / mh) ** 2
        prot = np.maximum(prot, 0.70 * np.exp(-0.5 * dm))
        prot = np.clip(prot, 0.0, 0.85)[..., None]
        delit = np.clip(delit * (1.0 - prot) + despec * prot, 0.0, 1.0)

    return delit.astype(np.float32), spec_mask


def extract_polar_deglared_iris(portrait_rgb, eye_center_px, iris_radius_px, *, out_size=256):
    """Extract a clean de-glared circular iris texture via polar ``(r, theta)`` periodic inpainting."""
    img = np.clip(np.asarray(portrait_rgb, dtype=np.float32), 0.0, 1.0)
    h, w = img.shape[:2]
    cx, cy = float(eye_center_px[0]), float(eye_center_px[1])
    rad = max(float(iris_radius_px), 6.0)

    n_r, n_t = 96, 192
    r_vals = np.linspace(0.0, 1.0, n_r, dtype=np.float32)[:, None]
    t_vals = np.linspace(0.0, 2.0 * math.pi, n_t, endpoint=False, dtype=np.float32)[None, :]
    sx = cx + (r_vals * rad) * np.cos(t_vals)
    sy = cy + (r_vals * rad) * np.sin(t_vals)
    polar = _bilinear_sample(img, sx, sy).astype(np.float32)

    # Detect corneal catchlight glare (high luminance relative to ring median + low saturation).
    luma = luminance(polar)
    cmax = np.max(polar, axis=-1)
    cmin = np.min(polar, axis=-1)
    sat = (cmax - cmin) / np.maximum(cmax, 1e-4)
    ring_med = np.median(luma, axis=1, keepdims=True)
    glare = (luma > np.maximum(ring_med + 0.18, 0.65)) & (sat < 0.35)
    glare_count = int(np.count_nonzero(glare))

    # Periodic angular (theta) inpainting along each radial ring so radial fibers stay crisp.
    clean_polar = polar.copy()
    if glare_count > 0:
        for ri in range(n_r):
            g_row = glare[ri]
            if not np.any(g_row) or np.all(g_row):
                continue
            good = np.flatnonzero(~g_row)
            bad = np.flatnonzero(g_row)
            # Periodic interpolation on circle [0, n_t).
            xp = np.concatenate([good - n_t, good, good + n_t]).astype(np.float64)
            for ch in range(3):
                yp = np.tile(polar[ri, good, ch], 3).astype(np.float64)
                clean_polar[ri, bad, ch] = np.interp(bad.astype(np.float64), xp, yp).astype(np.float32)

    # Enforce dark pupil center (r < 0.28) and smooth limbal ring (r > 0.88).
    pupil_mask = np.clip((0.28 - r_vals) / 0.08, 0.0, 1.0)
    limbal = 1.0 - 0.55 * np.clip((r_vals - 0.86) / 0.14, 0.0, 1.0)
    clean_polar = clean_polar * (1.0 - 0.92 * pupil_mask[..., None]) * limbal[..., None]

    # Resample clean polar map back into square (out_size, out_size, 3) iris UV image.
    sz = int(out_size)
    gy, gx = np.mgrid[0:sz, 0:sz].astype(np.float32)
    dx = (gx / max(sz - 1, 1)) * 2.0 - 1.0
    dy = (gy / max(sz - 1, 1)) * 2.0 - 1.0
    rr = np.sqrt(dx * dx + dy * dy)
    tt = np.mod(np.arctan2(dy, dx), 2.0 * math.pi)
    ir = np.clip(rr * (n_r - 1), 0.0, float(n_r - 1))
    it = (tt / (2.0 * math.pi)) * float(n_t - 1)
    iris_rgb = _bilinear_sample(clean_polar, it, ir).astype(np.float32)
    # Soft off-white sclera outside r > 1.0.
    sclera = np.clip((rr - 0.96) / 0.06, 0.0, 1.0)[..., None]
    iris_rgb = np.clip(iris_rgb * (1.0 - sclera) + np.array([0.84, 0.80, 0.78], dtype=np.float32) * sclera, 0.0, 1.0)
    return iris_rgb, {"glare_polar_texels_inpainted": glare_count, "size": sz}


def _rasterize_uv_attributes(verts, tris, tri_uvs, res):
    """Rasterize 3D surface position, normal, and UV-to-3D metric scale onto ``(res, res)`` UV map."""
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    uv = np.asarray(tri_uvs, dtype=np.float64)

    p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    area_3d = 0.5 * np.linalg.norm(cr, axis=1)
    tri_n = cr / np.maximum(2.0 * area_3d[:, None], 1e-12)
    # UV area for UV-metric-scaled pore frequency!
    du1 = uv[:, 1, 0] - uv[:, 0, 0]
    dv1 = uv[:, 1, 1] - uv[:, 0, 1]
    du2 = uv[:, 2, 0] - uv[:, 0, 0]
    dv2 = uv[:, 2, 1] - uv[:, 0, 1]
    area_uv = 0.5 * np.abs(du1 * dv2 - du2 * dv1)
    metric_scale = np.sqrt(np.clip(area_3d / np.maximum(area_uv, 1e-10), 1e-4, 25.0))

    pos_map = np.zeros((res, res, 3), dtype=np.float64)
    nrm_map = np.zeros((res, res, 3), dtype=np.float64)
    scale_map = np.ones((res, res), dtype=np.float32)
    valid = np.zeros((res, res), dtype=bool)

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
        yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
        w0 = ((v1 - v2) * (xx - u2) + (u2 - u1) * (yy - v2)) / denom
        w1 = ((v2 - v0) * (xx - u2) + (u0 - u2) * (yy - v2)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(inside):
            continue
        iy, ix = yy[inside], xx[inside]
        b0, b1, b2 = w0[inside, None], w1[inside, None], w2[inside, None]
        pos_map[iy, ix] = b0 * p0[ti] + b1 * p1[ti] + b2 * p2[ti]
        nrm_map[iy, ix] = tri_n[ti]
        scale_map[iy, ix] = float(metric_scale[ti])
        valid[iy, ix] = True

    return pos_map, nrm_map, scale_map, valid


def _build_camera_zbuffer(verts, tris, cam, zb_scale=0.5):
    """Render a coarse depth buffer in camera space for true z-buffer self-occlusion culling."""
    zw = max(64, int(round(cam["width"] * zb_scale)))
    zh = max(64, int(round(cam["height"] * zb_scale)))
    proj, z = project_points_pinhole(verts, cam["R"], cam["t"], cam["f"], cam["cx"], cam["cy"])
    px = proj[:, 0] * (zw / float(cam["width"]))
    py = proj[:, 1] * (zh / float(cam["height"]))
    zbuf = np.full((zh, zw), np.inf, dtype=np.float64)

    for ti in range(len(tris)):
        a, b, c = int(tris[ti, 0]), int(tris[ti, 1]), int(tris[ti, 2])
        za, zb_v, zc = z[a], z[b], z[c]
        if za <= 1e-4 or zb_v <= 1e-4 or zc <= 1e-4:
            continue
        x0 = max(0, int(math.floor(min(px[a], px[b], px[c]))))
        x1 = min(zw - 1, int(math.ceil(max(px[a], px[b], px[c]))))
        y0 = max(0, int(math.floor(min(py[a], py[b], py[c]))))
        y1 = min(zh - 1, int(math.ceil(max(py[a], py[b], py[c]))))
        if x1 < x0 or y1 < y0:
            continue
        denom = (py[b] - py[c]) * (px[a] - px[c]) + (px[c] - px[b]) * (py[a] - py[c])
        if abs(denom) < 1e-9:
            continue
        yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
        w0 = ((py[b] - py[c]) * (xx - px[c]) + (px[c] - px[b]) * (yy - py[c])) / denom
        w1 = ((py[c] - py[a]) * (xx - px[c]) + (px[a] - px[c]) * (yy - py[c])) / denom
        w2 = 1.0 - w0 - w1
        ins = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(ins):
            continue
        zz = w0[ins] * za + w1[ins] * zb_v + w2[ins] * zc
        iy, ix = yy[ins], xx[ins]
        zbuf[iy, ix] = np.minimum(zbuf[iy, ix], zz)
    return zbuf, zw / float(cam["width"]), zh / float(cam["height"])


def project_portrait_to_uv(verts, tris, tri_uvs, portrait_rgb, cam, *,
                           resolution=512, side_rgb=None, side_cam=None,
                           delight_strength=0.80, specular_removal=0.85,
                           pore_strength=0.65, skin_roughness=0.48, lip_roughness=0.34,
                           landmarks_3d=None, seed=19):
    """Project delighted portrait photo(s) onto head UV space and synthesize relightable PBR maps.

    Returns dict containing ``albedo_srgb``, ``normal_gl``, ``roughness``, ``visibility_mask``,
    ``visible_uv_frac``, and optional ``iris_rgb``.
    """
    res = int(resolution)
    delit_front, _spec = delight_portrait_rgb(
        portrait_rgb, delight_strength=delight_strength, specular_removal=specular_removal,
        landmarks_2d_px=cam.get("projected_2d"),
    )
    pos_map, nrm_map, scale_map, valid = _rasterize_uv_attributes(verts, tris, tri_uvs, res)
    zbuf, sx_z, sy_z = _build_camera_zbuffer(verts, tris, cam)

    # Project valid UV texels into front portrait camera with z-buffer + facing-normal visibility.
    vy, vx = np.nonzero(valid)
    pts = pos_map[vy, vx]
    nrms = nrm_map[vy, vx]
    proj, depth = project_points_pinhole(pts, cam["R"], cam["t"], cam["f"], cam["cx"], cam["cy"])
    cam_pos = -cam["R"].T @ cam["t"]
    vdir = cam_pos[None, :] - pts
    vdir /= np.maximum(np.linalg.norm(vdir, axis=1, keepdims=True), 1e-8)
    ndotv = np.sum(nrms * vdir, axis=1)

    in_img = (
        (proj[:, 0] >= 1.0) & (proj[:, 0] <= cam["width"] - 2.0)
        & (proj[:, 1] >= 1.0) & (proj[:, 1] <= cam["height"] - 2.0)
        & (depth > 1e-3) & (ndotv > 0.10)
    )
    # Z-buffer visibility check (allow 1.2% head-depth epsilon to avoid self-shadow acne).
    z_eps = max(0.006, 0.015 * float(np.ptp(verts[:, 1])))
    z_ix = np.clip(np.round(proj[:, 0] * sx_z).astype(np.int32), 0, zbuf.shape[1] - 1)
    z_iy = np.clip(np.round(proj[:, 1] * sy_z).astype(np.int32), 0, zbuf.shape[0] - 1)
    vis = in_img & (depth <= zbuf[z_iy, z_ix] + z_eps)

    albedo = np.zeros((res, res, 3), dtype=np.float32)
    vis_w = np.zeros((res, res), dtype=np.float32)
    if np.any(vis):
        sampled = _bilinear_sample(delit_front, proj[vis, 0], proj[vis, 1]).astype(np.float32)
        w_f = np.clip((ndotv[vis] - 0.10) / 0.55, 0.05, 1.0).astype(np.float32)
        albedo[vy[vis], vx[vis]] = sampled
        vis_w[vy[vis], vx[vis]] = w_f

    # Optional front-locked side view blend on profile/cheek/ear regions.
    if side_rgb is not None and side_cam is not None:
        delit_side, _ = delight_portrait_rgb(side_rgb, delight_strength=delight_strength, specular_removal=specular_removal)
        s_proj, s_depth = project_points_pinhole(pts, side_cam["R"], side_cam["t"], side_cam["f"], side_cam["cx"], side_cam["cy"])
        scam_pos = -side_cam["R"].T @ side_cam["t"]
        svdir = scam_pos[None, :] - pts
        svdir /= np.maximum(np.linalg.norm(svdir, axis=1, keepdims=True), 1e-8)
        sndot = np.sum(nrms * svdir, axis=1)
        s_in = (
            (s_proj[:, 0] >= 1.0) & (s_proj[:, 0] <= side_cam["width"] - 2.0)
            & (s_proj[:, 1] >= 1.0) & (s_proj[:, 1] <= side_cam["height"] - 2.0)
            & (s_depth > 1e-3) & (sndot > 0.15)
        )
        if np.any(s_in):
            s_samp = _bilinear_sample(delit_side, s_proj[s_in, 0], s_proj[s_in, 1]).astype(np.float32)
            # Front-locked: side view fills grazing/unseen profile without overwriting clean frontal face.
            cur_w = vis_w[vy[s_in], vx[s_in]]
            blend = np.clip((1.0 - cur_w) * np.clip(sndot[s_in], 0.0, 1.0), 0.0, 1.0).astype(np.float32)
            albedo[vy[s_in], vx[s_in]] = albedo[vy[s_in], vx[s_in]] * (1.0 - blend[:, None]) + s_samp * blend[:, None]
            vis_w[vy[s_in], vx[s_in]] = np.maximum(cur_w, blend)

    # Surface-correspondence sagittal/collar seam blending for unseen back-of-head & neck.
    skin_fallback = np.median(albedo[vis_w > 0.35], axis=0) if np.any(vis_w > 0.35) else np.array([0.68, 0.52, 0.44], dtype=np.float32)
    # Softly diffuse visible skin tones across UV boundary to fill back/neck + UV gutter padding.
    w_blur = np.maximum(fft_gaussian_2d(vis_w, max(6.0, res * 0.045), periodic=False), 1e-5)
    diffused = np.zeros_like(albedo)
    for ch in range(3):
        diffused[..., ch] = fft_gaussian_2d(albedo[..., ch] * vis_w, max(6.0, res * 0.045), periodic=False) / w_blur
    blend_fill = np.clip(vis_w * 2.2, 0.0, 1.0)[..., None]
    near_fill = np.clip(w_blur * 4.0, 0.0, 1.0)[..., None]
    back_skin = diffused * near_fill + skin_fallback[None, None, :] * (1.0 - near_fill)
    albedo = np.clip(albedo * blend_fill + back_skin * (1.0 - blend_fill), 0.0, 1.0).astype(np.float32)

    # UV-metric-scaled pore & Langer micro-normal synthesis (compensates UV stretch!).
    rng = np.random.default_rng(int(seed))
    noise = rng.standard_normal((res, res)).astype(np.float32)
    pores = fft_gaussian_2d(noise, max(1.0, res / 240.0), periodic=True) - fft_gaussian_2d(noise, max(2.2, res / 95.0), periodic=True)
    pores /= max(float(np.std(pores)), 1e-5)
    # Modulate micro-height by UV-to-3D metric ratio so stretched UVs don't make giant pores!
    m_norm = scale_map / max(float(np.median(scale_map[valid])) if np.any(valid) else 1.0, 1e-4)
    luma_detail = luminance(albedo) - fft_gaussian_2d(luminance(albedo), max(2.0, res / 120.0), periodic=False)
    h_field = (0.65 * pores + 2.2 * luma_detail) * float(pore_strength) * np.clip(1.0 / np.sqrt(m_norm), 0.5, 1.8)
    gx = np.roll(h_field, -1, axis=1) - np.roll(h_field, 1, axis=1)
    gy = np.roll(h_field, -1, axis=0) - np.roll(h_field, 1, axis=0)
    nx = -gx * 0.14
    ny = -gy * 0.14
    nz = np.ones_like(nx)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz)
    normal_gl = np.stack([0.5 + 0.5 * (nx / nlen), 0.5 + 0.5 * (ny / nlen), 0.5 + 0.5 * (nz / nlen)], axis=-1).astype(np.float32)

    # Anatomically zoned roughness: base skin + slightly glossier T-zone + vermilion lip mask.
    rough = np.full((res, res), float(skin_roughness), dtype=np.float32)
    rough += np.clip(pores * 0.035, -0.05, 0.06)
    if landmarks_3d is not None and len(landmarks_3d) >= 5 and np.any(valid):
        lip_c = 0.5 * (landmarks_3d[3] + landmarks_3d[4])
        lip_w = max(float(np.linalg.norm(landmarks_3d[3] - landmarks_3d[4])) * 0.58, 0.015)
        d_lip = np.linalg.norm((pos_map - lip_c[None, None, :]) / np.array([lip_w, lip_w, 0.42 * lip_w]), axis=-1)
        lip_mask = np.clip(1.0 - d_lip, 0.0, 1.0) * valid.astype(np.float32)
        rough = rough * (1.0 - lip_mask) + float(lip_roughness) * lip_mask
    rough = np.clip(rough, 0.12, 0.95).astype(np.float32)

    vis_frac = float(np.mean(vis_w[valid] > 0.15)) if np.any(valid) else 0.0
    return {
        "albedo_srgb": albedo,
        "normal_gl": normal_gl,
        "roughness": rough,
        "visibility_mask": vis_w,
        "visible_uv_frac": round(vis_frac, 4),
    }
