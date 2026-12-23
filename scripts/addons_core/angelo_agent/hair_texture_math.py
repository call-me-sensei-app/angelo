# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Strand-local paint rasterizer. UV coordinates run across a lock (U) and from root to tip (V).

Each edge-connected chart gets its own padded atlas tile even when authored UVs overlap
other locks exactly. Pixels are computed only on commit, never from a viewport draw callback.
"""

import colorsys
import math
import random

import numpy as np

from .hair_texture_spec import MAX_STRANDS


def split_strands(faces, vertices, uv, seams):
    """Return corner -> strand and normalized UV. Faces contain loop indices in winding order."""
    parents = list(range(len(faces)))

    def root(i):
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    edges = {}
    for index, loops in enumerate(faces):
        prev = loops[-1]
        for current in loops:
            a, b = prev, current
            prev = current
            if vertices[a] > vertices[b]:
                a, b = b, a
            edge = vertices[a], vertices[b]
            if edge in seams:
                continue
            key = (edge, uv[a], uv[b])
            other = edges.setdefault(key, index)
            if other != index:
                parents[root(index)] = root(other)

    ids = np.full(len(uv), -1, dtype=np.int32)
    groups = {}
    for index, loops in enumerate(faces):
        strand = groups.setdefault(root(index), len(groups))
        ids[list(loops)] = strand
    count = len(groups)
    if not count:
        raise ValueError("Choose a material slot with hair faces")
    local = np.asarray(uv, dtype=np.float32)
    if not np.isfinite(local).all():
        raise ValueError("Hair UVs must be finite")
    lo = np.full((count, 2), np.inf, dtype=np.float32)
    hi = -lo
    valid = ids >= 0
    np.minimum.at(lo, ids[valid], local[valid])
    np.maximum.at(hi, ids[valid], local[valid])
    span = hi - lo
    # Caps on tubular hair often collapse to a point in UV. They need no separate paint tile.
    good = (span > 1e-7).all(axis=1)
    if not good.any():
        raise ValueError("Unwrap the hair with U across each strand and V from root to tip")
    if good.sum() > MAX_STRANDS:
        raise ValueError(f"Use at most {MAX_STRANDS} hair UV islands per slot")
    valid &= good[ids]
    ids[~valid] = -1
    local[valid] = (local[valid] - lo[ids[valid]]) / span[ids[valid]]
    ids[valid] = good.cumsum()[ids[valid]] - 1
    return ids, local, int(good.sum())


class Atlas:
    """One pixel-center mapping for rasterization, shader sampling and viewport hit testing."""

    def __init__(self, resolution, count):
        self.resolution, self.count = resolution, count
        self.columns = min(count, math.ceil(math.sqrt(count * 2)))
        self.rows = math.ceil(count / self.columns)
        self.width = resolution // self.columns
        self.height = resolution // self.rows
        self.scale = np.array([self.width - 5, self.height - 5], dtype=np.float32)
        self.u = np.clip((np.arange(self.width, dtype=np.float32) - 2) / self.scale[0], 0, 1)[None, :]
        self.v = np.clip((np.arange(self.height, dtype=np.float32) - 2) / self.scale[1], 0, 1)[:, None]

    def coordinates(self, ids, local):
        # Degenerate UV caps and unrelated slots sample outside the image (CLIP).
        result = np.full_like(local, -1.0)
        valid = ids >= 0
        row, col = np.divmod(ids[valid], self.columns)
        origin = np.column_stack((col * self.width, row * self.height))
        result[valid] = (origin + 2.5 + local[valid] * self.scale) / self.resolution
        return result

    def height_map(self, ids, local, triangles, z):
        """Interpolate local Z at atlas pixel centers. All islands share a vertical range."""
        from .wrinkle_tension_engine import rasterize_uv_attribute
        triangles = triangles[(ids[triangles] >= 0).all(axis=1)]
        selected = z[ids >= 0]
        if not np.isfinite(selected).all() or np.ptp(selected) < 1e-7:
            raise ValueError("Height needs a vertical span in local Z. Choose Root to Tip or Across")
        values = (selected.max() - z) / np.ptp(selected)
        coords = self.coordinates(ids, local) * self.resolution - 0.5
        # Bound triangle work even on a malformed unwrap with many overlapping faces.
        if len(triangles) > 50000 or (np.ptp(coords[triangles], axis=1) + 2).prod(axis=1).sum() > 32_000_000:
            raise ValueError("Simplify the hair or lower Atlas Size to use Height")
        rgba = np.broadcast_to(values[:, None], (len(values), 4))
        result = rasterize_uv_attribute(coords / (self.resolution - 1), triangles, rgba,
                                        self.resolution, self.resolution, pad_iters=2)
        return result[..., 0].copy()

    def _bound_work(self, layers):
        # Sparse pointer samples can span an entire atlas. Limit the work of replaying every brush segment.
        samples = 0
        for layer in layers:
            for mark in layer["marks"]:
                samples += self.width * self.height
                if mark["mode"] == "LINE":
                    points = mark["points"]
                    diameter = 2 * mark["radius"]
                    for (x, y), (u, v) in zip(points, points[1:] or points):
                        samples += (min(1, abs(x - u) + diameter) * self.width + 5) * (
                            min(1, abs(y - v) + diameter) * self.height + 5)
                if samples > 128_000_000:
                    raise ValueError("Lower Atlas Size or use fewer or shorter brush strokes on this slot")

    def render(self, layers, *, previous=None, strand=None, heights=None, images=None, channel="COLOR"):
        """Reuse a private copy of the previous pixels only for edits confined to one strand."""
        ch = str(channel or "COLOR").upper()
        active_layers = [l for l in layers if l["settings"].get("channel", "COLOR") == ch]
        self._bound_work(active_layers)
        if previous is None or strand is None:
            result = np.zeros((self.resolution, self.resolution, 4), dtype=np.float32)
            strands = range(self.count)
        else:
            result, strands = previous, (strand,)
        for strand in strands:
            row, col = divmod(strand, self.columns)
            y, x = row * self.height, col * self.width
            tile = result[y:y + self.height, x:x + self.width]
            tile.fill(0)
            height = None if heights is None else heights[y:y + self.height, x:x + self.width]
            _composite(self, tile, active_layers, strand, height, images=images, channel=ch)
        return result

    def render_hm(self, layers, *, previous=None, strand=None, heights=None, images=None):
        """Render all ``channel == 'HM'`` layers into a ``(res, res, 4)`` overlay atlas.

        RGB stores target HM value (``0.0`` = shadow push, ``0.5`` = neutral, ``1.0`` = highlight push);
        Alpha stores override weight in ``[0, 1]`` so unpainted pixels stay ``0`` (no override).
        """
        return self.render(layers, previous=previous, strand=strand, heights=heights, images=images, channel="HM")


def _jagged_points(points, jagged, strand):
    """Subdivide an open cross-strand stroke with deterministic anime comb-tooth serrations."""
    pts = list(points)
    if pts[0][0] > pts[-1][0]:
        pts = pts[::-1]
    u0, v0 = float(pts[0][0]), float(pts[0][1])
    u1, v1 = float(pts[-1][0]), float(pts[-1][1])
    full = [(0.0, v0), *pts, (1.0, v1)]
    us = np.array([p[0] for p in full], dtype=np.float32)
    vs = np.array([p[1] for p in full], dtype=np.float32)
    # Enforce monotonic U for clean 1D interpolation
    order = np.argsort(us, kind="mergesort")
    us, vs = us[order], vs[order]
    sample_u = np.linspace(0.0, 1.0, 48, dtype=np.float32)
    base_v = np.interp(sample_u, us, vs)
    phase = float(strand) * 1.73 + float(u0 + v0) * 6.283185
    teeth = (
        0.55 * np.sin(sample_u * (2.0 * math.pi * 7.0) + phase)
        + 0.30 * np.sin(sample_u * (2.0 * math.pi * 15.0) + phase * 1.7)
        + 0.15 * np.sin(sample_u * (2.0 * math.pi * 23.0) + phase * 0.6)
    )
    amp = float(jagged) * 0.12
    # Taper jaggedness gently at U=0 and U=1 edges so strand boundaries stay clean
    edge_taper = np.sin(sample_u * math.pi)
    mod_v = np.clip(base_v + teeth * amp * (0.35 + 0.65 * edge_taper), 0.005, 0.995)
    return [(float(u), float(v)) for u, v in zip(sample_u, mod_v)]


def _polygon(atlas, points, mode):
    """Even-odd vertical scan conversion preserves zigzags and overhangs in a freehand mark."""
    if mode != "LOOP":
        if points[0][0] > points[-1][0]:
            points = points[::-1]
        edge = float(mode == "TIP")
        points = [(0, points[0][1]), *points, (1, points[-1][1]), (1, edge), (0, edge)]
    # Sample just inside the perimeter, then extend the result into the two-pixel gutter.
    width, height = atlas.width - 4, atlas.height - 4
    xs = np.clip(atlas.u[0, 2:-2], 1e-6, 1 - 1e-6)
    flips = np.zeros((height + 1, width), dtype=np.uint8)
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        if x0 == x1:
            continue
        left, right = np.searchsorted(xs, sorted((x0, x1)))
        if right <= left:
            continue
        y = y0 + (xs[left:right] - x0) * ((y1 - y0) / (x1 - x0))
        rows = np.searchsorted(atlas.v[2:-2, 0], y)
        rows[y >= 1] = height
        flips[rows, np.arange(left, right)] ^= 1
    np.bitwise_xor.accumulate(flips, axis=0, out=flips)
    return np.pad(flips[:-1], 2, mode="edge").astype(np.float32)


def _line(atlas, points, radius, softness):
    mask = np.zeros((atlas.height, atlas.width), dtype=np.float32)
    # Distance to each line segment, restricted to its expanded rectangle. Even sparse samples join.
    for (x, y), (x1, y1) in zip(points, points[1:] or points):
        dx, dy = x1 - x, y1 - y
        a, b = np.searchsorted(atlas.u[0], (min(x, x1) - radius, max(x, x1) + radius))
        c, d = np.searchsorted(atlas.v[:, 0], (min(y, y1) - radius, max(y, y1) + radius))
        u, v = atlas.u[:, a:b] - x, atlas.v[c:d] - y
        t = np.clip((u * dx + v * dy) / max(1e-12, dx * dx + dy * dy), 0, 1)
        distance = np.hypot(u - t * dx, v - t * dy)
        coverage = np.clip((radius - distance) / max(radius * softness, 0.5 / min(atlas.scale)), 0, 1)
        patch = mask[c:d, a:b]
        np.maximum(patch, coverage, out=patch)
    return mask


def _coverage(atlas, mark):
    kind = mark["mode"]
    if kind == "LINE":
        return _line(atlas, mark["points"], mark["radius"], mark["softness"])
    pts = mark["points"]
    jagged = float(mark.get("jagged", 0.0))
    if kind in {"TIP", "ROOT"} and jagged > 1e-4:
        pts = _jagged_points(pts, jagged, mark.get("strand", 0))
    mask = _polygon(atlas, pts, kind)
    start, end = mark["fade_start"], mark["fade_end"]
    if kind in {"TIP", "ROOT"} and (start or end):
        along = mask if kind == "TIP" else mask[::-1]
        first = along.argmax(axis=0)[None, :]
        t = (np.arange(atlas.height, dtype=np.float32)[:, None] - first) / np.maximum(1, atlas.height - 3 - first)
        if start:
            along *= np.clip(t / start, 0, 1)
        if end:
            along *= np.clip((1 - t) / end, 0, 1)
    # A box filter using prefix sums is independent of the requested edge width.
    radius = int(mark["softness"] * min(atlas.scale) * 0.015)
    if radius:
        for axis in (0, 1):
            width = 2 * radius + 1
            pad = [(0, 0), (0, 0)]
            pad[axis] = (radius + 1, radius)
            sums = np.pad(mask, pad, mode="edge").cumsum(axis=axis)
            mask = ((sums[width:] - sums[:-width]) if axis == 0 else
                    (sums[:, width:] - sums[:, :-width])) / width
    return mask


def _rgb_to_hsv_np(rgb):
    """Vectorized float32 RGB [0, 1] -> HSV [0, 1] (zero NaNs)."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    v = maxc
    delta = maxc - minc
    s = np.where(maxc > 1e-7, delta / np.maximum(maxc, 1e-7), 0.0)
    h = np.zeros_like(v)
    nz = delta > 1e-7
    inv_d = np.where(nz, 1.0 / np.maximum(delta, 1e-7), 0.0)
    r_eq = nz & (maxc == r)
    g_eq = nz & (~r_eq) & (maxc == g)
    b_eq = nz & (~r_eq) & (~g_eq)
    h = np.where(r_eq, ((g - b) * inv_d) % 6.0, h)
    h = np.where(g_eq, ((b - r) * inv_d) + 2.0, h)
    h = np.where(b_eq, ((r - g) * inv_d) + 4.0, h)
    h = (h / 6.0) % 1.0
    return np.stack((h, s, v), axis=-1).astype(np.float32)


