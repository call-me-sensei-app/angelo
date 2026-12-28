# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy perspective quad homography, curved Coons edges, Zhang-He aspect recovery & anisotropic mipmap warp."""

import math
import numpy as np

from ...image_to_pbr_filters import linear_to_srgb, sanitize_rgba, srgb_to_linear

TYPICAL_FOCAL = 0.85  # ~30 mm full-frame equiv. fallback when tilted on only one axis
_EDGE_NAMES = ("top", "right", "bottom", "left")
_EDGE_VERTS = {"top": (0, 1), "right": (1, 2), "bottom": (3, 2), "left": (0, 3)}


def _is_strictly_convex_cw(ring):
    """Return True if 4 points in top-down image coords form a strictly convex clockwise quad."""
    for i in range(4):
        ax, ay = ring[(i + 1) % 4] - ring[i]
        bx, by = ring[(i + 2) % 4] - ring[(i + 1) % 4]
        if (ax * by - ay * bx) <= 1e-9:
            return False
    return True


def _quad_area(ring):
    return 0.5 * abs(sum(
        ring[i, 0] * ring[(i + 1) % 4, 1] - ring[(i + 1) % 4, 0] * ring[i, 1]
        for i in range(4)
    ))


def order_quad_with_bends(corners, edge_bends=None, *, preserve_rotation=False):
    """Canonicalize 4 normalized ``[x, y]`` corners into CW ``[TL, TR, BR, BL]`` and remap ``edge_bends`` cleanly.

    When ``preserve_rotation=True`` and ``corners`` are already a strictly convex CW quad, vertex 0 is kept
    as given so intentional 90/180/270-degree upright orientation is preserved.
    """
    pts = np.asarray(corners, dtype=np.float64)
    if pts.shape != (4, 2) or not np.all(np.isfinite(pts)):
        raise ValueError("quad_corners must be 4 finite [x, y] points")

    if preserve_rotation and _is_strictly_convex_cw(pts):
        ring = pts.copy()
        perm = np.array([0, 1, 2, 3], dtype=np.int32)
    else:
        cx, cy = float(np.mean(pts[:, 0])), float(np.mean(pts[:, 1]))
        angles = np.arctan2(pts[:, 1] - cy, pts[:, 0] - cx)
        order = np.argsort(angles, kind="stable")
        ring = pts[order]
        tl_idx = int(np.argmin(ring[:, 0] + ring[:, 1]))
        ring = np.roll(ring, -tl_idx, axis=0)
        perm = np.roll(order, -tl_idx)

    if _quad_area(ring) < 1e-6:
        raise ValueError("quad_corners define a degenerate zero-area polygon")

    if not edge_bends or not isinstance(edge_bends, dict):
        return ring, edge_bends
    if np.array_equal(perm, np.array([0, 1, 2, 3], dtype=np.int32)):
        return ring, edge_bends

    # Remap each original edge's bend control points onto whichever canonical edge connects the same pair.
    inv_pos = {int(orig_i): new_i for new_i, orig_i in enumerate(perm)}
    remapped = {k: [] for k in _EDGE_NAMES}
    pair_to_canon = {}
    for ename, (u, v) in _EDGE_VERTS.items():
        pair_to_canon[(u, v)] = (ename, False)
        pair_to_canon[(v, u)] = (ename, True)
    for orig_name, (ou, ov) in _EDGE_VERTS.items():
        pts_list = edge_bends.get(orig_name)
        if not pts_list:
            continue
        nu, nv = inv_pos[ou], inv_pos[ov]
        hit = pair_to_canon.get((nu, nv))
        if hit is None:
            continue
        new_name, flip_t = hit
        for item in pts_list:
            if len(item) >= 3:
                t, dx, dy = float(item[0]), float(item[1]), float(item[2])
                remapped[new_name].append([1.0 - t if flip_t else t, dx, dy])
    return ring, remapped


def order_quad_corners(corners, *, preserve_rotation=False):
    """Canonicalize 4 normalized photo ``[x, y]`` corners into clockwise ``[TL, TR, BR, BL]`` order."""
    ring, _ = order_quad_with_bends(corners, None, preserve_rotation=preserve_rotation)
    return ring


