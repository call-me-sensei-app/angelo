# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The marker modal's drawing pieces: a filled disc, a label on the overlay's fill, the hint wrapped at its keys."""

import bpy
import numpy as np


def scale():
    return max(0.5, min(4.0, getattr(bpy.context.preferences.system, "ui_scale", 1.0) or 1.0))


def disc(shader, x, y, radius, color, segments=20):
    from gpu_extras.batch import batch_for_shader
    angles = np.linspace(0.0, 2 * np.pi, segments + 1)
    points = [(x, y)] + [(x + radius * np.cos(a), y + radius * np.sin(a)) for a in angles]
    batch = batch_for_shader(shader, 'TRI_FAN', {"pos": points})
    shader.uniform_float("color", color)
    batch.draw(shader)


def label(text, x, y, size, tk, font):
    import blf
    blf.size(font, size)
    width, height = blf.dimensions(font, text)
    pad = 6 * scale()
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    left, right, low, high = x - pad, x + width + pad, y - pad, y + height + pad
    box = [(left, low), (right, low), (right, high), (left, high)]
    batch = batch_for_shader(shader, 'TRI_FAN', {"pos": box})
    shader.uniform_float("color", tk.OVERLAY_FILL)
    batch.draw(shader)
    blf.position(font, x, y, 0)
    blf.color(font, *tk.OVERLAY_TEXT)
    blf.draw(font, text)
    return width


def wrapped(hint, room, width):
    """``hint`` as one line, or two when it is wider than ``room``: its sentence, then its keys (split at the first
    "  ·  " after the sentence's end, so every language wraps at the same place)."""
    if width(hint) <= room or "  ·  " not in hint:
        return [hint]
    head, _, keys = hint.partition("  ·  ")
    return [head, keys]