def _hsv_to_rgb_np(hsv):
    """Vectorized float32 HSV [0, 1] -> RGB [0, 1] (zero NaNs)."""
    h = (hsv[..., 0] % 1.0) * 6.0
    s = np.clip(hsv[..., 1], 0.0, 1.0)
    v = np.clip(hsv[..., 2], 0.0, 1.0)
    i = np.floor(h).astype(np.int32) % 6
    f = h - np.floor(h)
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))
    r = np.select([i == 0, i == 1, i == 2, i == 3, i == 4], [v, q, p, p, t], default=v)
    g = np.select([i == 0, i == 1, i == 2, i == 3, i == 4], [t, v, v, q, p], default=p)
    b = np.select([i == 0, i == 1, i == 2, i == 3, i == 4], [p, p, t, v, v], default=q)
    return np.clip(np.stack((r, g, b), axis=-1), 0.0, 1.0).astype(np.float32)


def _blend_rgb(dst, src, mode):
    """Separable blend modes matching Photoshop / Substance / Blender compositing."""
    if mode == "MULTIPLY":
        return np.clip(dst * src, 0.0, 1.0)
    if mode == "SCREEN":
        return np.clip(1.0 - (1.0 - dst) * (1.0 - src), 0.0, 1.0)
    if mode == "OVERLAY":
        return np.clip(np.where(dst < 0.5, 2.0 * dst * src, 1.0 - 2.0 * (1.0 - dst) * (1.0 - src)), 0.0, 1.0)
    if mode == "ADD":
        return np.clip(dst + src, 0.0, 1.0)
    return src


