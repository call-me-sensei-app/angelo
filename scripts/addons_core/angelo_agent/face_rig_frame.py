# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The face's own frame, from its landmarks (doc/angelo/face_expressions.rst). numpy only, no Blender.

Every expression is described in this frame, so one description fits any head however it is placed, turned, tilted
or sized: the origin is midway between the eyes; x runs from the right eye to the left eye (the character's left),
y up from the mouth towards the eyes (square to x), z forward out of the face (x cross y); one unit is the distance
between the eyes, so a falloff of 0.5 is half that distance on a child's head and on a giant's.
"""

import numpy as np


def _unit(vector, what):
    length = float(np.linalg.norm(vector))
    if not np.isfinite(length) or length < 1e-12:
        raise ValueError("the face's %s has no direction (landmarks on top of each other)" % what)
    return vector / length


class Frame:
    """Head space <-> face space. ``axes`` rows are x, y, z in head space; ``scale`` is the eye spacing."""

    def __init__(self, origin, axes, scale):
        self.origin = np.asarray(origin, float)
        self.axes = np.asarray(axes, float)
        self.scale = float(scale)

    @classmethod
    def from_landmarks(cls, landmarks):
        from .face_rig_spec import MIN_EYE_SPACING
        left, right = np.asarray(landmarks["EYE_L"], float), np.asarray(landmarks["EYE_R"], float)
        mouth = 0.5 * (np.asarray(landmarks["MOUTH_L"], float) + np.asarray(landmarks["MOUTH_R"], float))
        scale = float(np.linalg.norm(left - right))
        if scale < MIN_EYE_SPACING:
            raise ValueError("EYE_L and EYE_R are at the same place")
        origin = 0.5 * (left + right)
        x = _unit(left - right, "side-to-side line")
        up = origin - mouth
        y = _unit(up - (up @ x) * x, "up direction (the mouth is level with the eyes)")
        z = np.cross(x, y)
        return cls(origin, np.vstack([x, y, z]), scale)

    def to_local(self, points):
        """Head-space point(s) -> face units (x left, y up, z forward; 1 = the eye spacing)."""
        return ((np.asarray(points, float) - self.origin) @ self.axes.T) / self.scale

    def to_head(self, points):
        return (np.asarray(points, float) * self.scale) @ self.axes + self.origin

    def vectors_to_head(self, vectors):
        """Face-unit displacement(s) -> head-space displacement(s)."""
        return (np.asarray(vectors, float) * self.scale) @ self.axes


def smoothstep(edge0, edge1, x):
    """0 below edge0, 1 above edge1, smooth between (edges may be reversed for a falling step)."""
    t = np.clip((np.asarray(x, float) - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def falloff(points, centre, radii):
    """1 at ``centre``, 0 at the ellipsoid of ``radii`` (face units, per axis) around it, smooth between."""
    d = (np.asarray(points, float) - np.asarray(centre, float)) / np.asarray(radii, float)
    return smoothstep(1.0, 0.0, np.sqrt((d * d).sum(axis=-1)))


def rotate_about(points, pivot, axis, angles):
    """Each point turned about the line through ``pivot`` along unit ``axis`` by its own angle (radians)."""
    p = np.asarray(points, float) - pivot
    k = np.asarray(axis, float)
    cos, sin = np.cos(angles)[:, None], np.sin(angles)[:, None]
    return p * cos + np.cross(k, p) * sin + np.outer(p @ k, k) * (1.0 - cos) + pivot
