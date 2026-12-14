# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure arm centerlines and clothing cross sections in canonical avatar space."""

import math


def _rig_path(upper, forearm, height):
    """Reject broken joint chains and short twist/helper bones posing as a forearm."""
    import numpy as np

    path = np.array([upper["head"], forearm["head"], forearm["tail"]], dtype=np.float64)
    segments = np.diff(path, axis=0)
    lengths = np.linalg.norm(segments, axis=1)
    if (not np.all(np.isfinite(path)) or lengths.min() < 0.065 * height
            or lengths.max() > 0.28 * height
            or np.linalg.norm(upper["tail"] - path[1]) > 0.04 * height
            or segments[0] @ segments[1] < -0.5 * lengths.prod()):
        return None
    return path


def _surface_path(frame, verts, side, sign):
    """Look for a wrist constriction followed by a wider palm on an isolated arm.

    Work in cross sections perpendicular to the estimated arm. Sparse sections,
    a hanging arm merged into the torso, or an ambiguous wrist keep the original
    shoulder/angle fallback. Positions and widths are normalized by body height.
    """
    import numpy as np

    angle = getattr(frame, "arm_angle_" + side)
    axis = np.array([sign * math.cos(angle), 0.0, -math.sin(angle)])
    up = np.array([sign * math.sin(angle), 0.0, math.cos(angle)])
    origin = np.array([frame.center_x + sign * frame.shoulder_half_x,
                       getattr(frame, "arm_y_" + side), frame.z_shoulder])
    relative = (verts - origin) / frame.height
    along = relative @ axis
    radial = np.column_stack((relative[:, 1], relative @ up))
    lateral = (relative[:, 0] * sign > 0.0) & (np.abs(radial).max(axis=1) < 0.07)
    if np.count_nonzero(lateral & (along > 0.24)) < 32:
        return None
    along, radial = along[lateral], radial[lateral]

    def section(distance):
        pts = radial[np.abs(along - distance) <= 0.009]
        if len(pts) < 10:
            return None
        low, high = np.percentile(pts, (5, 95), axis=0)
        radius = (high - low) * 0.5
        if radius.min() < 0.006 or radius.max() > 0.045:
            return None
        mid = 0.5 * (high + low)
        center = origin + frame.height * (distance * axis + [0.0, mid[0], 0.0] + mid[1] * up)
        return center, radius.max()

    samples = [(d, section(d)) for d in np.linspace(0.22, 0.36, 21)]
    candidates = [(d, s) for d, s in samples if s is not None and d <= 0.33]
    if len(candidates) < 6:
        return None
    distance, (wrist, radius) = min(candidates, key=lambda item: item[1][1])
    palm = [s for d, s in samples if distance < d <= distance + 0.045 and s is not None]
    if sum(s[1] > radius * 1.12 for s in palm) < 2:
        return None
    elbow = section(0.55 * distance)
    if elbow is None or elbow[1] < radius:
        return None
    return np.array([origin, elbow[0], wrist])


def _section_radii(verts, path, height):
    """Robust outer radii near the bicep, elbow and wrist, excluding the hand."""
    import numpy as np

    radii = []
    for i, start, stop in ((0, 0.32, 0.70), (1, 0.0, 0.30), (1, 0.82, 1.0)):
        axis = path[i + 1] - path[i]
        rel = verts - path[i]
        along = (rel @ axis) / (axis @ axis)
        band = (along >= start) & (along <= stop)
        radial = np.linalg.norm(rel[band] - along[band, None] * axis, axis=1)
        radial = radial[radial < 0.055 * height]
        if len(radial) < 6:
            return None
        radii.append(np.percentile(radial, 85))
    if min(radii) < 0.006 * height:
        return None
    return np.asarray(radii)


def measure_arms(frame, verts, by_name):
    """Return available shoulder/elbow/wrist paths and surface radii, in meters."""
    paths, radii = {}, {}
    for side, sign in (("l", 1.0), ("r", -1.0)):
        upper = by_name.get(frame.bone_roles.get("upper_arm_" + side))
        forearm = by_name.get(frame.bone_roles.get("forearm_" + side))
        path = _rig_path(upper, forearm, frame.height) if upper and forearm else None
        if path is None:
            path = _surface_path(frame, verts, side, sign)
        if path is not None:
            paths[side] = path
            measured = _section_radii(verts, path, frame.height)
            if measured is not None:
                radii[side] = measured
    return paths, radii
