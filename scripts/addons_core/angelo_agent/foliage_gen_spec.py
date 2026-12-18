# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photo-to-Foliage pure-Python/NumPy specification, flood-fill cutout, PBR derivation, and botanical mesh builder.

Zero Blender dependency so every image-processing, border-seeded alpha keying, 10-pass defringing,
block-max-pooled part segmentation, PBR-map, cost-estimation, and 3D quad-card routine is host-tested.
"""

from collections import deque
import math

import numpy as np

from .ui_text import iface_, n_

PLANT_SHAPES = (
    ("AUTO", n_("Auto (from photo)"), n_("Inspect the photo to choose flower, grass, fern or shrub")),
    ("FLOWER", n_("Flower / Herb"), n_("Basal leaves, curving stalks, layered petal whorls and buds")),
    ("GRASS", n_("Grass / Wheat"), n_("Radiating arched blades and seed stalks")),
    ("FERN", n_("Fern / Frond"), n_("Spiraling arched fronds from a central crown")),
    ("SHRUB", n_("Shrub / Bush"), n_("Branching stems with layered foliage clusters")),
)

POLY_BUDGETS = (
    ("LOW", n_("Low (~1k tris)"), n_("Game-ready background and dense ground cover")),
    ("MEDIUM", n_("Medium (~4k tris)"), n_("Balanced hero and midground foliage")),
    ("HERO", n_("Hero (~10k tris)"), n_("Close-up cinematic plants with extra curvature and detail")),
)

BUDGET_PARAMS = {
    "LOW": {"segs_u": 2, "segs_v": 3, "stem_sides": 4, "stem_segs": 4, "count_mult": 0.65, "mesh_polys": 600},
    "MEDIUM": {"segs_u": 2, "segs_v": 5, "stem_sides": 5, "stem_segs": 6, "count_mult": 1.0, "mesh_polys": 1800},
    "HERO": {"segs_u": 3, "segs_v": 7, "stem_sides": 6, "stem_segs": 8, "count_mult": 1.45, "mesh_polys": 4000},
}

PIPELINE_STEPS = (
    ("ANALYZE", n_("Look at the photo")),
    ("ATLAS", n_("Draw the parts")),
    ("CUTOUT", n_("Cut out the parts")),
    ("BUILD", n_("Build the plant")),
    ("PALETTE", n_("Add to the palette")),
)

GOLDEN_ANGLE = math.radians(137.50776405003785)


def _lookup_price(mode, model_id, options, references, prices):
    if prices is not None:
        entry = prices.get((mode, model_id))
        return entry["estimate"](options, references) if entry else None
    from . import flow_prices
    return flow_prices.estimate(mode, model_id, options, references=references)


def estimate_foliage_cost(image_model=None, mesh_model=None, use_volumetric=False, local_only=False,
                          budget="MEDIUM", prices=None):
    """Estimate USD cost using Angelo's ``flow_prices.estimate``. Returns ``(usd_or_none, breakdown_str)``."""
    if local_only:
        return 0.0, iface_("Local cutout (no API charge)")
    total, unknown, parts = 0.0, False, []
    polycount = int(BUDGET_PARAMS.get(budget, BUDGET_PARAMS["MEDIUM"])["mesh_polys"])
    if image_model:
        val = _lookup_price(image_model.get("mode"), image_model.get("id"), {"aspect": "1:1", "resolution": "2K"}, 1, prices)
        if val is None:
            unknown = True
        else:
            total += float(val)
            parts.append(iface_("atlas ≈ ${val:.2f}", val=val))
    if use_volumetric and mesh_model:
        val = _lookup_price(mesh_model.get("mode"), mesh_model.get("id"),
                            {"polycount": polycount, "texture": True}, 1, prices)
        if val is None:
            unknown = True
        else:
            total += float(val)
            parts.append(iface_("3D buds ≈ ${val:.2f}", val=val))
    if unknown and not parts:
        return None, iface_("Price unknown")
    if unknown:
        return None, iface_("{parts} (+ unknown)", parts=", ".join(parts))
    return round(total, 4), ", ".join(parts) if parts else iface_("Local cutout")


