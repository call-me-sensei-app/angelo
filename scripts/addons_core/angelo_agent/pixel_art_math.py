# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel art's arithmetic, with no Blender (doc/angelo/pixel_art.rst): palettes, nearest colours, texture sizes,
the Pixel Pencil's texels and lines, and the island snap.

Colours here are display (sRGB) values from 0 to 1, as an sRGB byte image holds them. Distances
between colours are measured in OKLab (Björn Ottosson, 2020: a perceptual space whose Euclidean distance follows
how different two colours look), so a palette keeps the colours a person tells apart, not the ones RGB spreads.
Palette colours are whole bytes over 255, so a painted texel in an 8-bit image reads back as the same colour.
"""

import math

import numpy as np

MIN_COLOURS, MAX_COLOURS = 2, 256
MIN_TEXTURE, MAX_TEXTURE = 16, 4096
FILL = 0.45            # Share of the texture island area is planned to cover: the box packer leaves the rest.
KMEANS_ROUNDS = 24     # Lloyd rounds at most; a palette settles in far fewer on real textures.
DISTANCES = 1 << 22    # Colour-to-palette distances computed at once (32 MiB of float64): bounds the memory.
TEXEL_BATCH = 1 << 18  # Work on a bounded number of texels apart from the input and result.


# --- colour -------------------------------------------------------------------------------------------------------

def srgb_to_linear(rgb):
    rgb = np.asarray(rgb, dtype=np.float64)
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(rgb):
    """Apply the sRGB transfer to linear Rec.709 components."""
    rgb = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, None)
    return np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1.0 / 2.4) - 0.055)


_M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                [0.2119034982, 0.6806995451, 0.1073969566],
                [0.0883024619, 0.2817188376, 0.6299787005]])
_M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                [1.9779984951, -2.4285922050, 0.4505937099],
                [0.0259040371, 0.7827717662, -0.8086757660]])


def oklab(rgb):
    """(..., 3) display colours as OKLab coordinates."""
    lms = srgb_to_linear(rgb) @ _M1.T
    return np.cbrt(lms) @ _M2.T


def to_bytes(rgb):
    """Colours as whole bytes over 255 (what an 8-bit texel stores)."""
    return np.round(np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0) * 255.0) / 255.0


def parse_hex(text):
    """``"#1a2b3c, 445566 ..."`` as a list of (r, g, b) floats; ValueError naming the first bad entry."""
    if not isinstance(text, str):
        raise ValueError("a fixed palette must be text")
    colours = []
    for word in text.replace(",", " ").replace(";", " ").split():
        digits = word[1:] if word.startswith("#") else word
        if len(digits) != 6 or any(c not in "0123456789abcdefABCDEF" for c in digits):
            raise ValueError("%r is not a colour: use six hex digits such as #3a7bd5" % word)
        colours.append(tuple(int(digits[i:i + 2], 16) / 255.0 for i in (0, 2, 4)))
    if len(colours) > MAX_COLOURS:
        raise ValueError("a palette holds at most %d colours" % MAX_COLOURS)
    return colours


def to_hex(rgb):
    return "#%02x%02x%02x" % tuple(int(round(min(max(c, 0.0), 1.0) * 255.0)) for c in rgb[:3])


def palette_from_linear(rgb):
    """Linear Rec.709 as quantized sRGB. Blender RNA colours go through pixel_art_colour."""
    return to_bytes(linear_to_srgb(rgb))


def palette_to_linear(rgb):
    """sRGB bytes as linear Rec.709 components."""
    return srgb_to_linear(rgb)


def texel_keys(rgb):
    """Pack display RGB into 24-bit keys for palette membership and histograms."""
    rgb = np.rint(np.clip(rgb, 0, 1) * 255).astype(np.uint32)
    return (rgb[:, 0] << 16) | (rgb[:, 1] << 8) | rgb[:, 2]


def histogram(pixels, covered):
    """RGB keys and counts under a texel mask, with one packed key per covered texel."""
    keys = np.empty(np.count_nonzero(covered), dtype=np.uint32)
    offset = 0
    for start in range(0, len(pixels), TEXEL_BATCH):
        band = slice(start, start + TEXEL_BATCH)
        packed = texel_keys(pixels[band, :3][covered[band]])
        keys[offset:offset + len(packed)] = packed
        offset += len(packed)
    return np.unique(keys, return_counts=True)


def _closest(lab, centres):
    """Index of the nearest centre (K, 3) for each OKLab point (N, 3), a block at a time: |x - c|^2 =
    |x|^2 - 2 x.c + |c|^2 as an (N, K) table, never an (N, K, 3) one."""
    out = np.empty(len(lab), dtype=np.int64)
    rows = max(1, DISTANCES // max(1, len(centres)))
    norms = (centres ** 2).sum(axis=1)
    for start in range(0, len(lab), rows):
        block = lab[start:start + rows]
        out[start:start + rows] = np.argmin(norms[None, :] - 2.0 * block @ centres.T, axis=1)
    return out


def nearest(colours, palette):
    """For each colour (N, 3), the index of the palette colour (K, 3) that looks closest (OKLab)."""
    colours = np.asarray(colours, dtype=np.float64).reshape(-1, 3)
    return _closest(oklab(colours), oklab(np.asarray(palette, dtype=np.float64).reshape(-1, 3)))


def palette(colours, count):
    """At most ``count`` colours (K, 3, whole bytes) that stand for ``colours`` (N, 3): every distinct colour when
    there are no more than ``count``, else weighted k-means in OKLab. The seeds are chosen farthest first (each
    next seed the colour least like every seed so far, weighted by how many texels carry it), so a small accent
    (an eye, a gem) keeps a colour of its own instead of being averaged away. Deterministic: the same colours
    give the same palette on every run and machine. Ordered darkest first."""
    keys, weights = np.unique(texel_keys(np.asarray(colours, dtype=np.float64).reshape(-1, 3)), return_counts=True)
    return palette_from_histogram(keys, weights, count)


def palette_from_histogram(keys, weights, count):
    if not MIN_COLOURS <= count <= MAX_COLOURS:
        raise ValueError("a palette has %d to %d colours" % (MIN_COLOURS, MAX_COLOURS))
    if not len(keys):
        raise ValueError("there are no colours to build a palette from")
    distinct = np.stack([keys >> 16, (keys >> 8) & 255, keys & 255], axis=1) / 255.0
    if len(distinct) <= count:
        chosen = distinct
    else:
        lab = oklab(distinct)
        weights = weights.astype(np.float64)
        first = int(np.argmin(((lab - np.average(lab, axis=0, weights=weights)) ** 2).sum(axis=1)))
        seeds = [first]
        gap = ((lab - lab[first]) ** 2).sum(axis=1)
        influence = np.sqrt(weights)
        for _ in range(count - 1):
            pick = int(np.argmax(gap * influence))   # sqrt: big areas matter, without drowning accents.
            seeds.append(pick)
            gap = np.minimum(gap, ((lab - lab[pick]) ** 2).sum(axis=1))
        centres = lab[seeds].copy()
        for _ in range(KMEANS_ROUNDS):
            owner = _closest(lab, centres)
            mass = np.bincount(owner, weights=weights, minlength=count)
            moved = centres.copy()
            held = mass > 0   # A seed that lost every colour keeps its place.
            for axis in range(3):
                total = np.bincount(owner, weights=weights * lab[:, axis], minlength=count)
                moved[held, axis] = total[held] / mass[held]
            if np.allclose(moved, centres, atol=1e-7):
                break
            centres = moved
        owner = _closest(lab, centres)
        # Each palette colour is the most common real colour of its cluster: a colour the texture actually has, not
        # an average no texel carries.
        by_cluster = np.lexsort((-weights, owner))   # Each cluster's colours, the most common first.
        firsts = by_cluster[np.r_[True, owner[by_cluster][1:] != owner[by_cluster][:-1]]]
        chosen = np.unique(distinct[firsts], axis=0)
    order = np.argsort(oklab(chosen)[:, 0], kind="stable")
    return chosen[order]


def quantize(colours, colour_palette):
    """Each colour (N, 3) replaced by its nearest palette colour."""
    colour_palette = np.asarray(colour_palette, dtype=np.float64).reshape(-1, 3)
    return colour_palette[nearest(colours, colour_palette)]


# --- texture and UVs -----------------------------------------------------------------------------------------------

def texture_side(surface_area, density, fill=FILL):
    """The smallest power-of-two side (16-4096 px) whose texture holds ``surface_area`` square metres at
    ``density`` px/m with islands covering at most ``fill`` of it; ValueError when 4096 is too small."""
    if not all(math.isfinite(value) and value > 0 for value in (surface_area, density, fill)):
        raise ValueError("surface area, density and fill must be finite and positive")
    needed = math.sqrt(surface_area) * density / math.sqrt(fill)
    if needed > MAX_TEXTURE:
        raise ValueError("%.0f px/m needs a texture over %d px for this surface: lower the density"
                         % (density, MAX_TEXTURE))
    side = MIN_TEXTURE
    while side < needed and side < MAX_TEXTURE:
        side *= 2
    return side


def snap_offset(low_u, low_v, width, height):
    """The smallest move (du, dv) that puts the island's minimum U and V on the texel grid."""
    return ((round(low_u * width) - low_u * width) / width, (round(low_v * height) - low_v * height) / height)


