# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals from a person's own pictures, the parts that need no Blender (doc/angelo/decals.rst, "Your own pictures").

A picture becomes a decal through two choices, both stored on the decal (and the picture's defaults on the image):

* its **use**: ``COLOR`` (a sign: the picture's colours), ``RELIEF`` (its brightness is a height: raised where light),
  ``NORMAL_MAP`` (it is a tangent-space normal map already) or ``MASK`` (a material shown through its shape);
* its **mask**, where it shows: ``ALPHA`` (its transparency), ``LUMINANCE`` (the light parts), ``DARK`` (the dark parts,
  as ink on paper), ``NONE`` (the whole picture) or ``AUTO``, decided from the picture once (``detect``).

``detect`` reads a small sample of the picture (block averages of the buffer Blender holds): transparency it really
uses means ALPHA; else a plain border (one even tone round the edge, light or dark) with something unlike it inside is a background,
so the other tone shows, through levels taken from the picture (the background's tone fully clear, the darkest or
lightest 2% fully shown); else (a photograph, a flat swatch) the whole picture. It also says when a picture reads as a
normal map (``looks_normal``).

**One tone, everywhere.** Detection, the card's previews and the decal's material compute where a picture shows the
same way (``tone``): from the scene-linear colour the material's Image Texture gives (a byte picture's stored sRGB is
decoded with the sRGB curve, ``srgb_to_linear``; a float or data picture is taken as stored), clamped to 0-1 per
channel, brought to display tone by the 1/2.2 power, weighted by Rec. 709 (``WEIGHTS``), mapped through the levels
and multiplied by alpha (``decal_material._shown`` builds the same nodes).

Sizes keep one **pixel density** for a whole batch, so pictures placed together keep their relative sizes; by default
a 1,024-pixel side is a tenth of the host's diagonal, the batch scaled as one to fit between ``SMALLEST`` and
``LARGEST`` of it.
"""

import math

from . import lazy_import

np = lazy_import.module("numpy", globals(), "np")   # The registry's bare-python import (lazy_import).

USES = ("COLOR", "RELIEF", "NORMAL_MAP", "MASK")
KIND_OF_USE = {"COLOR": "IMAGE", "RELIEF": "NORMAL", "NORMAL_MAP": "NORMAL", "MASK": "MATERIAL"}
MASKS = ("AUTO", "ALPHA", "LUMINANCE", "DARK", "NONE")
RELIEF_MASKS = ("AUTO", "ALPHA", "NONE")   # A relief shows where its own transparency says; brightness is its height.
EXTENSIONS = (".png", ".jpg", ".jpeg", ".exr")
REFERENCE_PIXELS = 1024    # A side of this many pixels is ...
REFERENCE_SHARE = 0.1      # ... this share of the host's diagonal, by default (the library's own default size).
SMALLEST, LARGEST = 0.02, 0.5   # A default batch's longest sides fit between these shares of the host's diagonal.
SAMPLE = 64                # ``detect`` reads a copy this many pixels on its longer side.
USED_ALPHA = 0.005         # Share of pixels under ``OPAQUE`` for a picture's transparency to count as used.
OPAQUE = 0.98
PLAIN_BORDER = 0.06        # A border whose tone varies less than this (standard deviation) is a plain background.
LIGHT_BACKGROUND, DARK_BACKGROUND = 0.6, 0.4
USED_FOREGROUND = 0.005    # Share of pixels unlike a plain border for it to count as a background (else a swatch).
FOREGROUND_STEP = 0.15     # ... unlike: this far in tone from the border, or four of its spreads.
NORMAL_LENGTH = (0.55, 1.15)   # A normal map's decoded vectors: unit length, shortened by filtering (a scaled copy
NORMAL_SHARE = 0.95        # averages neighbours), in this share of its covered pixels.
COVERED = 0.5              # Pixels at least this opaque are what a normal map's test reads.
WEIGHTS = (0.2126, 0.7152, 0.0722)   # Rec. 709 luminance, here and in the material.
FIT_SHARE = 0.7            # A default set's layout fits within this share of the host's diagonal.
RELIEF_HEIGHT = 0.04       # A relief picture's full height in image units (the library's relief: decal_art.RELIEF).
MAX_RELIEF_PIXELS = 2048   # A relief's normal map is made at most this many pixels on its longer side.


def srgb_to_linear(values):
    """The sRGB curve: stored (encoded) values to linear, as Blender decodes an sRGB byte picture."""
    values = np.asarray(values, dtype=np.float32)
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4).astype(np.float32)


def shrink(pixels, target):
    """``pixels`` averaged down to ``target`` (width, height): each output pixel the mean of its source block."""
    height, width = pixels.shape[:2]
    if (width, height) == tuple(target):   # Full size: the pixels themselves, no reduction.
        return np.ascontiguousarray(pixels, dtype=np.float32)
    rows = (np.arange(target[1] + 1) * height // target[1])
    cols = (np.arange(target[0] + 1) * width // target[0])
    summed = np.add.reduceat(np.add.reduceat(pixels, rows[:-1], axis=0), cols[:-1], axis=1)
    counts = np.outer(np.diff(rows), np.diff(cols))[..., None]
    return (summed / counts).astype(np.float32)


def is_signed(stored):
    """Whether a picture stores signed vectors (negative values) where it is covered (alpha at least ``COVERED``; all
    of it when nothing is): the pixels normal detection reads (``looks_normal``), so transparent padding never
    decides it."""
    covered = stored[..., 3] >= COVERED
    values = stored[covered][:, :3] if covered.any() else stored[..., :3]
    return bool(values.size) and bool(values.min() < -0.01)


def to_scene(stored, how, premul=False):
    """Stored values as the material's Image Texture gives them with its Alpha in use (scene-linear, colour divided
    by alpha when stored premultiplied), alpha unchanged."""
    rgb = stored[..., :3]
    if premul:
        alpha = stored[..., 3:]
        rgb = np.where(alpha > 1e-6, rgb / np.maximum(alpha, 1e-6), 0.0)
    if how == "srgb":
        rgb = srgb_to_linear(rgb)
    return np.concatenate((rgb, stored[..., 3:]), axis=-1).astype(np.float32)


def tone(linear_rgb):
    """Perceived brightness 0-1 of scene-linear RGB, as the material computes it: each channel clamped to 0-1, to
    display tone by the 1/2.2 power, weighted by Rec. 709."""
    rgb = np.clip(np.asarray(linear_rgb, dtype=np.float32), 0.0, 1.0) ** (1 / 2.2)
    return rgb[..., 0] * WEIGHTS[0] + rgb[..., 1] * WEIGHTS[1] + rgb[..., 2] * WEIGHTS[2]


def _border(values):
    return np.concatenate((values[:2].ravel(), values[-2:].ravel(), values[:, :2].ravel(), values[:, -2:].ravel()))


def detect(rgba):
    """``(mask, levels)`` for a picture's small copy (``(h, w, 4)`` scene-linear floats, Blender's rows): the mode
    AUTO means, and the tone range ``(low, high)`` its LUMINANCE or DARK mask maps to clear-to-shown."""
    rgba = np.asarray(rgba, dtype=np.float32)
    alpha = rgba[..., 3]
    if np.mean(alpha < OPAQUE) > USED_ALPHA:
        return "ALPHA", (0.0, 1.0)
    light = tone(rgba[..., :3])
    border = _border(light)
    mean, spread = float(border.mean()), float(border.std())
    unlike = np.mean(np.abs(light - mean) > max(FOREGROUND_STEP, 4 * spread))
    if unlike <= USED_FOREGROUND:   # Nothing stands out from the border: a swatch or a plain picture shows whole.
        return "NONE", (0.0, 1.0)
    if spread < PLAIN_BORDER and mean > LIGHT_BACKGROUND:      # Ink on paper: the dark parts show.
        high = max(mean - 2 * spread - 0.04, 0.1)
        low = min(float(np.percentile(light, 2)), high - 0.1)
        return "DARK", (max(low, 0.0), high)
    if spread < PLAIN_BORDER and mean < DARK_BACKGROUND:       # Light on black: the light parts show.
        low = min(mean + 2 * spread + 0.04, 0.9)
        high = max(float(np.percentile(light, 98)), low + 0.1)
        return "LUMINANCE", (low, min(high, 1.0))
    return "NONE", (0.0, 1.0)


def looks_normal(stored):
    """Whether a picture reads as a tangent-space normal map, from its stored values (``(h, w, 4)``, never colour
    converted): what defines one at any steepness, over its covered pixels: nearly every one decodes (2 x value - 1,
    or as stored when it holds negative values, a signed float map) to a vector of about unit length (a scaled copy
    shortens them where it averages) facing out (z > 0), the sideways parts averaging round zero and the whole facing
    mostly outward."""
    stored = np.asarray(stored, dtype=np.float32)
    covered = stored[stored[..., 3] >= COVERED][:, :3] if stored.shape[-1] == 4 else stored.reshape(-1, 3)
    if len(covered) < max(16, 0.1 * stored[..., 0].size):
        return False
    vectors = covered if covered.min() < -0.01 else covered * 2.0 - 1.0
    length = np.linalg.norm(vectors, axis=1)
    unit = np.mean((length > NORMAL_LENGTH[0]) & (length < NORMAL_LENGTH[1]))
    outward = np.mean(vectors[:, 2] > 0.0)
    direction = vectors / np.maximum(length, 1e-6)[:, None]
    mean = direction.mean(axis=0)
    return bool(unit > NORMAL_SHARE and outward > NORMAL_SHARE and abs(mean[0]) < 0.25 and abs(mean[1]) < 0.25
                and mean[2] > 0.5)


def resolve_mask(mask, use, detected, has_alpha):
    """The mask a decal draws with: ``mask`` as asked, AUTO resolved (``detected`` for colour and material uses; the
    picture's transparency, when it has some, for reliefs)."""
    if use in ("RELIEF", "NORMAL_MAP"):
        if mask == "AUTO":
            return "ALPHA" if has_alpha else "NONE"
        return mask
    return detected if mask == "AUTO" else mask


def check_choice(use, mask):
    """The first thing wrong with a use and mask, or ""."""
    if use not in USES:
        return "use must be one of %s" % ", ".join(USES)
    if mask not in MASKS:
        return "mask must be one of %s" % ", ".join(MASKS)
    if use in ("RELIEF", "NORMAL_MAP") and mask not in RELIEF_MASKS:
        return "a %s decal is masked by ALPHA or NONE (its brightness is its relief)" % use.lower()
    return ""


def relief_normals(rgba, strength=RELIEF_HEIGHT):
    """A tangent-space normal map (RGBA, data values, OpenGL green up, as the library's: ``decal_art.normal_map``) of
    a picture (scene-linear) whose brightness is height, transparent parts flat; its alpha is the picture's. A
    picture one pixel across has no slope that way."""
    rgba = np.asarray(rgba, dtype=np.float32)
    alpha = np.clip(rgba[..., 3], 0.0, 1.0)
    height = tone(rgba[..., :3]) * alpha * strength
    pixel = 1.0 / max(rgba.shape[0], 1)
    dy = np.gradient(height, pixel, axis=0) if height.shape[0] > 1 else np.zeros_like(height)
    dx = np.gradient(height, pixel, axis=1) if height.shape[1] > 1 else np.zeros_like(height)
    normal = np.stack((-dx, -dy, np.ones_like(height)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    return np.concatenate((normal * 0.5 + 0.5, alpha[..., None]), axis=-1).astype(np.float32)


def relief_resolution(width, height):
    """The normal map's size for a relief picture: its own, the longer side at most ``MAX_RELIEF_PIXELS``."""
    scale = min(1.0, MAX_RELIEF_PIXELS / max(width, height, 1))
    return max(1, round(width * scale)), max(1, round(height * scale))


def natural_sizes(pixels, diagonal, density=0.0):
    """Width and height in metres of each of a batch of pictures (``[(width px, height px), ...]``) at one pixel
    density: ``density`` pixels a metre, or (0) by default a ``REFERENCE_PIXELS`` side at ``REFERENCE_SHARE`` of the
    host's ``diagonal``, the whole batch then scaled as one so its longest sides fit between ``SMALLEST`` and
    ``LARGEST`` of the diagonal."""
    if not pixels:
        return []
    if density > 0:
        return [(w / density, h / density) for w, h in pixels]
    diagonal = max(float(diagonal), 1e-4)
    auto = REFERENCE_PIXELS / (REFERENCE_SHARE * diagonal)
    sizes = [(w / auto, h / auto) for w, h in pixels]
    longest = max(max(size) for size in sizes)
    shortest = min(max(size) for size in sizes)
    scale = 1.0
    if longest > LARGEST * diagonal:
        scale = LARGEST * diagonal / longest
    elif shortest < SMALLEST * diagonal:   # LARGEST wins when a batch's sides differ too much to meet both.
        scale = min(SMALLEST * diagonal / shortest, LARGEST * diagonal / longest)
    return [(w * scale, h * scale) for w, h in sizes]


def auto_rows(count):
    """Rows for a set laid out without asking: as near a square grid as its count allows."""
    return max(1, round(math.sqrt(count)))


def fit_set(sizes, offsets, diagonal):
    """A default set's sizes and offsets scaled as one so the whole layout spans at most ``FIT_SHARE`` of the host's
    diagonal (a set of large pictures would hang off its host)."""
    if not sizes:
        return sizes, offsets
    left = min(u - w / 2 for (u, _v), (w, _h) in zip(offsets, sizes))
    right = max(u + w / 2 for (u, _v), (w, _h) in zip(offsets, sizes))
    low = min(v - h / 2 for (_u, v), (_w, h) in zip(offsets, sizes))
    high = max(v + h / 2 for (_u, v), (_w, h) in zip(offsets, sizes))
    span = max(right - left, high - low)
    scale = min(1.0, FIT_SHARE * max(float(diagonal), 1e-4) / max(span, 1e-12))
    return [(w * scale, h * scale) for w, h in sizes], [(u * scale, v * scale) for u, v in offsets]


def fit(size, box):
    """``size`` (w, h) scaled to fit inside ``box`` (w, h), keeping its shape."""
    scale = min(box[0] / size[0], box[1] / size[1])
    return size[0] * scale, size[1] * scale


def set_offsets(sizes, rows, offset=(0.0, 0.0), spacing=(0.0, 0.0)):
    """Each picture's centre in the surface frame (metres) for a set laid out in reading order: ``rows`` rows, the
    first at the top, each row centred on ``offset``. Neighbours are
    ``spacing`` apart centre to centre, or (0) a tenth of the tallest picture apart edge to edge. The rows hold as
    equal counts as they can (the first ones one more)."""
    count = len(sizes)
    if not count:
        return []
    rows = max(1, min(int(rows), count))
    tallest = max(h for _w, h in sizes)
    gap = tallest * 0.1
    step_v = spacing[1] or tallest + gap
    centres = []
    counts = [count // rows + (1 if row < count % rows else 0) for row in range(rows)]   # Exactly ``rows`` rows.
    starts = [sum(counts[:row]) for row in range(rows)]
    lines = [sizes[start:start + n] for start, n in zip(starts, counts)]
    for row, line in enumerate(lines):
        if spacing[0]:
            us = [k * spacing[0] for k in range(len(line))]
        else:
            us, edge = [], 0.0
            for k, (w, _h) in enumerate(line):
                us.append(edge + w / 2)
                edge += w + gap
        middle = (us[0] - line[0][0] / 2 + us[-1] + line[-1][0] / 2) / 2 if not spacing[0] else (us[0] + us[-1]) / 2
        v = offset[1] + ((len(lines) - 1) / 2 - row) * step_v
        centres.extend((offset[0] + u - middle, v) for u in us)
    return centres