def atlas_generation_prompt(name, recipe, transparent_bg=False):
    """Prompt for image models to draw an upright, isolated 2K botanical parts atlas."""
    plant = (name or recipe.get("name") or "wildflower").strip()
    shape = recipe.get("shape", "FLOWER")
    bloom = recipe.get("bloom_color", [0.45, 0.68, 0.92])
    is_pink_bloom = (bloom[0] > 0.55 and bloom[2] > 0.45 and bloom[1] < min(bloom[0], bloom[2]) - 0.1)
    if shape == "GRASS":
        part_desc = "6 separated individual grass blades and seed stalks of varying widths and curves"  # i18n: AI image generation prompt
    elif shape == "FERN":
        part_desc = "5 separated individual fern fronds of different sizes and maturity"  # i18n: AI image generation prompt
    elif shape == "SHRUB":
        part_desc = "6 separated leafy twigs and individual leaves of varied sizes"  # i18n: AI image generation prompt
    else:
        part_desc = (
            "separated botanical parts arranged cleanly in a grid with generous margins: "  # i18n: AI image generation prompt
            "4 individual flower petals, 3 serrated basal leaves, 2 slender stems, and 2 flower buds"  # i18n: AI image generation prompt
        )
    bg_phrase = (
        "on a clean fully transparent PNG background" if transparent_bg  # i18n: AI image generation prompt
        else (
            "on a uniform solid pure cyan (#00FFFF) background" if is_pink_bloom  # i18n: AI image generation prompt
            else "on a uniform solid pure magenta (#FF00FF) background"  # i18n: AI image generation prompt
        )
    )
    return (
        f"Orthographic flat-lit botanical texture atlas of {plant} matching the reference photo. "  # i18n: AI image generation prompt
        f"Show {part_desc}. "  # i18n: AI image generation prompt
        "CRITICAL ORIENTATION: orient every petal, leaf, frond, and stalk strictly upright vertically with its "  # i18n: AI image generation prompt
        "base/stem attachment pointing straight DOWN toward the bottom edge and its tip pointing straight UP. "  # i18n: AI image generation prompt
        f"Every part must be completely isolated with clear margins and zero overlap, {bg_phrase}. "  # i18n: AI image generation prompt
        "Crisp botanical micro-veins, natural translucency, no drop shadows, no text, no borders, game-ready 2K sprite sheet."  # i18n: AI image generation prompt
    )


def analyze_photo_locally(rgba, name="", shape_hint="AUTO"):
    """Fast local heuristic analyzing photo color ratios and aspect to build a botanical recipe."""
    arr = np.asarray(rgba, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3:
        arr = np.zeros((16, 16, 4), dtype=np.float32)
        arr[:, :, 1], arr[:, :, 3] = 0.5, 1.0
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3] if arr.shape[2] >= 4 else np.ones(arr.shape[:2], dtype=np.float32)
    border = np.concatenate([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]], axis=0)
    bg = np.median(border, axis=0)
    fg = (alpha > 0.2) & (np.linalg.norm(rgb - bg[None, None, :], axis=2) > 0.14)
    fg = fg if fg.any() else (alpha > 0.2 if (alpha > 0.2).any() else np.ones(arr.shape[:2], dtype=bool))
    fg_rgb = rgb[fg]
    r, g, b = fg_rgb[:, 0], fg_rgb[:, 1], fg_rgb[:, 2]
    is_green = (g > r * 1.05) & (g > b * 1.05) & (g > 0.12)
    is_bloom = (~is_green) & (((np.max(fg_rgb, axis=1) - np.min(fg_rgb, axis=1)) > 0.16) | ((0.299 * r + 0.587 * g + 0.114 * b) > 0.78))
    green_ratio, bloom_ratio = float(is_green.mean()), float(is_bloom.mean())
    ys, xs = np.nonzero(fg)
    aspect = (max(1, int(ys.max() - ys.min() + 1)) if len(ys) else arr.shape[0]) / float(max(1, int(xs.max() - xs.min() + 1)) if len(xs) else arr.shape[1])
    shape = (shape_hint if (shape_hint and shape_hint != "AUTO") else ("FLOWER" if bloom_ratio > 0.08 else
             ("GRASS" if aspect > 1.7 and green_ratio > 0.35 else ("FERN" if green_ratio > 0.55 and aspect < 1.1 else ("SHRUB" if aspect < 1.25 else "FLOWER")))))
    stem_rgb = fg_rgb[is_green].mean(axis=0).tolist() if is_green.any() else [0.22, 0.42, 0.16]
    bloom_rgb = fg_rgb[is_bloom].mean(axis=0).tolist() if is_bloom.any() else [0.45, 0.68, 0.92]
    defaults = {
        "FLOWER": {"height_m": 0.72, "width_m": 0.42, "stem_count": 4, "leaf_count": 7, "petals_per_head": 6, "leaf_arch": 0.35, "petal_cup": 0.24, "has_buds": True},
        "GRASS": {"height_m": 0.65, "width_m": 0.38, "stem_count": 5, "leaf_count": 16, "petals_per_head": 0, "leaf_arch": 0.50, "petal_cup": 0.08, "has_buds": False},
        "FERN": {"height_m": 0.50, "width_m": 0.78, "stem_count": 0, "leaf_count": 11, "petals_per_head": 0, "leaf_arch": 0.56, "petal_cup": 0.10, "has_buds": False},
        "SHRUB": {"height_m": 0.95, "width_m": 0.85, "stem_count": 6, "leaf_count": 18, "petals_per_head": 0, "leaf_arch": 0.25, "petal_cup": 0.14, "has_buds": False},
    }[shape]
    return {"name": (name or "Plant").strip() or "Plant", "shape": shape,
            "stem_color": [float(c) for c in stem_rgb], "bloom_color": [float(c) for c in bloom_rgb], **defaults}


