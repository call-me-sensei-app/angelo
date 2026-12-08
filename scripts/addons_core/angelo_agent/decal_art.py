# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decal library's artwork, drawn when it is used: original shapes from signed distances, no files. No Blender.

Contract: doc/angelo/decals.rst, "The library". Every image is drawn here from geometry (signed distance fields with a
one-pixel anti-aliased edge, value noise for wear), so the library ships no image files, the art is Angelo's own, and
any resolution is sharp. Arrays are Blender's pixel order: row 0 is the bottom, ``(height, width, 4)`` float RGBA.

* ``normal`` items draw a height field; ``normal_map`` turns it into a tangent-space normal map (OpenGL: green up, as
  Blender's Normal Map node reads it) whose alpha is where the relief is.
* ``image`` items draw colour and alpha (sRGB-encoded colour, as an image texture stores it).
* ``mask`` items draw only alpha, for a material decal.
"""

import math

import numpy as np

YELLOW, BLACK, WHITE, RED = (0.96, 0.75, 0.05), (0.03, 0.03, 0.03), (0.95, 0.95, 0.93), (0.80, 0.07, 0.06)


def grid(width, height):
    """Pixel centres in the image's own units: x in [-aspect/2, aspect/2], y in [-0.5, 0.5] (row 0 at the bottom),
    and one pixel's size in those units."""
    aspect = width / height
    xs = ((np.arange(width) + 0.5) / width * aspect - aspect / 2).astype(np.float32)   # float32: half the memory
    ys = ((np.arange(height) + 0.5) / height - 0.5).astype(np.float32)                  # traffic, the same art.
    x, y = np.meshgrid(xs, ys)
    return x, y, 1.0 / height


def fill(distance, pixel):
    """Coverage of the inside of a signed distance (negative inside), anti-aliased over one pixel."""
    return np.clip(0.5 - distance / pixel, 0.0, 1.0)


def box(x, y, half_w, half_h, radius=0.0):
    qx, qy = np.abs(x) - half_w + radius, np.abs(y) - half_h + radius
    return np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - radius


def circle(x, y, radius):
    return np.hypot(x, y) - radius


def segment(x, y, a, b, width):
    ax, ay = a
    bx, by = b
    px, py, dx, dy = x - ax, y - ay, bx - ax, by - ay
    t = np.clip((px * dx + py * dy) / max(dx * dx + dy * dy, 1e-12), 0.0, 1.0)
    return np.hypot(px - dx * t, py - dy * t) - width / 2


def polygon(x, y, points):
    """Signed distance to a convex or concave simple polygon (crossing count for the sign)."""
    distance = np.full(x.shape, np.inf)
    inside = np.zeros(x.shape, dtype=bool)
    count = len(points)
    for i in range(count):
        a, b = points[i], points[(i + 1) % count]
        distance = np.minimum(distance, segment(x, y, a, b, 0.0))
        crosses = ((a[1] > y) != (b[1] > y)) & (x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1] + 1e-30) + a[0])
        inside ^= crosses
    return np.where(inside, -distance, distance)


def regular(sides, radius, angle=0.0):
    return [(radius * math.cos(angle + 2 * math.pi * k / sides), radius * math.sin(angle + 2 * math.pi * k / sides))
            for k in range(sides)]


def noise(x, y, scale, seed, octaves=4):
    """Fractal value noise in [0, 1], smooth, deterministic for a seed."""
    rng = np.random.default_rng(seed)
    total, weight, amplitude = np.zeros(x.shape), 0.0, 1.0
    for octave in range(octaves):
        cells = int(scale * 2 ** octave) + 2
        table = rng.random((cells + 1, cells + 1))
        gx = (x - x.min()) / max(np.ptp(x), 1e-12) * (cells - 1)
        gy = (y - y.min()) / max(np.ptp(y), 1e-12) * (cells - 1)
        ix, iy = np.floor(gx).astype(int), np.floor(gy).astype(int)
        fx, fy = gx - ix, gy - iy
        fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
        top = table[iy, ix] * (1 - fx) + table[iy, ix + 1] * fx
        bottom = table[iy + 1, ix] * (1 - fx) + table[iy + 1, ix + 1] * fx
        total += (top * (1 - fy) + bottom * fy) * amplitude
        weight += amplitude
        amplitude *= 0.5
    return total / weight


