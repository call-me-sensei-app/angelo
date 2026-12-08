# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the person wants the motion to go, in the model's frame (doc/angelo/ai_motion.rst, "Paths and targets").

A motion model generates for its own skeleton, starting at its origin facing its forward; retargeting then puts that
motion on the person's character where it stands, turned to its facing and with travel scaled by the two hip heights
(``retarget.retarget``). So a place in the scene ("the door", a drawn path) becomes a place in the model's frame by
the inverse of exactly that: relative to the character's hips at rest, turned out of its facing, divided by the
travel scale. Then the retargeted motion arrives where the person asked, whatever the character's size or facing.

The model's frame here is Kimodo's: Y up, starting at the origin facing +Z, meters; a ground point is (x, z). In
Blender's terms (Z up, facing -Y), with the character facing -Y at the origin, a point (bx, by) is Kimodo's
(x, z) = (bx, -by): Kimodo's +X is the character's left, as Blender's +X is for a character facing -Y.

* ``path``: a drawn path becomes a ``root2d`` constraint on every frame, the frames spread by distance along the path
  at an even speed over the motion's length (``frames``), so the walk follows it end to end.
* ``waypoints``: places to reach at given frames (the end of a segment: "walk to the door, then wave") become a
  ``root2d`` constraint on those frames only, so the model chooses how to get there.

**Units.** The travel scale needs the model skeleton's hip height, which only the worker knows for certain (each
model has its own skeleton). So Angelo builds ``Placement.of(target, 1.0)``: places are in the character's hip
heights, and a request with ``units: "hips"`` has the worker multiply them by its own skeleton's hip height. A
constant for one model's skeleton put the place 6% of the distance off for another (test_blender_motion_job: 0.27 m
on a 4.5 m walk).

Pure math (numpy); ``Placement.of`` reads the character from Blender.
"""

import math
from dataclasses import dataclass

import numpy as np

MAX_POINTS = 2000


@dataclass(frozen=True)
class Placement:
    """How retargeting will place the model's motion on the character."""
    start: tuple          # The character's hips at rest, world (x, y).
    yaw: float            # The character's facing: radians from Blender's -Y, counter-clockwise about +Z.
    scale: float          # Character hip height / model hip height (both above their floors).

    def to_model(self, points):
        """World ground points [N, 2+] -> the model's ground points [N, 2] (Kimodo's (x, z))."""
        p = np.asarray(points, dtype=float)[:, :2] - np.asarray(self.start, dtype=float)
        c, s = math.cos(-self.yaw), math.sin(-self.yaw)
        local = p @ np.array([[c, s], [-s, c]])    # Turned so the character faces -Y.
        local /= self.scale
        return np.stack([local[:, 0], -local[:, 1]], axis=1)

    def to_world(self, model_points):
        """The inverse of ``to_model`` (checks and drawing the path the model was given)."""
        m = np.asarray(model_points, dtype=float)
        local = np.stack([m[:, 0], -m[:, 1]], axis=1) * self.scale
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return local @ np.array([[c, s], [-s, c]]) + np.asarray(self.start, dtype=float)

    @staticmethod
    def of(target, model_hips_height):
        """The placement for ``target`` (an armature), from its rest pose (the same facts retarget reads)."""
        from .game_rig import role_map
        roles, mapping, facts = role_map(target)
        world = target.matrix_world
        hips = world @ target.data.bones[roles["Hips"]].head_local
        rig = facts["rig"]
        floor = min([h[2] for h in rig.heads] + [e[2] for e in rig.ends])
        forward = mapping.forward if mapping.forward is not None else (0.0, -1.0, 0.0)
        yaw = math.atan2(forward[1], forward[0]) - math.atan2(-1.0, 0.0)
        return Placement((hips.x, hips.y), yaw, max(hips.z - floor, 1e-6) / max(model_hips_height, 1e-6))


def _check(points):
    p = np.asarray(points, dtype=float)
    if p.ndim != 2 or p.shape[1] < 2 or not 1 <= len(p) <= MAX_POINTS or not np.isfinite(p).all():
        raise ValueError("points: 1 to %d finite ground points" % MAX_POINTS)
    return p


def path(placement, points, frames):
    """A ``root2d`` constraint following the world path ``points`` over ``frames`` model frames, start to end."""
    p = placement.to_model(_check(points))
    if frames < 2:
        raise ValueError("frames: at least 2")
    steps = np.linalg.norm(np.diff(p, axis=0), axis=1)
    along = np.concatenate([[0.0], np.cumsum(steps)])
    if along[-1] <= 1e-9:   # A path that goes nowhere: stand at its point.
        return {"type": "root2d", "frame_indices": list(range(frames)), "smooth_root_2d": [p[0].tolist()] * frames}
    at = np.linspace(0.0, along[-1], frames)
    xs, zs = np.interp(at, along, p[:, 0]), np.interp(at, along, p[:, 1])
    return {"type": "root2d", "frame_indices": list(range(frames)),
            "smooth_root_2d": np.stack([xs, zs], axis=1).round(5).tolist()}


def waypoints(placement, points, frame_indices):
    """A ``root2d`` constraint reaching each world point at its model frame."""
    p = placement.to_model(_check(points))
    frame_indices = [int(f) for f in frame_indices]
    if len(frame_indices) != len(p) or any(f < 0 for f in frame_indices) or frame_indices != sorted(set(frame_indices)):
        raise ValueError("one increasing frame per point")
    return {"type": "root2d", "frame_indices": frame_indices, "smooth_root_2d": p.round(5).tolist()}