def snap_corners(uvs, width, height):
    """UVs (N, 2) moved to the nearest texel corner: a low-poly or boxy mesh's faces then cover whole texels."""
    uvs = np.asarray(uvs, dtype=np.float64)
    return np.round(uvs * (width, height)) / (width, height)


def texel_centre_bounds(lows, highs, size):
    """Inclusive texel indices in UV bounding boxes, clipped to the image as in the native rasterizer."""
    scale = np.asarray(size, dtype=np.float32)
    first = np.ceil((lows * scale).astype(np.float64) - 0.5)
    last = np.floor((highs * scale).astype(np.float64) - 0.5)
    return np.clip(first, 0, scale).astype(np.int32), np.clip(last, -1, scale - 1).astype(np.int32)


def triangles_cover_near_centres(corners, size):
    """Prove coverage when the centre nearest a triangle's centroid lies strictly inside it."""
    corners = (corners * np.asarray(size, dtype=np.float32)).astype(np.float64)
    centres = np.floor(corners.mean(axis=1)) + 0.5
    in_image = ((centres >= 0.0) & (centres < size)).all(axis=1)
    edges = np.roll(corners, -1, axis=1) - corners
    offsets = centres[:, None, :] - corners
    cross = edges[:, :, 0] * offsets[:, :, 1] - edges[:, :, 1] * offsets[:, :, 0]
    # Leave near-edge decisions to the rasterizer. Bound roundoff in the differences and products for either winding.
    edge_scale = np.abs(edges).max(axis=1)
    offset_scale = np.abs(offsets).max(axis=1)
    roundoff = (edge_scale * offset_scale[:, ::-1]).sum(axis=1) * (8 * np.finfo(np.float64).eps)
    return in_image & ((cross > roundoff[:, None]).all(axis=1) | (cross < -roundoff[:, None]).all(axis=1))