def _border_flood_mask(candidate):
    """4-connected flood-fill of ``candidate`` (H, W) bool seeded only from image border pixels."""
    h, w = candidate.shape
    step = max(1, max(h, w) // 256)
    if step > 1:
        ph, pw = ((h + step - 1) // step) * step, ((w + step - 1) // step) * step
        pad = np.pad(candidate, ((0, ph - h), (0, pw - w)), mode="edge")
        bg_small = _border_flood_mask(pad.reshape(ph // step, step, pw // step, step).any(axis=(1, 3)))
        return np.repeat(np.repeat(bg_small, step, axis=0), step, axis=1)[:h, :w] & candidate
    bg, q = np.zeros((h, w), dtype=bool), deque()
    seeds = [(y, x) for x in range(w) for y in (0, h - 1)] + [(y, x) for y in range(1, h - 1) for x in (0, w - 1)]
    for y, x in seeds:
        if candidate[y, x] and not bg[y, x]:
            bg[y, x] = True
            q.append((y, x))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and candidate[ny, nx] and not bg[ny, nx]:
                bg[ny, nx] = True
                q.append((ny, nx))
    return bg


def _dilate_bool(mask, passes=2):
    out = mask.copy()
    for _ in range(passes):
        p = np.pad(out, 1, mode="constant", constant_values=False)
        out = p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:] | out
    return out


def extract_alpha_and_defringe(rgba, bg_mode="AUTO"):
    """Border-seeded flood-fill cutout alpha (protects interior pink/purple flowers!) + 10-pass RGB defringe."""
    arr = np.asarray(rgba, dtype=np.float32)
    h, w, ch = arr.shape
    rgb = np.clip(arr[:, :, :3], 0.0, 1.0).copy()
    has_alpha = ch >= 4 and float(arr[:, :, 3].min()) < 0.95
    if bg_mode == "ALPHA" or (bg_mode == "AUTO" and has_alpha):
        alpha = np.clip(arr[:, :, 3], 0.0, 1.0).copy()
    else:
        border = np.concatenate([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]], axis=0)
        bg = np.median(border, axis=0)
        is_magenta = (bg[0] > 0.65 and bg[1] < 0.35 and bg[2] > 0.65)
        is_cyan = (bg[0] < 0.35 and bg[1] > 0.65 and bg[2] > 0.65)
        if bg_mode == "MAGENTA" or (bg_mode == "AUTO" and is_magenta):
            key_score = np.minimum(rgb[:, :, 0], rgb[:, :, 2]) - rgb[:, :, 1]
            ext_bg = _border_flood_mask(key_score > 0.28)
            fringe = _dilate_bool(ext_bg, passes=2)
            alpha = np.where(ext_bg, 0.0, np.where(fringe, np.clip((0.52 - key_score) / 0.24, 0.0, 1.0), 1.0))
            edge = fringe & (alpha > 0.0) & (alpha < 0.98)
            rgb[edge, 0] = np.minimum(rgb[edge, 0], rgb[edge, 1] + 0.15)
            rgb[edge, 2] = np.minimum(rgb[edge, 2], rgb[edge, 1] + 0.15)
        elif bg_mode == "AUTO" and is_cyan:
            key_score = np.minimum(rgb[:, :, 1], rgb[:, :, 2]) - rgb[:, :, 0]
            ext_bg = _border_flood_mask(key_score > 0.28)
            fringe = _dilate_bool(ext_bg, passes=2)
            alpha = np.where(ext_bg, 0.0, np.where(fringe, np.clip((0.52 - key_score) / 0.24, 0.0, 1.0), 1.0))
        else:
            dist = np.linalg.norm(rgb - bg[None, None, :], axis=2)
            ext_bg = _border_flood_mask(dist < 0.16)
            fringe = _dilate_bool(ext_bg, passes=2)
            alpha = np.where(ext_bg, 0.0, np.where(fringe, np.clip((dist - 0.08) / 0.14, 0.0, 1.0), 1.0))
    valid = alpha > 0.35
    if valid.any() and (~valid).any():
        filled, known = rgb.copy(), valid.copy()
        for _ in range(10):
            acc, cnt = np.zeros_like(filled), np.zeros((h, w), dtype=np.float32)
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                sy0, sy1, sx0, sx1 = max(0, -dy), min(h, h - dy), max(0, -dx), min(w, w - dx)
                ty0, ty1, tx0, tx1 = max(0, dy), min(h, h + dy), max(0, dx), min(w, w + dx)
                m = known[sy0:sy1, sx0:sx1]
                acc[ty0:ty1, tx0:tx1] += filled[sy0:sy1, sx0:sx1] * m[:, :, None]
                cnt[ty0:ty1, tx0:tx1] += m.astype(np.float32)
            grow = (~known) & (cnt > 0.0)
            if not grow.any():
                break
            filled[grow] = acc[grow] / cnt[grow, None]
            known |= grow
        rgb = np.where(valid[:, :, None], rgb, filled)
    return np.concatenate([rgb, alpha[:, :, None]], axis=2).astype(np.float32)


def segment_atlas_parts(rgba, min_area_frac=0.0008, max_parts=16):
    """Find separated plant parts via block max-pooling + full-res tight bbox refinement."""
    arr = np.asarray(rgba, dtype=np.float32)
    h, w = arr.shape[:2]
    alpha = arr[:, :, 3] if arr.shape[2] >= 4 else np.ones((h, w), dtype=np.float32)
    step = max(1, max(h, w) // 192)
    if step > 1:
        ph, pw = ((h + step - 1) // step) * step, ((w + step - 1) // step) * step
        pad = np.pad(alpha, ((0, ph - h), (0, pw - w)), mode="constant", constant_values=0.0)
        small = pad.reshape(ph // step, step, pw // step, step).max(axis=(1, 3)) > 0.25
    else:
        small = alpha > 0.25
    sh, sw = small.shape
    visited = np.zeros((sh, sw), dtype=bool)
    min_px = max(3, int(round(sh * sw * float(min_area_frac))))
    boxes = []
    for y in range(sh):
        for x in range(sw):
            if not small[y, x] or visited[y, x]:
                continue
            q = deque([(y, x)])
            visited[y, x] = True
            y0 = y1 = y
            x0 = x1 = x
            area = 0
            while q:
                cy, cx = q.popleft()
                area += 1
                y0, y1 = min(y0, cy), max(y1, cy)
                x0, x1 = min(x0, cx), max(x1, cx)
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < sh and 0 <= nx < sw and small[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))
            if area >= min_px:
                bx0, by0 = max(0, x0 * step), max(0, y0 * step)
                bx1, by1 = min(w, (x1 + 1) * step), min(h, (y1 + 1) * step)
                sub_a = alpha[by0:by1, bx0:bx1] > 0.25
                if sub_a.any():
                    ys, xs = np.nonzero(sub_a)
                    bx0, bx1 = bx0 + int(xs.min()), bx0 + int(xs.max()) + 1
                    by0, by1 = by0 + int(ys.min()), by0 + int(ys.max()) + 1
                boxes.append((int(sub_a.sum()), bx0, by0, bx1, by1))
    boxes.sort(key=lambda b: b[0], reverse=True)
    parts = []
    for _area, x0, y0, x1, y1 in boxes[:max_parts]:
        crop_a = alpha[y0:y1, x0:x1] > 0.25
        fg = arr[y0:y1, x0:x1, :3][crop_a] if crop_a.any() else arr[y0:y1, x0:x1, :3].reshape(-1, 3)
        r, g, b = float(fg[:, 0].mean()), float(fg[:, 1].mean()), float(fg[:, 2].mean())
        is_green = (g > r * 1.04) and (g > b * 1.04)
        bw, bh = max(1, x1 - x0), max(1, y1 - y0)
        aspect = max(bw, bh) / float(min(bw, bh))
        if not is_green and ((max(r, g, b) - min(r, g, b)) > 0.12 or (0.299 * r + 0.587 * g + 0.114 * b) > 0.78):
            kind = "BUD" if (float(crop_a.mean()) > 0.58 and aspect < 1.35 and bw * bh < h * w * 0.04) else "PETAL"
        elif aspect > 4.2:
            kind = "STEM"
        else:
            kind = "LEAF"
        parts.append({"kind": kind, "px_box": [int(x0), int(y0), int(x1), int(y1)],
                      "uv_box": [x0 / float(w), y0 / float(h), x1 / float(w), y1 / float(h)], "aspect": float(bh) / float(bw)})
    if not parts:
        parts.append({"kind": "LEAF", "px_box": [0, 0, w, h], "uv_box": [0.02, 0.02, 0.98, 0.98], "aspect": 1.0})
    return parts


def derive_pbr_maps(rgba):
    """Derive botanical Normal (OpenGL), Roughness, and un-premultiplied Transmission maps locally."""
    arr = np.asarray(rgba, dtype=np.float32)
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3] if arr.shape[2] >= 4 else np.ones(arr.shape[:2], dtype=np.float32)
    luma = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    pad = np.pad(luma, 1, mode="edge")
    gx = (pad[:-2, 2:] + 2.0 * pad[1:-1, 2:] + pad[2:, 2:]) - (pad[:-2, :-2] + 2.0 * pad[1:-1, :-2] + pad[2:, :-2])
    gy = (pad[2:, :-2] + 2.0 * pad[2:, 1:-1] + pad[2:, 2:]) - (pad[:-2, :-2] + 2.0 * pad[:-2, 1:-1] + pad[:-2, 2:])
    nx, ny, nz = -gx * 1.6, -gy * 1.6, np.ones_like(luma)
    inv = 1.0 / np.maximum(np.sqrt(nx * nx + ny * ny + nz * nz), 1e-6)
    nx, ny, nz, fg = nx * inv, ny * inv, nz * inv, alpha > 0.1
    normal = np.stack([np.where(fg, nx * 0.5 + 0.5, 0.5), np.where(fg, ny * 0.5 + 0.5, 0.5),
                       np.where(fg, nz * 0.5 + 0.5, 1.0), np.ones_like(luma)], axis=2).astype(np.float32)
    rv = np.clip(0.66 - 0.28 * luma, 0.28, 0.80)
    roughness = np.stack([rv, rv, rv, np.ones_like(rv)], axis=2).astype(np.float32)
    tv = np.clip(0.32 + 0.65 * luma, 0.0, 1.0)
    transmission = np.stack([tv * np.clip(rgb[:, :, 0] * 1.15 + 0.10, 0.0, 1.0),
                             tv * np.clip(rgb[:, :, 1] * 1.18 + 0.12, 0.0, 1.0),
                             tv * np.clip(rgb[:, :, 2] * 1.05 + 0.04, 0.0, 1.0), np.ones_like(tv)], axis=2).astype(np.float32)
    return {"normal": normal, "roughness": roughness, "transmission": transmission}


def build_card_geometry(uv_box, width_m, height_m, arch=0.25, cup=0.14, segs_u=2, segs_v=4, base_wind=0.0):
    """Curved, cupped botanical quad card: arches outward (+Y), cups edges inward (-Y), root at Z=0."""
    u0, v0, u1, v1 = [float(x) for x in uv_box]
    su, sv = max(1, int(segs_u)), max(1, int(segs_v))
    verts, uvs, wind, faces = [], [], [], []
    for iv in range(sv + 1):
        tv = iv / float(sv)
        y_arch = float(arch) * float(height_m) * (tv * tv)
        z_pos = max(0.0, float(height_m) * tv * (1.0 - 0.20 * float(arch) * tv))
        w_val = min(1.0, float(base_wind) + (1.0 - float(base_wind)) * (tv ** 1.5))
        for iu in range(su + 1):
            tu = iu / float(su)
            uc = (tu - 0.5) * 2.0
            taper = 0.32 + 0.68 * math.sin(min(1.0, tv * 1.15) * math.pi * 0.5)
            x_pos = uc * (float(width_m) * 0.5) * taper
            y_cup = float(cup) * float(width_m) * (uc * uc) * (0.25 + 0.75 * tv)
            verts.append((x_pos, y_arch - y_cup, z_pos))
            uvs.append((u0 + tu * (u1 - u0), v0 + tv * (v1 - v0)))
            wind.append(w_val)
    stride = su + 1
    for iv in range(sv):
        for iu in range(su):
            a = iv * stride + iu
            faces.append((a, a + 1, a + stride + 1, a + stride))
    return (np.asarray(verts, dtype=np.float32), faces, np.asarray(uvs, dtype=np.float32),
            np.asarray(wind, dtype=np.float32))


def build_stem_geometry(height_m, radius_bottom, radius_top, bend_x, bend_y, sides=5, segs=6, uv_box=None):
    """Low-poly curved tubular quad stem with root-to-tip ``wind_mask`` and exact tip point."""
    uv_box = uv_box or (0.02, 0.02, 0.08, 0.25)
    u0, v0, u1, v1 = [float(x) for x in uv_box]
    sides, segs = max(3, int(sides)), max(2, int(segs))
    verts, uvs, wind, faces, spine = [], [], [], [], []
    for iv in range(segs + 1):
        tv = iv / float(segs)
        cx, cy, cz = float(bend_x) * (tv * tv), float(bend_y) * (tv * tv), float(height_m) * tv
        spine.append((cx, cy, cz))
        rad = float(radius_bottom) * (1.0 - tv) + float(radius_top) * tv
        w_val = tv ** 1.4
        for iside in range(sides):
            ang = 2.0 * math.pi * iside / float(sides)
            verts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad, cz))
            uvs.append((u0 + (iside / float(sides)) * (u1 - u0), v0 + tv * (v1 - v0)))
            wind.append(w_val)
    for iv in range(segs):
        r0, r1 = iv * sides, (iv + 1) * sides
        for iside in range(sides):
            nxt = (iside + 1) % sides
            faces.append((r0 + iside, r0 + nxt, r1 + nxt, r1 + iside))
    return (np.asarray(verts, dtype=np.float32), faces, np.asarray(uvs, dtype=np.float32),
            np.asarray(wind, dtype=np.float32), np.asarray(spine[-1], dtype=np.float32))


def _rot_matrix(yaw, pitch, roll=0.0):
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cr, sr = math.cos(roll), math.sin(roll)
    rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=np.float32)
    ry = np.array([[cr, 0.0, sr], [0.0, 1.0, 0.0], [-sr, 0.0, cr]], dtype=np.float32)
    return rz @ rx @ ry