def square_to_quad_homography(corners, *, preserve_rotation=False):
    """Compute Heckbert's closed-form 3x3 projective homography mapping unit square ``[0, 1]^2`` -> quad.

    Returns ``(H_3x3, is_projective)``. Automatically falls back to ``(None, False)`` (bilinear warp)
    when the quad is non-convex or approaches the projective horizon (``w < 0.08``).
    """
    ring = order_quad_corners(corners, preserve_rotation=preserve_rotation)
    if not _is_strictly_convex_cw(ring):
        return None, False
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = ring
    dx1, dx2 = x1 - x2, x3 - x2
    dy1, dy2 = y1 - y2, y3 - y2
    dx3 = x0 - x1 + x2 - x3
    dy3 = y0 - y1 + y2 - y3
    det = dx1 * dy2 - dx2 * dy1
    if abs(det) < 1e-10:
        return None, False
    g = (dx3 * dy2 - dx2 * dy3) / det
    h = (dx1 * dy3 - dx3 * dy1) / det
    if min(1.0, 1.0 + g, 1.0 + h, 1.0 + g + h) < 0.08:
        return None, False
    a = x1 - x0 + g * x1
    b = x3 - x0 + h * x3
    c = x0
    d = y1 - y0 + g * y1
    e = y3 - y0 + h * y3
    f = y0
    H = np.array([[a, b, c], [d, e, f], [g, h, 1.0]], dtype=np.float64)
    return H, True


def estimate_perspective_aspect(corners, image_w, image_h, *, preserve_rotation=False):
    """Estimate real-world rectangle width/height ratio using Zhang & He (2007) vanishing-point focal recovery."""
    ring = order_quad_corners(corners, preserve_rotation=preserve_rotation)
    w = max(1.0, float(image_w))
    h = max(1.0, float(image_h))
    cx, cy = 0.5 * w, 0.5 * h
    m1 = np.array([ring[0, 0] * w - cx, ring[0, 1] * h - cy, 1.0], dtype=np.float64)
    m2 = np.array([ring[1, 0] * w - cx, ring[1, 1] * h - cy, 1.0], dtype=np.float64)
    m4 = np.array([ring[2, 0] * w - cx, ring[2, 1] * h - cy, 1.0], dtype=np.float64)
    m3 = np.array([ring[3, 0] * w - cx, ring[3, 1] * h - cy, 1.0], dtype=np.float64)

    pix_w = 0.5 * (float(np.hypot(*(m2[:2] - m1[:2]))) + float(np.hypot(*(m4[:2] - m3[:2]))))
    pix_h = 0.5 * (float(np.hypot(*(m3[:2] - m1[:2]))) + float(np.hypot(*(m4[:2] - m2[:2]))))
    fallback = float(np.clip(pix_w / max(pix_h, 1e-6), 0.125, 8.0))

    m1xm4 = np.cross(m1, m4)
    d2 = float(np.dot(np.cross(m2, m4), m3))
    d3 = float(np.dot(np.cross(m3, m4), m2))
    if abs(d2) < 1e-9 or abs(d3) < 1e-9:
        return fallback
    k2 = float(np.dot(m1xm4, m3)) / d2
    k3 = float(np.dot(m1xm4, m2)) / d3
    if not (math.isfinite(k2) and math.isfinite(k3)) or k2 <= 0.05 or k3 <= 0.05:
        return fallback

    n2 = k2 * m2 - m1
    n3 = k3 * m3 - m1
    max_dim = max(w, h)
    focal = TYPICAL_FOCAL * max_dim
    denom = float(n2[2] * n3[2])
    if abs(denom) > 1e-6:
        f2 = -(float(n2[0] * n3[0] + n2[1] * n3[1])) / denom
        if f2 > 0.0:
            f_est = math.sqrt(f2)
            rel_f = f_est / max_dim
            if 0.35 <= rel_f <= 6.0:
                focal = f_est

    w_3d = math.sqrt(float(n2[0] * n2[0] + n2[1] * n2[1]) + float(n2[2] * focal) ** 2)
    h_3d = math.sqrt(float(n3[0] * n3[0] + n3[1] * n3[1]) + float(n3[2] * focal) ** 2)
    if h_3d < 1e-6 or not math.isfinite(w_3d / h_3d):
        return fallback
    return float(np.clip(w_3d / h_3d, 0.125, 8.0))


