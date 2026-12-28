# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy MaxRects BSSF PBR Atlas packer, 90-deg tangent-space Normal rotation & edge-extruded compositor."""

import math
import numpy as np

from ...image_to_pbr_filters import upsample_2d


def _maxrects_try_pack(items, bin_w, bin_h, padding=8, allow_rotate=True):
    """Pack ``[{"id", "w", "h"}]`` into ``(bin_w, bin_h)`` via MaxRects BSSF with ``2*pad`` interior gutter."""
    pad = max(0, int(padding))
    gap = 2 * pad  # Full `pad` extrusion per tile on BOTH sides -> zero neighbor gutter overwrite!
    bw, bh = int(bin_w), int(bin_h)
    if bw <= 2 * pad or bh <= 2 * pad:
        return None
    free = [(pad, pad, bw - 2 * pad, bh - 2 * pad)]
    ordered = sorted(items, key=lambda it: (max(it["w"], it["h"]), it["w"] * it["h"]), reverse=True)
    placed = []

    for it in ordered:
        rw, rh = max(1, int(it["w"])), max(1, int(it["h"]))
        best = None
        for fx, fy, fw, fh in free:
            if rw <= fw and rh <= fh:
                rem_w, rem_h = fw - rw, fh - rh
                cand = (min(rem_w, rem_h), max(rem_w, rem_h), fx, fy, rw, rh, False)
                if best is None or cand < best:
                    best = cand
            if allow_rotate and rw != rh and rh <= fw and rw <= fh:
                rem_w, rem_h = fw - rh, fh - rw
                cand = (min(rem_w, rem_h), max(rem_w, rem_h), fx, fy, rh, rw, True)
                if best is None or cand < best:
                    best = cand
        if best is None:
            return None
        _, _, px, py, pw, ph, rot = best
        placed.append({
            "id": it["id"],
            "x": px, "y": py, "w": pw, "h": ph,
            "src_w": rw, "src_h": rh,
            "rotated": bool(rot),
        })

        # Reserve 2*pad around every placed tile so adjacent tiles' pad-pixel extrusions meet without overlap
        ox0, oy0 = max(0, px - gap), max(0, py - gap)
        ox1, oy1 = px + pw + gap, py + ph + gap
        new_free = []
        for fx, fy, fw, fh in free:
            fx1, fy1 = fx + fw, fy + fh
            if ox0 >= fx1 or ox1 <= fx or oy0 >= fy1 or oy1 <= fy:
                new_free.append((fx, fy, fw, fh))
                continue
            if ox0 > fx:
                new_free.append((fx, fy, ox0 - fx, fh))
            if ox1 < fx1:
                new_free.append((ox1, fy, fx1 - ox1, fh))
            if oy0 > fy:
                new_free.append((fx, fy, fw, oy0 - fy))
            if oy1 < fy1:
                new_free.append((fx, oy1, fw, fy1 - oy1))

        pruned = []
        for i, a in enumerate(new_free):
            ax0, ay0, aw, ah = a
            if aw <= 0 or ah <= 0:
                continue
            ax1, ay1 = ax0 + aw, ay0 + ah
            contained = False
            for j, b in enumerate(new_free):
                if i == j:
                    continue
                bx0, by0, bw2, bh2 = b
                if ax0 >= bx0 and ay0 >= by0 and ax1 <= bx0 + bw2 and ay1 <= by0 + bh2:
                    contained = True
                    break
            if not contained:
                pruned.append(a)
        free = pruned

    return placed


