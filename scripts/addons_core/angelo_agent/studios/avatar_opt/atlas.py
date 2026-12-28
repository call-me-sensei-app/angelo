# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy non-rotating Shelf Atlas Packer + Material Alpha-Class Partitioner (never breaks tangent normals)."""

from __future__ import annotations

import math
import numpy as np


def pack_rects_no_rotation(items, atlas_size=2048, padding_px=4):
    """Pack ``[{"id": str, "w": int, "h": int}, ...]`` into ``atlas_size x atlas_size`` with ZERO rotation.

    Returns ``(placements, utilization)`` where each placement has pixel & normalized UV rect ``(u0, v0, u1, v1)``.
    Automatically scales down proportionally if total area exceeds ``atlas_size^2``.
    """
    if not items:
        return [], 0.0
    S = max(64, int(atlas_size))
    pad = max(0, int(padding_px))

    def _try_shelf(scale_factor):
        ordered = sorted(items, key=lambda it: max(1, int(round(it["h"] * scale_factor))), reverse=True)
        cx, cy, row_h = pad, pad, 0
        placed = []
        for it in ordered:
            rw = max(16, int(round(it["w"] * scale_factor)))
            rh = max(16, int(round(it["h"] * scale_factor)))
            if cx + rw + pad > S:
                cx = pad
                cy += row_h + pad
                row_h = 0
            if cy + rh + pad > S or cx + rw + pad > S:
                return None
            placed.append({
                "id": it["id"],
                "x": cx, "y": cy, "w": rw, "h": rh,
                "u0": float(cx) / float(S),
                "v0": float(cy) / float(S),
                "u1": float(cx + rw) / float(S),
                "v1": float(cy + rh) / float(S),
                "rotated": False,
            })
            cx += rw + pad
            row_h = max(row_h, rh)
        return placed

    scale = 1.0
    placements = _try_shelf(scale)
    for _ in range(12):
        if placements is not None:
            break
        scale *= 0.8
        placements = _try_shelf(scale)
    if placements is None:
        # Uniform grid fallback guaranteeing placement
        n = len(items)
        cols = int(math.ceil(math.sqrt(n)))
        rows = int(math.ceil(n / float(cols)))
        cw = max(8, (S - (cols + 1) * pad) // cols)
        ch = max(8, (S - (rows + 1) * pad) // rows)
        placements = []
        for idx, it in enumerate(items):
            r, c = divmod(idx, cols)
            x, y = pad + c * (cw + pad), pad + r * (ch + pad)
            placements.append({
                "id": it["id"],
                "x": x, "y": y, "w": cw, "h": ch,
                "u0": float(x) / float(S),
                "v0": float(y) / float(S),
                "u1": float(x + cw) / float(S),
                "v1": float(y + ch) / float(S),
                "rotated": False,
            })

    used_px = sum(p["w"] * p["h"] for p in placements)
    util = round(min(1.0, float(used_px) / float(S * S)), 4)
    return placements, util


def composite_atlas_canvas(placements, tile_arrays_by_id, atlas_size=2048, default_rgba=(0.5, 0.5, 0.5, 1.0)):
    """Composite per-material float32 ``(H, W, 4)`` arrays into one ``(atlas_size, atlas_size, 4)`` canvas."""
    S = max(64, int(atlas_size))
    canvas = np.empty((S, S, 4), dtype=np.float32)
    canvas[..., 0] = float(default_rgba[0])
    canvas[..., 1] = float(default_rgba[1])
    canvas[..., 2] = float(default_rgba[2])
    canvas[..., 3] = float(default_rgba[3])
    for pl in placements:
        src = tile_arrays_by_id.get(pl["id"])
        rw, rh = int(pl["w"]), int(pl["h"])
        x0, y0 = int(pl["x"]), int(pl["y"])
        if src is None:
            continue
        arr = np.asarray(src, dtype=np.float32)
        if arr.ndim == 1 and len(arr) >= 3:
            canvas[y0:y0 + rh, x0:x0 + rw, :3] = arr[:3]
            canvas[y0:y0 + rh, x0:x0 + rw, 3] = arr[3] if len(arr) > 3 else 1.0
            continue
        sh, sw = arr.shape[:2]
        ys = np.clip((np.linspace(0, sh - 1, rh)).astype(np.int32), 0, sh - 1)
        xs = np.clip((np.linspace(0, sw - 1, rw)).astype(np.int32), 0, sw - 1)
        resized = arr[ys[:, None], xs[None, :]]
        if resized.shape[2] == 3:
            canvas[y0:y0 + rh, x0:x0 + rw, :3] = resized
            canvas[y0:y0 + rh, x0:x0 + rw, 3] = 1.0
        else:
            canvas[y0:y0 + rh, x0:x0 + rw] = resized[..., :4]
    return canvas