def _pchip_tangents_1d(ts, ys):
    """Monotone Fritsch-Carlson (PCHIP) cubic Hermite slopes (never overshoots flat plateaus/arches)."""
    n = len(ts)
    h = np.diff(ts)
    d = np.diff(ys) / np.maximum(h, 1e-6)
    m = np.zeros(n, dtype=np.float64)
    if n == 2:
        m[0] = m[1] = d[0]
        return m
    for k in range(1, n - 1):
        if d[k - 1] * d[k] > 0.0:
            w1 = 2.0 * h[k] + h[k - 1]
            w2 = h[k] + 2.0 * h[k - 1]
            m[k] = (w1 + w2) / (w1 / d[k - 1] + w2 / d[k])
        else:
            m[k] = 0.0

    def _end_slope(h0, h1, d0, d1):
        val = ((2.0 * h0 + h1) * d0 - h0 * d1) / max(h0 + h1, 1e-6)
        if val * d0 <= 0.0:
            return 0.0
        if d0 * d1 <= 0.0 and abs(val) > abs(3.0 * d0):
            return 3.0 * d0
        return val

    m[0] = _end_slope(h[0], h[1], d[0], d[1])
    m[-1] = _end_slope(h[-1], h[-2], d[-1], d[-2])
    return m


def build_edge_bend_lut(points, steps=256):
    """Build a monotone PCHIP ``(steps, 2)`` cubic Hermite displacement LUT along ``t in [0, 1]``."""
    if not points:
        return None
    ctrl = [(0.0, 0.0, 0.0)]
    for pt in points:
        if len(pt) >= 3:
            t, dx, dy = float(pt[0]), float(pt[1]), float(pt[2])
            if 0.01 < t < 0.99 and math.isfinite(dx) and math.isfinite(dy):
                ctrl.append((t, dx, dy))
    if len(ctrl) == 1:
        return None
    ctrl.append((1.0, 0.0, 0.0))
    ctrl.sort(key=lambda item: item[0])
    clean = [ctrl[0]]
    for item in ctrl[1:]:
        if item[0] - clean[-1][0] > 1e-3:
            clean.append(item)
    if len(clean) < 3:
        return None

    ts = np.array([c[0] for c in clean], dtype=np.float64)
    vals = np.array([[c[1], c[2]] for c in clean], dtype=np.float64)
    n = len(clean)
    tangents = np.column_stack([_pchip_tangents_1d(ts, vals[:, 0]), _pchip_tangents_1d(ts, vals[:, 1])])

    grid = np.linspace(0.0, 1.0, int(steps), dtype=np.float64)
    idx = np.clip(np.searchsorted(ts, grid, side="right") - 1, 0, n - 2)
    t0 = ts[idx]
    dt = np.maximum(ts[idx + 1] - t0, 1e-6)
    s = np.clip((grid - t0) / dt, 0.0, 1.0)
    s2 = s * s
    s3 = s2 * s
    h00 = 2.0 * s3 - 3.0 * s2 + 1.0
    h10 = s3 - 2.0 * s2 + s
    h01 = -2.0 * s3 + 3.0 * s2
    h11 = s3 - s2
    p0, p1 = vals[idx], vals[idx + 1]
    m0, m1 = tangents[idx] * dt[:, None], tangents[idx + 1] * dt[:, None]
    out = h00[:, None] * p0 + h10[:, None] * m0 + h01[:, None] * p1 + h11[:, None] * m1
    return out.astype(np.float32)


def _eval_lut(lut, t_arr):
    steps = lut.shape[0]
    pos = np.clip(t_arr, 0.0, 1.0) * float(steps - 1)
    i0 = np.floor(pos).astype(np.int32)
    i1 = np.minimum(i0 + 1, steps - 1)
    frac = (pos - i0)[..., None].astype(np.float32)
    return lut[i0] * (1.0 - frac) + lut[i1] * frac


def _compile_bend_luts(edge_bends):
    if not edge_bends or not isinstance(edge_bends, dict):
        return None
    luts = {k: build_edge_bend_lut(edge_bends.get(k)) for k in _EDGE_NAMES}
    return luts if any(v is not None for v in luts.values()) else None


