# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake Autofocus's keys on a Focus Distance curve (``look_autofocus_bake``; doc/angelo/camera_look.rst, "Bake
Autofocus"): written in time order in one pass, never merged with another key.

Blender merges keys at or within ``MERGE_DISTANCE`` frames of each other whenever a curve is updated
(``FCurve.update``, ``BKE_fcurve_deduplicate_keys``), comparing single-precision times, so the bake refuses before any
change a range whose keys would sit that close to each other or to a key kept outside the range. The keys themselves
are staged natively outside the file under a handle (``Camera.angelo_autofocus_stage``), and the camera takes them
whole when they are published (``Camera.angelo_autofocus_publish``, ``look_autofocus_bake``).
"""

from array import array


MERGE_DISTANCE = 0.01   # BEZT_BINARYSEARCH_THRESH: keys this close merge on any update of their curve.
# Every field of a key, as rna_fcurve.cc's Keyframe has them.
FIELDS = ("co", "handle_left", "handle_right", "handle_left_type", "handle_right_type", "interpolation", "easing",
          "back", "amplitude", "period", "type", "select_control_point", "select_left_handle", "select_right_handle")
_VECTORS = ("co", "handle_left", "handle_right")


def _f32(value):
    return array("f", (value,))[0]


def merge(earlier, later):
    """Whether Blender's update merges a key at ``later`` into one at ``earlier`` (its own single-precision test)."""
    return _f32(_f32(later) - _f32(earlier)) <= _f32(MERGE_DISTANCE)


def snapshot(curve):
    """Every key of ``curve``, its RNA fields (``FIELDS``), in order."""
    return [{name: (tuple(getattr(point, name)) if name in _VECTORS else getattr(point, name)) for name in FIELDS}
            for point in curve.keyframe_points]


def collision(keys, times):
    """Where a bake of ``times`` would leave keys Blender merges, or None: ``("frames", index)`` when sampled times
    ``index - 1`` and ``index`` are that close (Time Remapping), ``("kept", index)`` when a kept key outside the range
    is that close to the sampled time ``index`` (the first or the last). ``keys`` is the curve's ``snapshot``."""
    for index in range(1, len(times)):
        if merge(times[index - 1], times[index]):
            return "frames", index
    first, last = times[0], times[-1]
    for key in keys:
        x = key["co"][0]
        if x < first and merge(x, first):
            return "kept", 0
        if x > last and merge(last, x):
            return "kept", len(times) - 1
    return None
