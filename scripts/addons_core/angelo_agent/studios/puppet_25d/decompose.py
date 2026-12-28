# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy anime starter portrait synthesis & border-flood single-image 2.5D semantic decomposition."""

from __future__ import annotations

from collections import deque

import numpy as np

from .layers_math import (
    LAYER_SPEC_BY_ROLE,
    dilate_rgb_into_transparent,
    inpaint_rgba_region,
)


def _paint_ellipse(canvas: np.ndarray, cx: float, cy: float, rx: float, ry: float, rgba: tuple, aa: float = 1.5):
    h, w, _ = canvas.shape
    yy, xx = np.ogrid[:h, :w]
    d = np.sqrt(((xx - cx) / max(rx, 1e-4)) ** 2 + ((yy - cy) / max(ry, 1e-4)) ** 2)
    edge = max(aa / max(min(rx, ry), 1.0), 1e-3)
    cov = np.clip((1.0 - d) / edge + 0.5, 0.0, 1.0).astype(np.float32)
    _blend_mask(canvas, cov, rgba)


def _blend_mask(canvas: np.ndarray, mask: np.ndarray, rgba: tuple):
    sa = (mask * float(rgba[3]))[..., None]
    if float(sa.max()) <= 1e-6:
        return
    src = np.array(rgba[:3], dtype=np.float32).reshape((1, 1, 3))
    da = canvas[..., 3:4]
    oa = sa + da * (1.0 - sa)
    safe = np.where(oa > 1e-6, oa, 1.0)
    canvas[..., :3] = np.where(oa > 1e-6, (src * sa + canvas[..., :3] * da * (1.0 - sa)) / safe, 0.0)
    canvas[..., 3:4] = oa


