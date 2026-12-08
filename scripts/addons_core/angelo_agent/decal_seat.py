# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a decal placement lands on its host (split from ``decal``, 500-line rule; ``decal`` re-exports both): the
centre point and the surface normal there, from the nearest point or a ray looking at the host, with a grid of
parallel rays when the host's middle is open. Main thread only."""

import numpy as np

from . import decal_geometry as geo

SEAT_RAYS = 15      # Per side of the grid of rays that finds a surface when the host's middle is open.


def _ray_to_surface(host_surface, origin, direction):
    found = host_surface.ray_cast(origin, direction)
    if found is None:
        return None
    point, normal, _tri = found
    return point, (-normal if normal @ np.asarray(direction) > 0 else normal)


def seat(host_surface, spec):
    """Where the placement's centre lands and the surface normal there: ``at`` (nearest surface point) or the first
    surface seen looking at the host from ``towards``. None when the ray misses. ``facing`` (internal, a drop's: from
    the surface toward the eye of the view it landed in) turns ``at``'s normal to the side the person sees, so a drop on
    the hidden back of a single-sided plane is a miss, as by hand."""
    if spec["at"] is not None:
        found = host_surface.find_nearest(spec["at"])
        if found is None:
            return None
        point, normal = found[:2]
        facing = spec.get("facing")
        if facing is not None and normal @ np.asarray(facing, dtype=np.float64) < 0:
            normal = -normal
        return point, normal
    direction = np.array(spec["towards"], dtype=np.float64)
    direction /= np.linalg.norm(direction)
    reach = max(host_surface.diagonal, 1e-3) * 2.0
    found = _ray_to_surface(host_surface, host_surface.center + direction * reach, -direction)
    if found is not None:
        return found
    # The middle of the host is open from there (a ring, a frame, an arch): of parallel rays across its silhouette,
    # the hit nearest the line through its centre.
    side = geo.frame(None, direction)
    best, best_distance = None, None
    steps = np.linspace(-0.5, 0.5, SEAT_RAYS) * host_surface.diagonal
    for u in steps:
        for v in steps:
            lateral = side[:, 0] * u + side[:, 1] * v
            hit = _ray_to_surface(host_surface, host_surface.center + lateral + direction * reach, -direction)
            if hit is not None and (best is None or np.hypot(u, v) < best_distance):
                best, best_distance = hit, np.hypot(u, v)
    return best