def _map_uv_prepared(u_grid, v_grid, ring, H, is_proj, bend_luts):
    u = np.asarray(u_grid, dtype=np.float32)
    v = np.asarray(v_grid, dtype=np.float32)
    if is_proj and H is not None:
        h00, h01, h02 = float(H[0, 0]), float(H[0, 1]), float(H[0, 2])
        h10, h11, h12 = float(H[1, 0]), float(H[1, 1]), float(H[1, 2])
        h20, h21, h22 = float(H[2, 0]), float(H[2, 1]), float(H[2, 2])
        inv_w = 1.0 / np.maximum(h20 * u + h21 * v + h22, np.float32(1e-6))
        sx = (h00 * u + h01 * v + h02) * inv_w
        sy = (h10 * u + h11 * v + h12) * inv_w
    else:
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = ((float(p[0]), float(p[1])) for p in ring)
        omu, omv = 1.0 - u, 1.0 - v
        sx = omu * omv * x0 + u * omv * x1 + u * v * x2 + omu * v * x3
        sy = omu * omv * y0 + u * omv * y1 + u * v * y2 + omu * v * y3

    if bend_luts:
        top_lut, bot_lut = bend_luts["top"], bend_luts["bottom"]
        left_lut, right_lut = bend_luts["left"], bend_luts["right"]
        if top_lut is not None:
            off = _eval_lut(top_lut, u)
            sx += (1.0 - v) * off[..., 0]
            sy += (1.0 - v) * off[..., 1]
        if bot_lut is not None:
            off = _eval_lut(bot_lut, u)
            sx += v * off[..., 0]
            sy += v * off[..., 1]
        if left_lut is not None:
            off = _eval_lut(left_lut, v)
            sx += (1.0 - u) * off[..., 0]
            sy += (1.0 - u) * off[..., 1]
        if right_lut is not None:
            off = _eval_lut(right_lut, v)
            sx += u * off[..., 0]
            sy += u * off[..., 1]
    return sx.astype(np.float32), sy.astype(np.float32)


def map_uv_to_photo(u_grid, v_grid, corners, edge_bends=None, *, preserve_rotation=False):
    """Map output normalized ``(u, v)`` grids -> photo normalized ``(sx, sy)`` grids via homography + Coons bends."""
    ring, remapped_bends = order_quad_with_bends(corners, edge_bends, preserve_rotation=preserve_rotation)
    H, is_proj = square_to_quad_homography(ring, preserve_rotation=True)
    bend_luts = _compile_bend_luts(remapped_bends)
    return _map_uv_prepared(u_grid, v_grid, ring, H, is_proj, bend_luts)