def _key_border_connected_background(arr: np.ndarray, tol: float = 24.0) -> np.ndarray:
    """Key out uniform background ONLY where connected to image borders (preserves white eyes/shirts inside)."""
    h, w, _ = arr.shape
    border_px = np.concatenate([arr[0, :, :3], arr[-1, :, :3], arr[:, 0, :3], arr[:, -1, :3]], axis=0).astype(np.float32)
    bg_col = np.median(border_px, axis=0)
    dist = np.linalg.norm(arr[..., :3].astype(np.float32) - bg_col[None, None, :], axis=2)
    cand = dist <= tol

    # Downsample BFS mask for fast, exact border-connected propagation even at 2048x2048
    step = max(1, max(h, w) // 256)
    small = cand[::step, ::step]
    sh, sw = small.shape
    visited = np.zeros((sh, sw), dtype=bool)
    q = deque()
    for x in range(sw):
        if small[0, x]:
            visited[0, x] = True
            q.append((0, x))
        if small[sh - 1, x] and not visited[sh - 1, x]:
            visited[sh - 1, x] = True
            q.append((sh - 1, x))
    for y in range(sh):
        if small[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            q.append((y, 0))
        if small[y, sw - 1] and not visited[y, sw - 1]:
            visited[y, sw - 1] = True
            q.append((y, sw - 1))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < sh and 0 <= nx < sw and not visited[ny, nx] and small[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    bg_full = np.repeat(np.repeat(visited, step, axis=0), step, axis=1)[:h, :w]
    bg_mask = bg_full & (dist <= tol * 1.25)
    soft_fg = np.where(bg_mask, np.clip((dist - tol * 0.55) / max(tol * 0.70, 1.0), 0.0, 1.0), 1.0)
    out = arr.copy()
    out[..., 3] = np.clip(np.round(out[..., 3].astype(np.float32) * soft_fg), 0, 255).astype(np.uint8)
    return out


def synthesize_anime_preset_layers(preset: str = "ANIME_PORTRAIT", resolution: int = 512) -> dict:
    """Synthesize clean, anti-aliased starter anime RGBA layers (zero external assets required)."""
    res = max(128, min(2048, int(resolution)))
    p = str(preset or "ANIME_PORTRAIT").upper()
    chibi = p == "CHIBI_PUPPET"
    head_only = p == "HYBRID_HEAD_ONLY"
    w = h = res
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    nx = (xx / w) * 2.0 - 1.0
    ny = (yy / h) * 2.0 - 1.0

    hair_main = (0.28, 0.68, 0.78, 1.0)
    hair_dark = (0.16, 0.45, 0.56, 1.0)
    hair_hi = (0.58, 0.88, 0.94, 0.85)
    skin = (0.99, 0.88, 0.82, 1.0)
    skin_shade = (0.93, 0.76, 0.70, 0.65)
    blush = (0.98, 0.60, 0.64, 0.42)
    iris_col = (0.26, 0.24, 0.42, 1.0)
    iris_glow = (0.52, 0.78, 0.92, 0.85)
    line_col = (0.20, 0.16, 0.22, 1.0)

    head_cy = -0.04 if head_only else (-0.16 if not chibi else -0.10)
    head_rx = 0.40 if head_only else (0.34 if chibi else 0.28)
    head_ry = 0.42 if head_only else (0.34 if chibi else 0.30)

    def _new():
        return np.zeros((h, w, 4), dtype=np.float32)

    def _ell(canvas: np.ndarray, ncx: float, ncy: float, nrx: float, nry: float, rgba: tuple, aa: float = 1.6):
        _paint_ellipse(
            canvas, (ncx * 0.5 + 0.5) * w, (ncy * 0.5 + 0.5) * h, nrx * 0.5 * w, nry * 0.5 * h, rgba, aa=aa,
        )

    out_layers = []

    bh = _new()
    _ell(bh, 0.0, head_cy + head_ry * 0.14, head_rx * 1.44, head_ry * 1.46, hair_dark)
    _ell(bh, 0.0, head_cy + head_ry * 0.04, head_rx * 1.32, head_ry * 1.24, hair_main)
    out_layers.append(("back_hair", bh))

    if not head_only:
        bd = _new()
        body_top = head_cy + head_ry * 1.18 + (0.02 if chibi else 0.06)
        torso_mask = np.clip((1.0 - ((nx / (0.38 if not chibi else 0.30)) ** 2 + ((ny - (body_top + 0.44)) / 0.52) ** 2)) * 28.0, 0.0, 1.0)
        torso_mask *= np.clip((ny - body_top) * 44.0, 0.0, 1.0)
        _blend_mask(bd, torso_mask, (0.28, 0.30, 0.38, 1.0))
        collar = np.clip((1.0 - (np.abs(nx) / 0.18 + np.abs(ny - (body_top + 0.06)) / 0.12)) * 32.0, 0.0, 1.0)
        collar *= np.clip((ny - body_top) * 44.0, 0.0, 1.0)
        _blend_mask(bd, collar, (0.97, 0.98, 1.0, 1.0))
        _ell(bd, -0.075, body_top + 0.14, 0.072, 0.044, (0.95, 0.48, 0.60, 1.0))
        _ell(bd, 0.075, body_top + 0.14, 0.072, 0.044, (0.95, 0.48, 0.60, 1.0))
        _ell(bd, 0.0, body_top + 0.14, 0.032, 0.032, (0.86, 0.34, 0.48, 1.0))
        out_layers.append(("body", bd))

    nk = _new()
    neck_cy = head_cy + head_ry * 1.04
    _ell(nk, 0.0, neck_cy, head_rx * 0.25, head_ry * 0.42, skin)
    _ell(nk, 0.0, neck_cy - head_ry * 0.10, head_rx * 0.24, head_ry * 0.20, skin_shade)
    out_layers.append(("neck", nk))

    er = _new()
    for sx in (-1.0, 1.0):
        _ell(er, sx * head_rx * 0.96, head_cy + head_ry * 0.12, head_rx * 0.15, head_ry * 0.22, skin)
    out_layers.append(("ears", er))

    hd = _new()
    jaw_taper = np.where(ny > head_cy, 1.0 - 0.32 * np.clip((ny - head_cy) / head_ry, 0.0, 1.0) ** 1.35, 1.0)
    d_head = np.sqrt((nx / np.maximum(head_rx * jaw_taper, 1e-4)) ** 2 + ((ny - head_cy) / head_ry) ** 2)
    face_m = np.clip((1.0 - d_head) * 38.0, 0.0, 1.0)
    _blend_mask(hd, face_m, skin)
    for sx in (-1.0, 1.0):
        _ell(hd, sx * head_rx * 0.48, head_cy + head_ry * 0.34, head_rx * 0.18, head_ry * 0.09, blush)
    out_layers.append(("head_base", hd))

    eye_y = head_cy + head_ry * 0.12
    eye_dx = head_rx * 0.42
    eye_rx = head_rx * (0.24 if chibi else 0.21)
    eye_ry = head_ry * (0.23 if chibi else 0.18)
    for tag, sx in (("L", 1.0), ("R", -1.0)):
        ecx = sx * eye_dx
        sc = _new()
        _ell(sc, ecx, eye_y, eye_rx, eye_ry * 0.86, (0.99, 0.99, 1.0, 1.0))
        out_layers.append((f"eye_sclera_{tag}", sc))

        ir = _new()
        _ell(ir, ecx, eye_y + eye_ry * 0.04, eye_rx * 0.66, eye_ry * 0.82, iris_col)
        _ell(ir, ecx, eye_y + eye_ry * 0.22, eye_rx * 0.46, eye_ry * 0.36, iris_glow)
        _ell(ir, ecx, eye_y + eye_ry * 0.02, eye_rx * 0.24, eye_ry * 0.28, (0.12, 0.10, 0.24, 0.95))
        _ell(ir, ecx - eye_rx * 0.24, eye_y - eye_ry * 0.24, eye_rx * 0.20, eye_ry * 0.22, (1.0, 1.0, 1.0, 0.98))
        _ell(ir, ecx + eye_rx * 0.22, eye_y + eye_ry * 0.26, eye_rx * 0.10, eye_ry * 0.11, (1.0, 1.0, 1.0, 0.85))
        out_layers.append((f"eye_iris_{tag}", ir))

        ld = _new()
        _ell(ld, ecx, eye_y - eye_ry * 0.74, eye_rx * 1.12, eye_ry * 0.20, line_col)
        out_layers.append((f"eye_lid_{tag}", ld))

        br = _new()
        _ell(br, ecx, eye_y - eye_ry * 1.38, eye_rx * 0.85, eye_ry * 0.10, hair_dark)
        out_layers.append((f"brow_{tag}", br))

    ns = _new()
    _ell(ns, 0.0, head_cy + head_ry * 0.38, head_rx * 0.032, head_ry * 0.042, skin_shade)
    out_layers.append(("nose", ns))

    mt = _new()
    _ell(mt, 0.0, head_cy + head_ry * 0.62, head_rx * 0.16, head_ry * 0.062, (0.88, 0.42, 0.48, 1.0))
    out_layers.append(("mouth", mt))

    for tag, sx in (("L", 1.0), ("R", -1.0)):
        sh = _new()
        _ell(sh, sx * head_rx * 1.02, head_cy + head_ry * 0.34, head_rx * 0.26, head_ry * 0.94, hair_main)
        _ell(sh, sx * head_rx * 0.96, head_cy + head_ry * 0.08, head_rx * 0.11, head_ry * 0.14, hair_hi)
        out_layers.append((f"side_hair_{tag}", sh))

    bg = _new()
    _ell(bg, 0.0, head_cy - head_ry * 0.82, head_rx * 1.16, head_ry * 0.46, hair_main)
    for off, y_off, rx_m, ry_m in (
        (-0.74, -0.46, 0.24, 0.32), (-0.36, -0.52, 0.22, 0.28),
        (0.00, -0.56, 0.20, 0.26), (0.36, -0.52, 0.22, 0.28), (0.74, -0.46, 0.24, 0.32),
    ):
        _ell(bg, off * head_rx, head_cy + y_off * head_ry, head_rx * rx_m, head_ry * ry_m, hair_main)
    _ell(bg, 0.0, head_cy - head_ry * 0.72, head_rx * 0.76, head_ry * 0.11, hair_hi)
    out_layers.append(("bangs", bg))

    result = []
    for role, flt in out_layers:
        u8 = dilate_rgb_into_transparent(np.clip(np.round(flt * 255.0), 0, 255).astype(np.uint8), iterations=3)
        spec = LAYER_SPEC_BY_ROLE[role]
        result.append({
            "name": role, "role": role, "z_index": spec[1], "parallax": spec[2],
            "curvature_mult": spec[3], "parent_bone": spec[4], "clip_to": spec[5],
            "opacity": 1.0, "visible": True, "rgba_u8": u8,
        })
    return {"width": w, "height": h, "layers": result, "warnings": []}


def decompose_portrait_rgba(rgba_u8: np.ndarray, *, head_only: bool = False) -> dict:
    """Decompose a single portrait RGBA image into aligned 2.5D layers with border-safe keying & full feature inpainting."""
    arr = np.ascontiguousarray(rgba_u8, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError(f"Expected (H, W, 4) uint8 RGBA image, got {arr.shape}")
    h, w, _ = arr.shape
    warnings = [
        "Heuristic single-image decomposition uses front-facing portrait regions; for production rigging, refine in a layered .psd."
    ]
    border_alpha = np.concatenate([arr[0, :, 3], arr[-1, :, 3], arr[:, 0, 3], arr[:, -1, 3]])
    if float((border_alpha > 240).mean()) > 0.90:
        arr = _key_border_connected_background(arr, tol=24.0)
        warnings.append("Opaque border detected: keyed border-connected background while preserving interior highlights.")

    alpha = arr[..., 3]
    ys, xs = np.nonzero(alpha > 16)
    if len(ys) < 16:
        raise ValueError("Source image has too few foreground pixels to decompose")
    y0, y1 = int(ys.min()), int(ys.max())
    x0, x1 = int(xs.min()), int(xs.max())
    bw, bh = max(16.0, float(x1 - x0)), max(16.0, float(y1 - y0))
    cx = 0.5 * (x0 + x1)
    head_cy = y0 + bh * (0.48 if head_only else 0.34)
    head_rx = bw * (0.36 if head_only else 0.28)
    head_ry = bh * (0.40 if head_only else 0.26)

    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    dx = (xx - cx) / max(head_rx, 1.0)
    dy = (yy - head_cy) / max(head_ry, 1.0)
    r_head = np.sqrt(dx * dx + dy * dy)

    def _cut(mask_f: np.ndarray) -> np.ndarray:
        out = arr.copy()
        out[..., 3] = np.clip(np.round(arr[..., 3].astype(np.float32) * np.clip(mask_f, 0.0, 1.0)), 0, 255).astype(np.uint8)
        return dilate_rgb_into_transparent(out, iterations=3)

    bangs_m = np.clip((1.0 - r_head / 1.15) * 6.0, 0.0, 1.0) * np.clip((-0.18 - dy) * 8.0, 0.0, 1.0)
    side_l_m = np.clip((dx - 0.62) * 6.0, 0.0, 1.0) * np.clip((1.65 - dx) * 4.0, 0.0, 1.0) * np.clip((1.35 - np.abs(dy - 0.2)) * 4.0, 0.0, 1.0)
    side_r_m = np.clip((-dx - 0.62) * 6.0, 0.0, 1.0) * np.clip((1.65 + dx) * 4.0, 0.0, 1.0) * np.clip((1.35 - np.abs(dy - 0.2)) * 4.0, 0.0, 1.0)
    face_m = np.clip((1.0 - r_head) * 8.0, 0.0, 1.0)
    eye_l_m = np.clip((1.0 - np.sqrt(((dx - 0.38) / 0.24) ** 2 + ((dy - 0.08) / 0.20) ** 2)) * 8.0, 0.0, 1.0)
    eye_r_m = np.clip((1.0 - np.sqrt(((dx + 0.38) / 0.24) ** 2 + ((dy - 0.08) / 0.20) ** 2)) * 8.0, 0.0, 1.0)
    mouth_m = np.clip((1.0 - np.sqrt((dx / 0.26) ** 2 + ((dy - 0.58) / 0.16) ** 2)) * 8.0, 0.0, 1.0)
    neck_m = np.clip((1.0 - (dx / 0.36) ** 2) * 6.0, 0.0, 1.0) * np.clip((dy - 0.78) * 6.0, 0.0, 1.0) * np.clip((1.55 - dy) * 5.0, 0.0, 1.0)
    body_m = np.zeros((h, w), dtype=np.float32) if head_only else np.clip((dy - 1.12) * 5.0, 0.0, 1.0)
    back_hair_m = np.clip((r_head - 0.78) * 4.0, 0.0, 1.0) * np.clip((1.45 - dy) * 3.0, 0.0, 1.0) * (1.0 - body_m)

    # Inpaint head_base behind bangs, eyes, AND mouth so blinking/gaze/smile never reveals doubled painted features!
    face_support = (face_m > 0.35) & (alpha > 20)
    inpaint_holes = ((bangs_m > 0.30) | (eye_l_m > 0.25) | (eye_r_m > 0.25) | (mouth_m > 0.25)) & face_support
    head_rgba = _cut(face_m)
    head_rgba = inpaint_rgba_region(head_rgba, inpaint_holes, iterations=20, support_mask=face_support)
    head_rgba = dilate_rgb_into_transparent(head_rgba, iterations=3)

    neck_support = (neck_m > 0.25) & (alpha > 16)
    neck_rgba = _cut(neck_m)
    neck_rgba = inpaint_rgba_region(
        neck_rgba, (dy > 0.76) & (dy < 1.02) & (np.abs(dx) < 0.22), iterations=12, support_mask=neck_support,
    )

    # Synthesize sclera backing ellipses behind cut eyes so eye gaze/blink reveals clean sclera, not empty skin
    sclera_l = np.zeros((h, w, 4), dtype=np.uint8)
    sclera_l[..., :3] = 250
    sclera_l[..., 3] = np.clip(np.round(eye_l_m * (alpha > 16) * 255.0), 0, 255).astype(np.uint8)
    sclera_r = np.zeros((h, w, 4), dtype=np.uint8)
    sclera_r[..., :3] = 250
    sclera_r[..., 3] = np.clip(np.round(eye_r_m * (alpha > 16) * 255.0), 0, 255).astype(np.uint8)

    raw_layers = [("back_hair", _cut(back_hair_m))]
    if not head_only:
        raw_layers.append(("body", _cut(body_m)))
    raw_layers.extend([
        ("neck", neck_rgba),
        ("head_base", head_rgba),
        ("eye_sclera_L", dilate_rgb_into_transparent(sclera_l, 2)),
        ("eye_sclera_R", dilate_rgb_into_transparent(sclera_r, 2)),
        ("eye_iris_L", _cut(eye_l_m)),
        ("eye_iris_R", _cut(eye_r_m)),
        ("mouth", _cut(mouth_m)),
        ("side_hair_L", _cut(side_l_m)),
        ("side_hair_R", _cut(side_r_m)),
        ("bangs", _cut(bangs_m)),
    ])

    layers = []
    for role, lyr_rgba in raw_layers:
        if int((lyr_rgba[..., 3] > 8).sum()) < 8:
            continue
        spec = LAYER_SPEC_BY_ROLE[role]
        layers.append({
            "name": role, "role": role, "z_index": spec[1], "parallax": spec[2],
            "curvature_mult": spec[3], "parent_bone": spec[4], "clip_to": spec[5],
            "opacity": 1.0, "visible": True, "rgba_u8": lyr_rgba,
        })
    if not layers:
        layers.append({
            "name": "head_base", "role": "head_base", "z_index": 0, "parallax": 0.14,
            "curvature_mult": 1.0, "parent_bone": "Head", "clip_to": None,
            "opacity": 1.0, "visible": True, "rgba_u8": dilate_rgb_into_transparent(arr, 3),
        })
    return {"width": w, "height": h, "layers": layers, "confidence": 0.65, "warnings": warnings}