def _sample_image_tile(img_rgba, atlas):
    """Bilinearly sample an ``(H, W, 4)`` float32 RGBA image onto ``(atlas.height, atlas.width, 4)``."""
    ih, iw = img_rgba.shape[0], img_rgba.shape[1]
    u = np.clip(atlas.u, 0.0, 1.0) * (iw - 1)
    v = np.clip(atlas.v, 0.0, 1.0) * (ih - 1)
    x0 = np.floor(u).astype(np.int32)
    y0 = np.floor(v).astype(np.int32)
    x1 = np.minimum(x0 + 1, iw - 1)
    y1 = np.minimum(y0 + 1, ih - 1)
    fx = (u - x0)[..., None]
    fy = (v - y0)[..., None]
    c00 = img_rgba[y0, x0]
    c10 = img_rgba[y0, x1]
    c01 = img_rgba[y1, x0]
    c11 = img_rgba[y1, x1]
    out = (c00 * (1.0 - fx) + c10 * fx) * (1.0 - fy) + (c01 * (1.0 - fx) + c11 * fx) * fy
    return np.clip(out, 0.0, 1.0).astype(np.float32)


def _tint(color, settings, strand):
    variation = settings["variation"]
    if not variation:
        return np.asarray(color, dtype=np.float32)
    rng = random.Random(settings["seed"] * MAX_STRANDS + strand)
    h, s, v = colorsys.rgb_to_hsv(*color[:3])
    h = (h + rng.uniform(-0.5, 0.5) * variation * settings["hue"]) % 1.0
    v = min(1, v * (1 + rng.uniform(-1, 1) * variation * settings["value"]))
    s = min(1, s * (1 + rng.uniform(-1, 1) * variation * settings["saturation"]))
    return np.array((*colorsys.hsv_to_rgb(h, s, v), color[3]), dtype=np.float32)