def dilate(rgb, mask, passes, *, in_place=False):
    """``rgb`` (H, W, 3) spread from the texels where ``mask`` is set into their unset neighbours, one ring per pass
    (each new texel copies a set neighbour: left, right, below, above, then the diagonals), so colours stay palette
    colours. In-place dilation writes only where the previous ring's mask was unset."""
    rgb = np.asarray(rgb) if in_place else np.array(rgb)
    mask = np.asarray(mask, dtype=bool)
    shifts = ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))
    height, width = mask.shape
    rows = max(1, TEXEL_BATCH // width)
    for _ in range(passes):
        taken = mask.copy()
        for dy, dx in shifts:
            xs = slice(max(dx, 0), width + min(dx, 0))
            xd = slice(max(-dx, 0), width + min(-dx, 0))
            bottom = height - max(dy, 0)
            for start in range(max(-dy, 0), bottom, rows):
                end = min(start + rows, bottom)
                ys, yd = slice(start + dy, end + dy), slice(start, end)
                dest = taken[yd, xd]
                fill = mask[ys, xs] & ~dest
                rgb[yd, xd][fill] = rgb[ys, xs][fill]
                dest[fill] = True
        mask = taken
    return rgb, mask


def face_densities(uv_areas, world_areas, side):
    """Pixels per metre of each face (0 where a face has no area)."""
    uv_areas, world_areas = np.asarray(uv_areas, dtype=np.float64), np.asarray(world_areas, dtype=np.float64)
    out = np.zeros(len(uv_areas))
    ok = (uv_areas > 0) & (world_areas > 0)
    out[ok] = side * np.sqrt(uv_areas[ok] / world_areas[ok])
    return out


def density_spread(uv_areas, world_areas, side):
    """Low, high and area-weighted mean px/m over faces, ignoring the smallest 1% of the surface at each end (a
    sliver face's px/m is noise, not a texel size anyone sees)."""
    density = face_densities(uv_areas, world_areas, side)
    weights = np.asarray(world_areas, dtype=np.float64)
    ok = density > 0
    if not ok.any():
        return {"low": 0.0, "high": 0.0, "mean": 0.0}
    density, weights = density[ok], weights[ok]
    order = np.argsort(density, kind="stable")   # Ties in the same order on every machine.
    cumulative = np.cumsum(weights[order]) / weights.sum()
    low = density[order][min(np.searchsorted(cumulative, 0.01), len(order) - 1)]
    high = density[order][min(np.searchsorted(cumulative, 0.99), len(order) - 1)]
    return {"low": float(low), "high": float(high), "mean": float(np.average(density, weights=weights))}


# --- the Pixel Pencil ----------------------------------------------------------------------------------------------

def used_bounds(alpha):
    """The rows and columns ``(top, bottom, left, right)`` (half-open) of the texels an (H, W) alpha array uses
    (alpha above zero), or the whole array when none is used: what a preview of the texture shows, so islands packed in
    one part of it are not drawn small beside an empty band (2.2.0 UI/UX audit PX-10)."""
    used = np.asarray(alpha) > 0.0
    rows, columns = np.flatnonzero(used.any(axis=1)), np.flatnonzero(used.any(axis=0))
    if not len(rows):
        return 0, used.shape[0], 0, used.shape[1]
    return int(rows[0]), int(rows[-1]) + 1, int(columns[0]), int(columns[-1]) + 1


def tile_at(uv, *, tiled, repeat):
    """The tile number, the displayed cell's UV origin, and the UV inside it, or None outside the canvas."""
    u, v = uv
    if not (math.isfinite(u) and math.isfinite(v)):
        return None
    column, row = math.floor(u), math.floor(v)
    if tiled:
        if not (0 <= column < 10 and row >= 0):
            return None
        tile = 1001 + column + 10 * row
    else:
        if not repeat and (column or row):
            return None
        tile = 0
    inside = math.nextafter(1.0, 0.0)   # Subtraction just below zero can round the local UV up to 1.
    return tile, (column, row), (min(u - column, inside), min(v - row, inside))


def footprint(cx, cy, size, round_tip=False, *, bounds=None):
    """The texels a brush of ``size`` texels covers, centred on (cx, cy) in texel units (a UV times the image size):
    the size x size block nearest that centre, or the texels of that block whose centres lie inside its circle (a
    quarter texel smaller than the block, so small tips are round rather than square). Clip to (width, height)
    when given, keeping the tip centred at the same place."""
    offset = 0.5 - size / 2
    x0, y0 = math.floor(cx + offset), math.floor(cy + offset)
    xs, ys = range(x0, x0 + size), range(y0, y0 + size)
    if bounds is not None:
        xs = range(max(x0, 0), min(x0 + size, bounds[0]))
        ys = range(max(y0, 0), min(y0 + size, bounds[1]))
    if not round_tip or size <= 2:
        return [(x, y) for y in ys for x in xs]
    # A quarter texel inside the block's circle: a 3-texel tip is a plus, 4 a rounded square, 5 and up a disc.
    centre, radius = (x0 + size / 2, y0 + size / 2), (size / 2 - 0.25) ** 2
    return [(x, y) for y in ys for x in xs
            if (x + 0.5 - centre[0]) ** 2 + (y + 0.5 - centre[1]) ** 2 <= radius + 1e-9]


def outline(texels):
    """The edges (each a pair of texel-corner points) around a set of texels: every texel side no other texel of the
    set shares, so a block draws as its border and a round tip as its stepped edge."""
    texels = set(texels)
    edges = []
    for x, y in texels:
        for (dx, dy), edge in (((0, -1), ((x, y), (x + 1, y))), ((0, 1), ((x, y + 1), (x + 1, y + 1))),
                               ((-1, 0), ((x, y), (x, y + 1))), ((1, 0), ((x + 1, y), (x + 1, y + 1)))):
            if (x + dx, y + dy) not in texels:
                edges.append(edge)
    return edges


def line(a, b):
    """Every texel of the 8-connected line from texel ``a`` to ``b``, both included (Bresenham)."""
    (x0, y0), (x1, y1) = a, b
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    error, points = dx + dy, []
    while True:
        points.append((x0, y0))
        if (x0, y0) == (x1, y1):
            return points
        twice = 2 * error
        if twice >= dy:
            error += dy
            x0 += sx
        if twice <= dx:
            error += dx
            y0 += sy


class PixelPerfect:
    """Keeps a one-texel stroke one texel thick: a texel that only turns a corner between two texels that touch
    diagonally (an L of three) is taken back out, so a hand-drawn line has no doubled steps."""

    def __init__(self):
        self.path = []     # All kept texels on this tile, including completed segments.
        self.counts = {}   # How often each kept texel is in the path: one crossed again is never put back.
        self._start = 0

    def break_path(self):
        """Start fresh corner tracking. Earlier segments still protect their texels from being put back."""
        self._start = len(self.path)

    def add(self, texel):
        """Add the next texel of the stroke; returns (paint, restore): texels to paint and texels to put back."""
        length = len(self.path) - self._start
        if length and self.path[-1] == texel:
            return [], []
        if length >= 2:
            a, b = self.path[-2], self.path[-1]
            diagonal = abs(a[0] - texel[0]) == 1 and abs(a[1] - texel[1]) == 1
            corner = abs(b[0] - a[0]) + abs(b[1] - a[1]) == 1 and abs(b[0] - texel[0]) + abs(b[1] - texel[1]) == 1
            if diagonal and corner:
                self.path[-1] = texel
                self.counts[b] -= 1
                self.counts[texel] = self.counts.get(texel, 0) + 1
                return [texel], ([] if self.counts[b] else [b])
        self.path.append(texel)
        self.counts[texel] = self.counts.get(texel, 0) + 1
        return [texel], []


def edge_islands(vertices, edges, starts, uvs):
    """One label per mesh face. A shared mesh edge connects faces only where both endpoint UVs agree."""
    if not len(starts):
        return np.empty(0, dtype=np.int32)
    vertices, starts, uvs = np.asarray(vertices), np.asarray(starts), np.asarray(uvs)
    ends = np.append(starts[1:], len(vertices))
    corners = np.arange(len(vertices))
    following = corners + 1
    following[ends - 1] = starts
    forward = vertices < vertices[following]
    first = np.where(forward, corners, following)
    last = np.where(forward, following, corners)

    # Canonicalize the endpoints by mesh vertex, including when faces traverse the edge in opposite directions.
    # Float64 holds the UVs and every int32 mesh edge index exactly.
    keys = np.column_stack((np.asarray(edges, dtype=np.float64), uvs[first], uvs[last]))
    _, anchors, groups = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    faces = np.repeat(np.arange(len(starts)), ends - starts)
    peers = faces[anchors[groups.reshape(-1)]]
    shared = faces != peers

    parents = list(range(len(starts)))
    ranks = [0] * len(parents)

    def root(face):
        while parents[face] != face:
            parents[face] = parents[parents[face]]
            face = parents[face]
        return face

    for face, peer in zip(faces[shared].tolist(), peers[shared].tolist()):
        left, right = root(face), root(peer)
        if left != right:
            if ranks[left] < ranks[right]:
                left, right = right, left
            parents[right] = left
            ranks[left] += ranks[left] == ranks[right]
    return np.asarray([root(i) for i in range(len(parents))], dtype=np.int32)