def smooth(edge0, edge1, value):
    t = np.clip((value - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


# -- height fields (normal items): 0 is the host's surface, positive raised, negative sunk; alpha where it acts ----
def groove(distance, width):
    """A rounded groove ``width`` wide along the zero set of an unsigned distance."""
    return -np.cos(np.clip(distance / (width / 2), -1.0, 1.0) * math.pi / 2) * (np.abs(distance) < width / 2)


def bevelled(distance, bevel):
    """A plateau inside a signed distance with a ``bevel``-wide chamfer at its rim."""
    return np.clip(-distance / bevel, 0.0, 1.0)


def _panel_line(x, y, px):
    return groove(np.abs(y), 0.28), fill(np.abs(y) - 0.3, px)


def _panel_corner(x, y, px):
    """An L-shaped groove that turns with a rounded corner: down the left, along the bottom."""
    edge, radius = -0.3, 0.25
    cx = cy = edge + radius
    distance = np.minimum(segment(x, y, (edge, 0.5), (edge, cy), 0.0), segment(x, y, (cx, edge), (0.5, edge), 0.0))
    arc = np.where((x <= cx) & (y <= cy), np.abs(np.hypot(x - cx, y - cy) - radius), np.inf)
    distance = np.minimum(distance, arc)
    return groove(distance, 0.06), fill(distance - 0.07, px)


def _panel_inset(x, y, px):
    outline = np.abs(box(x, y, 0.42, 0.42, 0.08))
    return groove(outline, 0.05), fill(box(x, y, 0.47, 0.47, 0.1), px)


def _hatch(x, y, px):
    ring = groove(np.abs(circle(x, y, 0.42)), 0.05)
    inner = groove(np.abs(circle(x, y, 0.3)), 0.025)
    handle = -0.4 * bevelled(box(x, y, 0.18, 0.035, 0.03), 0.02)
    return ring + inner + handle, fill(circle(x, y, 0.47), px)


def _bolt_hex(x, y, px):
    washer = 0.35 * bevelled(circle(x, y, 0.46), 0.04)
    head = bevelled(polygon(x, y, regular(6, 0.36, math.pi / 6)), 0.06)
    return np.maximum(washer, 0.35 + 0.65 * head * (head > 0)) * (washer > 0), fill(circle(x, y, 0.48), px)


def _dome(x, y, radius):
    r = np.hypot(x, y) / radius
    return np.sqrt(np.clip(1.0 - r * r, 0.0, 1.0))


def _screw_slot(x, y, px):
    return _dome(x, y, 0.45) * 0.8 - 0.7 * bevelled(box(x, y, 0.32, 0.05, 0.02), 0.03), fill(circle(x, y, 0.47), px)


def _screw_cross(x, y, px):
    cross = np.minimum(box(x, y, 0.26, 0.05, 0.02), box(x, y, 0.05, 0.26, 0.02))
    return _dome(x, y, 0.45) * 0.8 - 0.7 * bevelled(cross, 0.03), fill(circle(x, y, 0.47), px)


def _rivet(x, y, px):
    return _dome(x, y, 0.4), fill(circle(x, y, 0.45), px)


def _vent(x, y, px):
    height = np.zeros(x.shape)
    for k in range(5):
        slot = box(x - (k - 2) * 0.19, y, 0.055, 0.36, 0.055)
        height = np.minimum(height, -bevelled(slot, 0.03))
    return height, fill(box(x, y, 0.98, 0.47, 0.05), px)


def _grip(x, y, px):
    height = np.zeros(x.shape)
    for k in range(7):
        height = np.maximum(height, bevelled(box(x - (k - 3) * 0.26, y, 0.06, 0.42, 0.06), 0.05))
    return height, fill(box(x, y, 0.98, 0.47, 0.05), px)


NORMAL = {"panel_line": _panel_line, "panel_corner": _panel_corner, "panel_inset": _panel_inset, "hatch": _hatch,
          "bolt_hex": _bolt_hex, "screw_slot": _screw_slot, "screw_cross": _screw_cross, "rivet": _rivet,
          "vent": _vent, "grip": _grip}


def normal_map(height, alpha, pixel, strength):
    """A tangent-space normal map (RGBA, linear) of a height field: ``strength`` is the relief's height in image
    units (1 = the image's height), so slopes keep their angle at any resolution."""
    dy, dx = np.gradient(height * strength, pixel)
    normal = np.stack((-dx, -dy, np.ones_like(height)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    return np.concatenate((normal * 0.5 + 0.5, alpha[..., None]), axis=-1)


# -- colour items (image decals) -----------------------------------------------------------------------------
def _layer(rgba, colour, coverage):
    """Paint ``colour`` over ``rgba`` where ``coverage`` (0-1)."""
    a = coverage[..., None]
    rgba[..., :3] = rgba[..., :3] * (1 - a) + np.asarray(colour) * a
    rgba[..., 3] = np.maximum(rgba[..., 3], coverage)


def _canvas(x):
    return np.zeros(x.shape + (4,))


def _hazard_stripes(x, y, px):
    rgba = _canvas(x)
    band = box(x, y, 1.98, 0.47, 0.02)
    _layer(rgba, BLACK, fill(band, px))
    stripes = np.mod(x + y, 0.5) < 0.25
    _layer(rgba, YELLOW, fill(box(x, y, 1.94, 0.43, 0.01), px) * stripes)
    return rgba


def _triangle_sign(x, y, px):
    rgba = _canvas(x)
    outer = regular(3, 0.56, math.pi / 2)
    outer = [(a, b - 0.12) for a, b in outer]
    _layer(rgba, BLACK, fill(polygon(x, y, outer) - 0.025, px))
    inner = [(a * 0.8, (b + 0.12) * 0.8 - 0.12) for a, b in outer]
    _layer(rgba, YELLOW, fill(polygon(x, y, inner) - 0.01, px))
    return rgba


def _warning_sign(x, y, px):
    rgba = _triangle_sign(x, y, px)
    _layer(rgba, BLACK, fill(segment(x, y, (0.0, 0.14), (0.0, -0.06), 0.07), px))
    _layer(rgba, BLACK, fill(circle(x, y + 0.17, 0.042), px))
    return rgba


def _voltage_sign(x, y, px):
    rgba = _triangle_sign(x, y, px)
    bolt = [(0.04, 0.2), (-0.1, -0.02), (0.0, -0.02), (-0.05, -0.24), (0.11, 0.02), (0.01, 0.02), (0.08, 0.2)]
    _layer(rgba, BLACK, fill(polygon(x, y, bolt), px))
    return rgba


def _arrow(x, y, px):
    rgba = _canvas(x)
    shape = [(-0.95, -0.14), (0.35, -0.14), (0.35, -0.4), (0.95, 0.0), (0.35, 0.4), (0.35, 0.14), (-0.95, 0.14)]
    _layer(rgba, WHITE, fill(polygon(x, y, shape), px))
    return rgba


def _chevrons(x, y, px):
    rgba = _canvas(x)
    for k in range(3):
        cx = (k - 1) * 0.55
        shape = [(cx - 0.35, 0.42), (cx - 0.12, 0.42), (cx + 0.3, 0.0), (cx - 0.12, -0.42), (cx - 0.35, -0.42),
                 (cx + 0.07, 0.0)]
        _layer(rgba, YELLOW, fill(polygon(x, y, shape), px))
    return rgba


def _no_entry(x, y, px):
    rgba = _canvas(x)
    _layer(rgba, RED, fill(circle(x, y, 0.47), px))
    _layer(rgba, WHITE, fill(box(x, y, 0.32, 0.08, 0.02), px))
    return rgba


def _target(x, y, px):
    rgba = _canvas(x)
    for k, colour in enumerate((RED, WHITE, RED, WHITE, RED)):
        _layer(rgba, colour, fill(circle(x, y, 0.47 - k * 0.09), px))
    return rgba


def _marker(x, y, px):
    rgba = _canvas(x)
    ring = np.abs(circle(x, y, 0.3)) - 0.025
    cross = np.minimum(segment(x, y, (-0.46, 0), (0.46, 0), 0.04), segment(x, y, (0, -0.46), (0, 0.46), 0.04))
    _layer(rgba, BLACK, fill(np.minimum(ring, cross) - 0.02, px))
    _layer(rgba, WHITE, fill(np.minimum(ring, cross), px))
    return rgba


IMAGE = {"hazard_stripes": _hazard_stripes, "warning_sign": _warning_sign, "voltage_sign": _voltage_sign,
         "arrow": _arrow, "chevrons": _chevrons, "no_entry": _no_entry, "target": _target, "marker": _marker}


# -- masks (material decals) ---------------------------------------------------------------------------------
def _soft_blob(x, y, seed, edge):
    r = np.hypot(x, y) / 0.5
    return smooth(1.0, 0.55, r + (noise(x, y, 4, seed) - 0.5) * edge)


def _scuffs(x, y, px):
    streak = noise(x * 0.4, y * 3.0, 6, 11)
    return smooth(0.55, 0.75, streak) * _soft_blob(x, y, 12, 0.5)


def _rust_patch(x, y, px):
    return smooth(0.35, 0.6, noise(x, y, 5, 21) * _soft_blob(x, y, 22, 0.9) * 1.6)


def _paint_chips(x, y, px):
    return (noise(x, y, 9, 31, octaves=3) > 0.62).astype(float) * _soft_blob(x, y, 32, 0.6)


def _grime_streaks(x, y, px):
    streaks = noise(x * 3.0, y * 0.25, 8, 41)
    fade = smooth(-0.5, 0.45, y)
    return np.clip(smooth(0.45, 0.8, streaks) * fade * 1.3, 0.0, 1.0) * fill(box(x, y, 0.49, 0.49), px)


def _stain(x, y, px):
    return _soft_blob(x, y, 51, 0.7) * (0.6 + 0.4 * noise(x, y, 6, 52))


MASK = {"scuffs": _scuffs, "rust_patch": _rust_patch, "paint_chips": _paint_chips, "grime_streaks": _grime_streaks,
        "stain": _stain}

RELIEF = 0.04   # A normal decal's relief height in image units: a groove 4% of the decal's height deep.


def draw(item_id, width, height):
    """The RGBA pixels of a library item at ``width`` x ``height`` (Blender's row order, float)."""
    x, y, px = grid(width, height)
    if item_id in NORMAL:
        relief, alpha = NORMAL[item_id](x, y, px)
        return normal_map(relief, alpha, px, RELIEF)
    if item_id in IMAGE:
        rgba = IMAGE[item_id](x, y, px)
        return np.clip(rgba, 0.0, 1.0)
    if item_id in MASK:
        alpha = np.clip(MASK[item_id](x, y, px), 0.0, 1.0)
        return np.concatenate((np.ones(alpha.shape + (3,)), alpha[..., None]), axis=-1)
    raise KeyError(item_id)