def build_mipmap_pyramid(rgba_lin):
    """Build power-of-two box-filtered mipmap pyramid in linear RGBA down to 1x1."""
    cur = np.asarray(rgba_lin, dtype=np.float32)
    levels = [cur]
    while cur.shape[0] > 1 or cur.shape[1] > 1:
        h, w = cur.shape[:2]
        nh, nw = max(1, h // 2), max(1, w // 2)
        h2, w2 = nh * 2, nw * 2
        if h2 > h:
            cur = np.concatenate([cur, cur[-1:, :, :]], axis=0)
        if w2 > w:
            cur = np.concatenate([cur, cur[:, -1:, :]], axis=1)
        cur = cur[:h2, :w2, :].reshape(nh, 2, nw, 2, 4).mean(axis=(1, 3)).astype(np.float32)
        levels.append(cur)
    return levels


def _sample_bilinear_1d(img, x_norm, y_norm, bottom_up=True):
    """Texel-center bilinear gather on arbitrary-length 1D coordinate vectors."""
    h, w = img.shape[:2]
    px = np.clip(x_norm * float(w) - 0.5, 0.0, float(max(w - 1, 0)))
    py_top = np.clip(y_norm * float(h) - 0.5, 0.0, float(max(h - 1, 0)))
    py = (float(max(h - 1, 0)) - py_top) if bottom_up else py_top
    x0 = np.floor(px).astype(np.int32)
    y0 = np.floor(py).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (px - x0)[:, None].astype(np.float32)
    fy = (py - y0)[:, None].astype(np.float32)
    omx = 1.0 - fx
    omy = 1.0 - fy
    return (
        img[y0, x0] * (omx * omy)
        + img[y0, x1] * (fx * omy)
        + img[y1, x0] * (omx * fy)
        + img[y1, x1] * (fx * fy)
    )


def _sample_trilinear_masked(levels, x_norm, y_norm, lod, bottom_up=True):
    """Sparse-masked trilinear gather: samples each mip level ONLY at the pixels that actually need it."""
    shape_2d = x_norm.shape
    x_flat = x_norm.ravel()
    y_flat = y_norm.ravel()
    max_lvl = len(levels) - 1
    lod_c = np.clip(lod.ravel(), 0.0, float(max_lvl))
    l0 = np.floor(lod_c).astype(np.int32)
    l1 = np.minimum(l0 + 1, max_lvl)
    frac = (lod_c - l0).astype(np.float32)

    out = np.zeros((x_flat.size, 4), dtype=np.float32)
    max_used = int(np.max(l1)) if l1.size else 0
    min_used = int(np.min(l0)) if l0.size else 0
    for lv in range(min_used, max_used + 1):
        m0 = l0 == lv
        if np.any(m0):
            s0 = _sample_bilinear_1d(levels[lv], x_flat[m0], y_flat[m0], bottom_up=bottom_up)
            out[m0] += s0 * (1.0 - frac[m0])[:, None]
        m1 = l1 == lv
        if np.any(m1):
            s1 = _sample_bilinear_1d(levels[lv], x_flat[m1], y_flat[m1], bottom_up=bottom_up)
            out[m1] += s1 * frac[m1][:, None]
    return out.reshape(shape_2d + (4,))


def warp_perspective_quad(
    rgba_srgb_or_lin,
    corners,
    *,
    edge_bends=None,
    resolution=1024,
    aspect_mode="AUTO",
    manual_aspect=1.0,
    max_taps=8,
    is_linear=False,
    bottom_up=True,
    preserve_rotation=False,
):
    """Extract and perspective-rectify a quad (+ optional curved edges) using stripe-tiled anisotropic mipmap sampling.

    Returns ``(warped_rgba, meta_dict)`` in the same color space & row order as the input.
    """
    rgba, src_is_lin = sanitize_rgba(rgba_srgb_or_lin, is_linear=is_linear)
    src_h, src_w = int(rgba.shape[0]), int(rgba.shape[1])
    ring, remapped_bends = order_quad_with_bends(corners, edge_bends, preserve_rotation=preserve_rotation)
    H, is_proj = square_to_quad_homography(ring, preserve_rotation=True)
    bend_luts = _compile_bend_luts(remapped_bends)

    amode = str(aspect_mode or "AUTO").upper()
    inferred_aspect = estimate_perspective_aspect(ring, src_w, src_h, preserve_rotation=True)
    if amode == "SQUARE":
        aspect = 1.0
    elif amode == "SOURCE":
        aspect = float(src_w) / float(max(src_h, 1))
    elif amode == "MANUAL":
        aspect = float(np.clip(float(manual_aspect or 1.0), 0.125, 8.0))
    else:
        aspect = inferred_aspect

    target_max = int(resolution) if int(resolution or 0) > 0 else max(src_w, src_h)
    target_max = max(32, min(4096, target_max))
    if aspect >= 1.0:
        out_w = target_max
        out_h = max(32, int(round(target_max / aspect)))
    else:
        out_h = target_max
        out_w = max(32, int(round(target_max * aspect)))

    lin = rgba.copy()
    if not src_is_lin:
        lin[..., :3] = srgb_to_linear(lin[..., :3])
    levels = build_mipmap_pyramid(lin)

    u_1d = (np.arange(out_w, dtype=np.float32) + 0.5) / float(out_w)
    v_1d_top = (np.arange(out_h, dtype=np.float32) + 0.5) / float(out_h)
    v_1d = v_1d_top[::-1] if bottom_up else v_1d_top
    du = 0.5 / float(out_w)
    dv = 0.5 / float(out_h)
    taps_cap = max(1, min(8, int(max_taps)))

    # Estimate global anisotropy cap on a cheap coarse probe grid so tap count is consistent across stripes.
    pu = np.linspace(0.05, 0.95, 24, dtype=np.float32)
    pv = np.linspace(0.05, 0.95, 24, dtype=np.float32)
    puu, pvv = np.meshgrid(pu, pv)
    psx, psy = _map_uv_prepared(puu, pvv, ring, H, is_proj, bend_luts)
    psx_u, psy_u = _map_uv_prepared(puu + du, pvv, ring, H, is_proj, bend_luts)
    psx_v, psy_v = _map_uv_prepared(puu, pvv + dv, ring, H, is_proj, bend_luts)
    pjx_u, pjy_u = (psx_u - psx) * (2.0 * src_w), (psy_u - psy) * (2.0 * src_h)
    pjx_v, pjy_v = (psx_v - psx) * (2.0 * src_w), (psy_v - psy) * (2.0 * src_h)
    pa = pjx_u * pjx_u + pjy_u * pjy_u
    pc = pjx_v * pjx_v + pjy_v * pjy_v
    pb = pjx_u * pjx_v + pjy_u * pjy_v
    pdisc = np.sqrt(np.maximum(0.0, (pa - pc) ** 2 + 4.0 * pb * pb))
    pl_maj = np.sqrt(np.maximum(0.5 * (pa + pc + pdisc), 1e-6))
    pl_min = np.sqrt(np.maximum(0.5 * (pa + pc - pdisc), 1e-6))
    aniso = float(np.percentile(pl_maj / np.maximum(pl_min, 1e-4), 95))
    n_taps = max(1, min(taps_cap, int(math.ceil(aniso))))
    offsets = np.linspace(-0.5, 0.5, n_taps, dtype=np.float32) if n_taps > 1 else None

    # Process in bounded row stripes to keep peak RAM < 100 MB even at 4K!
    out_lin = np.empty((out_h, out_w, 4), dtype=np.float32)
    stripe_h = 256
    inv_w = 1.0 / float(max(src_w, 1))
    inv_h = 1.0 / float(max(src_h, 1))
    for y0 in range(0, out_h, stripe_h):
        y1 = min(out_h, y0 + stripe_h)
        uu, vv = np.meshgrid(u_1d, v_1d[y0:y1])
        sx, sy = _map_uv_prepared(uu, vv, ring, H, is_proj, bend_luts)
        sx_u, sy_u = _map_uv_prepared(uu + du, vv, ring, H, is_proj, bend_luts)
        sx_v, sy_v = _map_uv_prepared(uu, vv + dv, ring, H, is_proj, bend_luts)
        jx_u = (sx_u - sx) * (2.0 * src_w)
        jy_u = (sy_u - sy) * (2.0 * src_h)
        jx_v = (sx_v - sx) * (2.0 * src_w)
        jy_v = (sy_v - sy) * (2.0 * src_h)

        a_t = jx_u * jx_u + jy_u * jy_u
        c_t = jx_v * jx_v + jy_v * jy_v
        b_t = jx_u * jx_v + jy_u * jy_v
        disc = np.sqrt(np.maximum(0.0, (a_t - c_t) ** 2 + 4.0 * b_t * b_t))
        l_maj = np.sqrt(np.maximum(0.5 * (a_t + c_t + disc), 1e-6))
        l_min = np.sqrt(np.maximum(0.5 * (a_t + c_t - disc), 1e-6))

        if n_taps <= 1:
            lod = np.log2(np.maximum(1.0, l_maj)).astype(np.float32)
            out_lin[y0:y1] = _sample_trilinear_masked(levels, sx, sy, lod, bottom_up=bottom_up)
        else:
            # Exact leading eigenvector of J^T J pushed forward through J into source coords
            theta = 0.5 * np.arctan2(2.0 * b_t, a_t - c_t)
            cu = np.cos(theta)
            cv = np.sin(theta)
            mx = (jx_u * cu + jx_v * cv) * inv_w
            my = (jy_u * cu + jy_v * cv) * inv_h
            lod = np.log2(np.maximum(1.0, np.maximum(l_min, l_maj / float(n_taps)))).astype(np.float32)
            acc = np.zeros((y1 - y0, out_w, 4), dtype=np.float32)
            for t in offsets:
                acc += _sample_trilinear_masked(levels, sx + mx * t, sy + my * t, lod, bottom_up=bottom_up)
            out_lin[y0:y1] = acc * (1.0 / float(n_taps))

    out = np.clip(out_lin, 0.0, 1.0).astype(np.float32)
    if not src_is_lin:
        out[..., :3] = linear_to_srgb(out[..., :3])

    meta = {
        "width": out_w,
        "height": out_h,
        "inferred_aspect": round(inferred_aspect, 4),
        "used_aspect": round(float(out_w) / float(out_h), 4),
        "aspect_mode": amode,
        "projective": bool(is_proj),
        "anisotropic_taps": n_taps,
        "has_edge_bends": bool(bend_luts is not None),
        "ordered_corners": [[round(float(x), 5), round(float(y), 5)] for x, y in ring],
    }
    return out, meta
