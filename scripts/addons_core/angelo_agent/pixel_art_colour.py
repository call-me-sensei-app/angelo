# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross between Blender's current scene-linear working space and sRGB texture colours."""

import numpy as np
from mathutils import Color

from . import pixel_art_math as pam


def read_pixels(image, width, height):
    """Read straight display RGBA, bottom row first, with the Pencil's native colour conversion."""
    from _bpy import _angelo_texels

    pixels = np.empty((height, width, 4), dtype=np.float32)
    _angelo_texels.read_pixels(image, pixels)
    return pixels


def round_bytes(values):
    """Quantize display values with the same float32 rounding as the sampled-colour histogram."""
    scaled = np.clip(np.asarray(values, dtype=np.float32), 0.0, 1.0)
    scaled *= 255.0
    return np.rint(scaled, out=scaled).astype(np.uint8)


def to_srgb(rgb):
    return tuple(Color(rgb).from_scene_linear_to_srgb())


def from_srgb(rgb):
    return tuple(Color(rgb).from_srgb_to_scene_linear())


def palette_srgb(rgb):
    """A scene-linear swatch as the whole sRGB bytes used by the texture."""
    return tuple(pam.to_bytes(to_srgb(rgb)))


def scene_to_rec709_matrix():
    """Capture the current transform once per pixel operation. None means the primaries already match."""
    basis = np.eye(3, dtype=np.float32)
    # Row-vector multiplication uses one row per converted working-space primary.
    matrix = np.array([tuple(Color(axis).from_scene_linear_to_rec709_linear()) for axis in basis], dtype=np.float32)
    return None if np.array_equal(matrix, basis) else matrix


def rec709_linear(rgb, matrix):
    """Convert a band of RGB into the primaries used by the sRGB transfer."""
    return rgb if matrix is None else rgb @ matrix


def srgb_array(rgb, matrix):
    """Encode a band of straight RGB. Alpha and any upper clamp belong to the caller."""
    return pam.linear_to_srgb(rec709_linear(rgb, matrix))