def pack_maxrects_bssf(items, *, max_size=2048, power_of_two=True, padding=8, allow_rotate=True):
    """Pack named texture rectangles into an optimal PBR Atlas layout with normalized UV rects & 2*pad gutters."""
    if not items:
        return {"width": 0, "height": 0, "utilization": 0.0, "padding": int(padding), "scale": 1.0, "placements": []}

    cap = max(64, min(8192, int(max_size)))
    pad = max(0, min(64, int(padding)))
    base_items = [{"id": str(it["id"]), "w": max(8, int(it["w"])), "h": max(8, int(it["h"]))} for it in items]

    def _search_for_scale(sc):
        scaled = [
            {"id": it["id"], "w": max(8, int(round(it["w"] * sc))), "h": max(8, int(round(it["h"] * sc)))}
            for it in base_items
        ]
        if power_of_two:
            pows = []
            v = 64
            while v <= cap:
                pows.append(v)
                v *= 2
            if not pows:
                pows = [cap]
            candidates = [(bw, bh) for bw in pows for bh in pows if max(bw, bh) <= 4 * min(bw, bh)]
        else:
            tot_area = sum((it["w"] + 2 * pad) * (it["h"] + 2 * pad) for it in scaled)
            side = max(64, int(math.ceil(math.sqrt(max(tot_area, 1)))))
            candidates = []
            for mult in (0.75, 0.9, 1.0, 1.15, 1.35, 1.6, 2.0):
                bw = min(cap, max(64, int(math.ceil((side * mult) / 16.0)) * 16))
                bh = min(cap, max(64, int(math.ceil((tot_area / float(max(bw, 1)) * 1.15) / 16.0)) * 16))
                candidates.append((bw, bh))
                candidates.append((bh, bw))
            candidates.append((cap, cap))

        best_plan = None
        best_cost = 1e30
        for bw, bh in sorted(set(candidates), key=lambda wh: wh[0] * wh[1]):
            cost = float(bw * bh) * (1.0 + 0.15 * abs(math.log2(float(bw) / float(bh))))
            if cost >= best_cost:
                continue
            placed = _maxrects_try_pack(scaled, bw, bh, padding=pad, allow_rotate=allow_rotate)
            if placed is not None:
                best_cost = cost
                best_plan = (bw, bh, placed)
        return best_plan

    scale = 1.0
    found = None
    for _ in range(14):
        found = _search_for_scale(scale)
        if found is not None:
            break
        scale *= 0.8
    if found is None:
        n = len(base_items)
        cols = int(math.ceil(math.sqrt(n)))
        rows = int(math.ceil(n / float(cols)))
        # Clamp pad on tiny cap so every tile still has >= 8px plus full 2*pad interior spacing
        eff_pad = min(pad, max(0, (cap - cols * 8) // max(2 * cols, 1)), max(0, (cap - rows * 8) // max(2 * rows, 1)))
        cw = max(8, (cap - 2 * cols * eff_pad) // cols)
        ch = max(8, (cap - 2 * rows * eff_pad) // rows)
        pad = eff_pad
        placed = []
        for idx, it in enumerate(base_items):
            r, c = divmod(idx, cols)
            placed.append({
                "id": it["id"],
                "x": pad + c * (cw + 2 * pad), "y": pad + r * (ch + 2 * pad),
                "w": cw, "h": ch, "src_w": it["w"], "src_h": it["h"], "rotated": False,
            })
        found = (cap, cap, placed)

    aw, ah, placed = found
    used = sum(p["w"] * p["h"] for p in placed)
    out_placements = []
    for p in placed:
        out_placements.append({
            "id": p["id"],
            "x": int(p["x"]), "y": int(p["y"]),
            "y_top": int(ah - (p["y"] + p["h"])),
            "w": int(p["w"]), "h": int(p["h"]),
            "u0": round(float(p["x"]) / float(aw), 6),
            "v0": round(float(p["y"]) / float(ah), 6),
            "u1": round(float(p["x"] + p["w"]) / float(aw), 6),
            "v1": round(float(p["y"] + p["h"]) / float(ah), 6),
            "rotated": bool(p["rotated"]),
        })

    return {
        "width": int(aw),
        "height": int(ah),
        "origin": "bottom_left",
        "padding": int(pad),
        "power_of_two": bool(power_of_two),
        "scale": round(float(scale), 4),
        "utilization": round(min(1.0, float(used) / float(max(aw * ah, 1))), 4),
        "placements": out_placements,
    }


def convert_normal_format(normal_hw3, src_format="OPENGL", dst_format="OPENGL"):
    """Flip tangent-space normal map green channel when converting between OpenGL (+Y) and DirectX (-Y)."""
    arr = np.asarray(normal_hw3, dtype=np.float32)
    s = "DIRECTX" if str(src_format or "OPENGL").upper() == "DIRECTX" else "OPENGL"
    d = "DIRECTX" if str(dst_format or "OPENGL").upper() == "DIRECTX" else "OPENGL"
    if s == d:
        return arr
    out = arr.copy()
    out[..., 1] = np.clip(1.0 - out[..., 1], 0.0, 1.0)
    return out


def rotate_normal_map_cw90(normal_hw3, normal_format="OPENGL", bottom_up=True):
    """Rotate a tangent-space normal map 90 deg clockwise in image space AND rotate its ``(Nx, Ny)`` vector."""
    arr = np.asarray(normal_hw3, dtype=np.float32)
    k_rot = 1 if bottom_up else 3
    rot = np.rot90(arr, k=k_rot, axes=(0, 1)).copy()
    nx = rot[..., 0] * 2.0 - 1.0
    ny = rot[..., 1] * 2.0 - 1.0
    is_opengl = str(normal_format or "OPENGL").upper() != "DIRECTX"
    if is_opengl:
        nx_new = ny
        ny_new = -nx
    else:
        nx_new = -ny
        ny_new = nx
    rot[..., 0] = np.clip(0.5 * nx_new + 0.5, 0.0, 1.0)
    rot[..., 1] = np.clip(0.5 * ny_new + 0.5, 0.0, 1.0)
    return rot


def _box_halve(arr):
    h, w = arr.shape[:2]
    nh, nw = max(1, h // 2), max(1, w // 2)
    h2, w2 = nh * 2, nw * 2
    if arr.ndim == 2:
        cur = arr
        if h2 > h:
            cur = np.concatenate([cur, cur[-1:, :]], axis=0)
        if w2 > w:
            cur = np.concatenate([cur, cur[:, -1:]], axis=1)
        return cur[:h2, :w2].reshape(nh, 2, nw, 2).mean(axis=(1, 3)).astype(np.float32)
    cur = arr
    if h2 > h:
        cur = np.concatenate([cur, cur[-1:, :, :]], axis=0)
    if w2 > w:
        cur = np.concatenate([cur, cur[:, -1:, :]], axis=1)
    c = cur.shape[2]
    return cur[:h2, :w2, :].reshape(nh, 2, nw, 2, c).mean(axis=(1, 3)).astype(np.float32)


def _resize_map(arr, target_h, target_w, *, is_normal=False):
    a = np.asarray(arr, dtype=np.float32)
    if a.shape[0] == target_h and a.shape[1] == target_w:
        return a
    # Anti-aliased box prefiltering when shrinking > 1.75x (prevents moire on bricks/tiles)
    while a.shape[0] >= target_h * 2 and a.shape[1] >= target_w * 2:
        a = _box_halve(a)
    if a.shape[0] == target_h and a.shape[1] == target_w:
        out = a
    elif a.ndim == 2:
        out = upsample_2d(a, target_h, target_w)
    else:
        out = np.empty((target_h, target_w, a.shape[2]), dtype=np.float32)
        for c in range(a.shape[2]):
            out[..., c] = upsample_2d(a[..., c], target_h, target_w)
    if is_normal and out.ndim == 3 and out.shape[2] >= 3:
        nxyz = out[..., :3] * 2.0 - 1.0
        nlen = np.maximum(np.linalg.norm(nxyz, axis=-1, keepdims=True), 1e-6)
        out = out.copy()
        out[..., :3] = np.clip(0.5 * (nxyz / nlen) + 0.5, 0.0, 1.0)
    return out


def _extrude_tile_padding(canvas, x0, y0, tw, th, pad):
    """Extrude edge pixels outward by ``pad`` pixels on all 4 sides + corners (safe with 2*pad gutters)."""
    if pad <= 0:
        return
    ch, cw = canvas.shape[:2]
    x1, y1 = x0 + tw, y0 + th
    lx0, rx1 = max(0, x0 - pad), min(cw, x1 + pad)
    by0, ty1 = max(0, y0 - pad), min(ch, y1 + pad)
    if x0 > lx0:
        canvas[y0:y1, lx0:x0] = canvas[y0:y1, x0:x0 + 1]
    if rx1 > x1:
        canvas[y0:y1, x1:rx1] = canvas[y0:y1, x1 - 1:x1]
    if y0 > by0:
        canvas[by0:y0, lx0:rx1] = canvas[y0:y0 + 1, lx0:rx1]
    if ty1 > y1:
        canvas[y1:ty1, lx0:rx1] = canvas[y1 - 1:y1, lx0:rx1]


def composite_pbr_atlas(plan, swatches_maps, *, normal_format="OPENGL", bottom_up=True):
    """Composite PBR map channels for every swatch in ``plan`` with clean non-overlapping padding & rotated normals."""
    aw, ah = int(plan["width"]), int(plan["height"])
    pad = max(0, int(plan.get("padding", 0)))
    if aw <= 0 or ah <= 0:
        return {}

    dst_fmt = "DIRECTX" if str(normal_format or "OPENGL").upper() == "DIRECTX" else "OPENGL"
    has_metal = any((swatches_maps.get(p["id"]) or {}).get("METALLIC") is not None for p in plan["placements"])
    base_col = np.zeros((ah, aw, 4), dtype=np.float32)
    base_col[..., :3] = 0.5
    base_col[..., 3] = 1.0
    normal = np.zeros((ah, aw, 3), dtype=np.float32)
    normal[..., 0], normal[..., 1], normal[..., 2] = 0.5, 0.5, 1.0
    rough = np.full((ah, aw), 0.5, dtype=np.float32)
    ao = np.ones((ah, aw), dtype=np.float32)
    height = np.full((ah, aw), 0.5, dtype=np.float32)
    metallic = np.zeros((ah, aw), dtype=np.float32) if has_metal else None

    for pl in plan["placements"]:
        maps = swatches_maps.get(pl["id"])
        if not maps:
            continue
        x0, y0, tw, th = int(pl["x"]), int(pl["y"]), int(pl["w"]), int(pl["h"])
        rot = bool(pl.get("rotated", False))
        pre_h, pre_w = (tw, th) if rot else (th, tw)
        k_rot = 1 if bottom_up else 3
        src_fmt = str(maps.get("_normal_format") or dst_fmt).upper()

        def _place(canvas, key, is_normal=False):
            src = maps.get(key)
            if src is None:
                return
            if is_normal and src.ndim == 3 and src.shape[2] >= 3:
                src = convert_normal_format(src[..., :3], src_format=src_fmt, dst_format=dst_fmt)
            tile = _resize_map(src, pre_h, pre_w, is_normal=is_normal)
            if rot:
                if is_normal:
                    tile = rotate_normal_map_cw90(tile[..., :3], normal_format=dst_fmt, bottom_up=bottom_up)
                else:
                    tile = np.rot90(tile, k=k_rot, axes=(0, 1))
            if canvas.ndim == 2 and tile.ndim == 3:
                tile = tile[..., 0]
            elif canvas.ndim == 3 and tile.ndim == 2:
                tmp = np.ones((th, tw, canvas.shape[2]), dtype=np.float32)
                tmp[..., :min(3, canvas.shape[2])] = tile[..., None]
                tile = tmp
            elif canvas.ndim == 3 and tile.shape[2] != canvas.shape[2]:
                tmp = np.ones((th, tw, canvas.shape[2]), dtype=np.float32)
                cmin = min(tile.shape[2], canvas.shape[2])
                tmp[..., :cmin] = tile[..., :cmin]
                tile = tmp
            canvas[y0:y0 + th, x0:x0 + tw] = tile
            _extrude_tile_padding(canvas, x0, y0, tw, th, pad)

        _place(base_col, "BASE_COLOR")
        _place(normal, "NORMAL", is_normal=True)
        _place(rough, "ROUGHNESS")
        _place(ao, "AO")
        _place(height, "HEIGHT")
        if metallic is not None:
            _place(metallic, "METALLIC")

    orm = np.ones((ah, aw, 4), dtype=np.float32)
    orm[..., 0] = np.clip(ao, 0.0, 1.0)
    orm[..., 1] = np.clip(rough, 0.0, 1.0)
    orm[..., 2] = np.clip(metallic, 0.0, 1.0) if metallic is not None else 0.0

    out = {
        "BASE_COLOR": base_col,
        "NORMAL": normal,
        "ROUGHNESS": rough,
        "AO": ao,
        "HEIGHT": height,
        "ORM": orm,
    }
    if metallic is not None:
        out["METALLIC"] = metallic
    return out
