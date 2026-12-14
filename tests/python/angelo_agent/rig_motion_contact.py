# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Distinguish skin crossings from round-off at nearly coincident surfaces."""

import suite_isolation  # noqa: F401  First, isolated provider profile.

import math
import numpy as np


def separation(tris):
    """The float32 BVH can miss a contact at rest and report it under a rigid turn.
    Check that pair directly on the rest triangles using the separating axis test.
    Include the in-plane edge normals for coplanar triangles.
    """
    tris = tris.astype(np.float64)
    edges = np.roll(tris, -1, axis=1) - tris
    normal = np.cross(edges[:, 0], edges[:, 1])
    axes = np.vstack((normal, np.cross(edges[0, :, None], edges[1]).reshape(-1, 3),
                      np.cross(edges, normal[:, None]).reshape(-1, 3)))
    norm = np.linalg.norm(axes, axis=1)
    axes = axes[norm > 0] / norm[norm > 0, None]
    if not len(axes):
        return math.inf
    a, b = tris @ axes.T
    return max(np.max(a.min(0) - b.max(0)), np.max(b.min(0) - a.max(0)))

def rigid_contact(source, rest, posed, precision):
    """Report an unresolved contact only within the measured bind error.

    Require both triangles to move as one rigid patch. A penetration, gap or
    nonrigid residual larger than the error already measured in the untouched
    bind pose fails, even if just one of the six corners moved independently.
    """
    gap, neutral, current = (float(separation(t)) for t in (source, rest, posed))
    if max(abs(gap), abs(neutral), abs(current)) > precision:
        return None
    a, b = (t.astype(np.float64).reshape(6, 3) for t in (source, posed))
    a -= a.mean(axis=0)
    b -= b.mean(axis=0)
    left, _, right = np.linalg.svd(a.T @ b)
    if np.linalg.det(left @ right) < 0:
        left[:, -1] *= -1
    residual = float(np.linalg.norm(a @ (left @ right) - b, axis=1).max())
    if residual <= precision:
        return {"source_gap": gap, "rest_gap": neutral, "penetration": -current, "rigid_error": residual}
    return None