def assemble_botanical_plant(recipe, parts, budget="MEDIUM", seed=0):
    """Assemble cards, opaque stems, calyx/seed stalks, and shrub clusters into a grounded Z>=0 mesh dict."""
    cfg = BUDGET_PARAMS.get(budget, BUDGET_PARAMS["MEDIUM"])
    rng = np.random.default_rng(int(seed))
    shape = recipe.get("shape", "FLOWER")
    height_m = max(0.1, float(recipe.get("height_m", 0.72)))
    width_m = max(0.1, float(recipe.get("width_m", 0.42)))
    petals = [p for p in parts if p["kind"] in {"PETAL", "BUD"}] or parts
    leaves = [p for p in parts if p["kind"] == "LEAF"] or parts
    stems = [p for p in parts if p["kind"] == "STEM"] or leaves
    all_v, all_f, all_mat, all_uv, all_w, bud_anchors = [], [], [], [], [], []
    v_offset = 0

    def add_piece(v, f, uv, w, rot_m, translate, mat_idx=0):
        nonlocal v_offset
        all_v.append((v @ rot_m.T) + np.asarray(translate, dtype=np.float32)[None, :])
        all_f.extend([(a + v_offset, b + v_offset, c + v_offset, d + v_offset) for a, b, c, d in f])
        all_mat.extend([int(mat_idx)] * len(f))
        all_uv.append(uv)
        all_w.append(w)
        v_offset += len(v)

    leaf_n = max(3, int(round(recipe.get("leaf_count", 7) * cfg["count_mult"] * (0.35 if shape == "SHRUB" else 1.0))))
    for i in range(leaf_n):
        part = leaves[i % len(leaves)]
        p_aspect = max(0.4, min(3.2, float(part.get("aspect", 1.2))))
        yaw = i * GOLDEN_ANGLE + float(rng.uniform(-0.18, 0.18))
        pitch = -math.radians(float(rng.uniform(28.0, 62.0) if shape != "GRASS" else rng.uniform(8.0, 34.0)))
        lh = height_m * (0.44 if shape == "FLOWER" else (0.95 if shape != "SHRUB" else 0.42)) * float(rng.uniform(0.75, 1.15))
        lw = max(0.03, min(width_m * 0.65, (lh / p_aspect) if shape != "GRASS" else width_m * 0.12)) * float(rng.uniform(0.8, 1.15))
        v, f, uv, w = build_card_geometry(
            part["uv_box"], lw, lh, arch=recipe.get("leaf_arch", 0.35), cup=recipe.get("petal_cup", 0.12),
            segs_u=cfg["segs_u"], segs_v=cfg["segs_v"])
        r_off = width_m * 0.08 * float(rng.random())
        add_piece(v, f, uv, w, _rot_matrix(yaw, pitch), (-math.sin(yaw) * r_off, math.cos(yaw) * r_off, 0.0), 0)

    if shape == "GRASS":
        for s_idx in range(max(2, int(round(recipe.get("stem_count", 5) * cfg["count_mult"])))):
            ang = s_idx * GOLDEN_ANGLE + float(rng.uniform(-0.2, 0.2))
            sh = height_m * float(rng.uniform(0.85, 1.18))
            bend = width_m * 0.32 * float(rng.uniform(0.3, 1.0))
            v, f, uv, w, _tip = build_stem_geometry(
                sh, 0.005 * height_m, 0.002 * height_m, math.cos(ang) * bend, math.sin(ang) * bend,
                sides=cfg["stem_sides"], segs=cfg["stem_segs"], uv_box=stems[s_idx % len(stems)]["uv_box"])
            add_piece(v, f, uv, w, np.eye(3, dtype=np.float32), (0.0, 0.0, 0.0), 1)

    if shape in {"FLOWER", "SHRUB"}:
        for s_idx in range(max(1, int(round(recipe.get("stem_count", 4) * cfg["count_mult"])))):
            ang = s_idx * GOLDEN_ANGLE + float(rng.uniform(-0.25, 0.25))
            sh = height_m * float(rng.uniform(0.65, 1.04))
            bend = width_m * 0.28 * float(rng.uniform(0.3, 1.0))
            bx, by = math.cos(ang) * bend, math.sin(ang) * bend
            v, f, uv, w, tip = build_stem_geometry(
                sh, 0.009 * height_m, 0.004 * height_m, bx, by,
                sides=cfg["stem_sides"], segs=cfg["stem_segs"], uv_box=stems[s_idx % len(stems)]["uv_box"])
            add_piece(v, f, uv, w, np.eye(3, dtype=np.float32), (0.0, 0.0, 0.0), 1)
            bud_anchors.append(tip.tolist())
            if shape == "FLOWER":
                p_count = max(4, int(round(recipe.get("petals_per_head", 6) * cfg["count_mult"])))
                for p_idx in range(p_count):
                    part = petals[p_idx % len(petals)]
                    pyaw = (2.0 * math.pi * p_idx / float(p_count)) + float(rng.uniform(-0.15, 0.15))
                    tier = 0 if p_idx < p_count // 2 else 1
                    ppitch = -math.radians(52.0 if tier == 0 else 28.0) + float(rng.uniform(-0.1, 0.1))
                    ph = height_m * (0.24 if tier == 0 else 0.18) * float(rng.uniform(0.88, 1.12))
                    pw = max(0.03, ph / max(0.65, min(1.8, float(part.get("aspect", 1.15)))))
                    pv, pf, puv, pw_m = build_card_geometry(
                        part["uv_box"], pw, ph, arch=0.16, cup=recipe.get("petal_cup", 0.24),
                        segs_u=cfg["segs_u"], segs_v=max(2, cfg["segs_v"] - 1), base_wind=0.72)
                    add_piece(pv, pf, puv, pw_m, _rot_matrix(pyaw, ppitch), tip, 0)
                cv, cf, cuv, cw, _ct = build_stem_geometry(
                    height_m * 0.045, height_m * 0.022, height_m * 0.008, 0.0, 0.0, sides=5, segs=2)
                add_piece(cv, cf, cuv, np.full_like(cw, 0.82), np.eye(3, dtype=np.float32), tip, 1)
            elif shape == "SHRUB":
                clusters = max(2, int(round(3 * cfg["count_mult"])))
                for c_idx in range(clusters):
                    tv = 0.42 + 0.56 * (c_idx / float(max(1, clusters - 1)))
                    node = np.array((bx * tv * tv, by * tv * tv, sh * tv), dtype=np.float32)
                    part = leaves[(s_idx * clusters + c_idx) % len(leaves)]
                    cyaw = ang + c_idx * GOLDEN_ANGLE + float(rng.uniform(-0.3, 0.3))
                    cpitch = -math.radians(float(rng.uniform(22.0, 58.0)))
                    lh = height_m * 0.34 * float(rng.uniform(0.75, 1.15))
                    lw = max(0.05, lh / max(0.55, min(2.0, float(part.get("aspect", 1.1)))))
                    lv, lf, luv, lw_m = build_card_geometry(
                        part["uv_box"], lw, lh, arch=0.22, cup=0.14, segs_u=cfg["segs_u"],
                        segs_v=max(2, cfg["segs_v"] - 1), base_wind=0.35 + 0.55 * tv)
                    add_piece(lv, lf, luv, lw_m, _rot_matrix(cyaw, cpitch), node, 0)

    verts = np.vstack(all_v) if all_v else np.zeros((0, 3), dtype=np.float32)
    uvs = np.vstack(all_uv) if all_uv else np.zeros((0, 2), dtype=np.float32)
    wind = np.concatenate(all_w) if all_w else np.zeros(0, dtype=np.float32)
    if len(verts):
        z_shift = float(-verts[:, 2].min()) if float(verts[:, 2].min()) < 0.0 else 0.0
        if z_shift > 0.0:
            verts[:, 2] += z_shift
            bud_anchors = [[a[0], a[1], a[2] + z_shift] for a in bud_anchors]
    mn = verts.min(axis=0) if len(verts) else np.zeros(3, dtype=np.float32)
    mx = verts.max(axis=0) if len(verts) else np.zeros(3, dtype=np.float32)
    return {
        "verts": verts, "faces": all_f, "face_mat_indices": all_mat, "uvs": uvs,
        "wind_mask": wind, "bud_anchors": bud_anchors, "tris": len(all_f) * 2,
        "height_m": float(mx[2] - mn[2]), "width_m": float(max(mx[0] - mn[0], mx[1] - mn[1])),
    }