_HM_ROLE_VALUES = {"SHADOW": 0.12, "HIGHLIGHT": 0.88, "NEUTRAL": 0.50}


def _composite(atlas, tile, layers, strand, height, *, images=None, channel="COLOR"):
    """Porter-Duff over + blend modes + HSV adjustments in linear premultiplied RGBA."""
    needed = {layer["settings"]["anchor"] for layer in layers}
    anchors = {}
    for layer in layers:
        cfg = layer["settings"]
        ltype = cfg["layer_type"]
        blend = cfg.get("blend_mode", "NORMAL")
        marks = [m for m in layer["marks"] if m["strand"] == strand]
        if not cfg["visible"] or (ltype == "MARKS" and not marks):
            anchors[layer["name"]] = 0.0
            continue
        mask = float(cfg["mask"] == "WHITE")
        if ltype == "ADJUSTMENT":
            for mark in marks:
                weight = _coverage(atlas, mark)
                if mark["target"] in {"HIDE", "REVEAL"}:
                    mask = mask * (1 - weight) + (weight if mark["target"] == "REVEAL" else 0)
            factor = np.asarray(mask * cfg["opacity"] * anchors.get(cfg["anchor"], 1.0), dtype=np.float32)
            dst_a = tile[..., 3]
            has_a = dst_a > 1e-6
            if has_a.any():
                dst_rgb = np.zeros_like(tile[..., :3])
                np.divide(tile[..., :3], dst_a[..., None], out=dst_rgb, where=has_a[..., None])
                if channel == "HM":
                    vs = float(cfg.get("val_scale", 1.0))
                    adj_rgb = np.clip(0.5 + (dst_rgb - 0.5) * vs, 0.0, 1.0)
                else:
                    hsv = _rgb_to_hsv_np(np.clip(dst_rgb, 0.0, 1.0))
                    hsv[..., 0] = (hsv[..., 0] + float(cfg.get("hue_shift", 0.0))) % 1.0
                    hsv[..., 1] = np.clip(hsv[..., 1] * float(cfg.get("sat_scale", 1.0)), 0.0, 1.0)
                    hsv[..., 2] = np.clip(hsv[..., 2] * float(cfg.get("val_scale", 1.0)), 0.0, 1.0)
                    adj_rgb = _hsv_to_rgb_np(hsv)
                w = np.clip(factor, 0.0, 1.0)[..., None]
                out_rgb = dst_rgb * (1.0 - w) + adj_rgb * w
                tile[..., :3] = out_rgb * dst_a[..., None]
            if layer["name"] in needed:
                anchors[layer["name"]] = (dst_a * np.clip(factor, 0.0, 1.0)).copy()
            continue

        src = np.zeros_like(tile)
        if ltype == "IMAGE":
            img_arr = (images or {}).get(cfg.get("image_name") or "")
            if img_arr is not None:
                src[:] = _sample_image_tile(img_arr, atlas)
                src[..., :3] *= src[..., 3:]
            else:
                src[:] = _tint(cfg["color"], cfg, strand)
                src[..., :3] *= src[..., 3:]
        elif ltype != "MARKS":
            src[:] = _tint(cfg["color"], cfg, strand)
            if ltype == "GRADIENT":
                axis = {"STRAND": atlas.v, "ACROSS": atlas.u, "HEIGHT": height}[cfg["axis"]]
                t = np.clip((axis - cfg["start"]) / (cfg["end"] - cfg["start"]), 0, 1)
                src += t[..., None] * (_tint(cfg["end_color"], cfg, strand) - src)
            if channel == "HM":
                lum = 0.2126 * src[..., 0] + 0.7152 * src[..., 1] + 0.0722 * src[..., 2]
                src[..., 0] = src[..., 1] = src[..., 2] = np.clip(lum, 0.0, 1.0)
            src[..., :3] *= src[..., 3:]
        for mark in marks:
            weight = _coverage(atlas, mark)
            if mark["target"] in {"HIDE", "REVEAL"}:
                mask = mask * (1 - weight) + (weight if mark["target"] == "REVEAL" else 0)
            elif mark["target"] == "ERASE":
                src *= 1 - weight[..., None]
            else:
                ink = np.asarray(mark["color"], dtype=np.float32)
                weight *= ink[3]
                src *= 1 - weight[..., None]
                if channel == "HM":
                    base_val = _HM_ROLE_VALUES.get(mark.get("hm_role", "SHADOW"), 0.12)
                    tilt = float(mark.get("tilt", 0.0))
                    val = np.clip(base_val + tilt * (atlas.u - 0.5) * 0.35, 0.0, 1.0)
                    src[..., 0] += weight * val
                    src[..., 1] += weight * val
                    src[..., 2] += weight * val
                else:
                    src[..., :3] += weight[..., None] * ink[:3]
                src[..., 3] += weight
        factor = mask * cfg["opacity"] * anchors.get(cfg["anchor"], 1.0)
        src *= np.asarray(factor, dtype=np.float32)[..., None]
        if layer["name"] in needed:
            anchors[layer["name"]] = src[..., 3].copy()
        if blend == "NORMAL":
            tile *= 1 - src[..., 3:]
            tile += src
        else:
            src_a = src[..., 3:4]
            dst_a = tile[..., 3:4]
            src_rgb = np.zeros_like(src[..., :3])
            dst_rgb = np.zeros_like(tile[..., :3])
            np.divide(src[..., :3], src_a, out=src_rgb, where=src_a > 1e-6)
            np.divide(tile[..., :3], dst_a, out=dst_rgb, where=dst_a > 1e-6)
            blended = _blend_rgb(dst_rgb, src_rgb, blend)
            tile[..., :3] = src_a * ((1.0 - dst_a) * src_rgb + dst_a * blended) + (1.0 - src_a) * tile[..., :3]
            tile[..., 3:4] = src_a + dst_a * (1.0 - src_a)
    np.divide(tile[..., :3], tile[..., 3:], out=tile[..., :3], where=tile[..., 3:] > 0)
