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

    def render(self, layers, *, previous=None, strand=None, heights=None):
        """Reuse a private copy of the previous pixels only for edits confined to one strand."""
        self._bound_work(layers)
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
            _composite(self, tile, layers, strand, height)
        return result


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
    mask = _polygon(atlas, mark["points"], kind)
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


def _composite(atlas, tile, layers, strand, height):
    """Porter-Duff over in linear premultiplied RGBA. Anchors use effective layer alpha."""
    needed = {layer["settings"]["anchor"] for layer in layers}
    anchors = {}
    for layer in layers:
        cfg = layer["settings"]
        marks = [m for m in layer["marks"] if m["strand"] == strand]
        if not cfg["visible"] or (cfg["layer_type"] == "MARKS" and not marks):
            anchors[layer["name"]] = 0.0
            continue
        src = np.zeros_like(tile)
        if cfg["layer_type"] != "MARKS":
            src[:] = _tint(cfg["color"], cfg, strand)
            if cfg["layer_type"] == "GRADIENT":
                axis = {"STRAND": atlas.v, "ACROSS": atlas.u, "HEIGHT": height}[cfg["axis"]]
                t = np.clip((axis - cfg["start"]) / (cfg["end"] - cfg["start"]), 0, 1)
                src += t[..., None] * (_tint(cfg["end_color"], cfg, strand) - src)
            src[..., :3] *= src[..., 3:]
        mask = float(cfg["mask"] == "WHITE")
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
                src[..., :3] += weight[..., None] * ink[:3]
                src[..., 3] += weight
        factor = mask * cfg["opacity"] * anchors.get(cfg["anchor"], 1.0)
        src *= np.asarray(factor, dtype=np.float32)[..., None]
        if layer["name"] in needed:
            anchors[layer["name"]] = src[..., 3].copy()
        tile *= 1 - src[..., 3:]
        tile += src
    np.divide(tile[..., :3], tile[..., 3:], out=tile[..., :3], where=tile[..., 3:] > 0)
