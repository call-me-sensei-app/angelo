# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a decal placement lands on its host (split from ``decal``, 500-line rule; ``decal`` re-exports both): the
centre point and the surface normal there, from the nearest point or a ray looking at the host, with a grid of
parallel rays when the host's middle is open. Main thread only."""

import numpy as np

from . import decal_geometry as geo

SEAT_RAYS = 15      # Per side of the grid of rays that finds a surface when the host's middle is open.


def _hit_normal(host_surface, tri, point, face_normal, smooth):
    if not smooth:
        return face_normal
    sn = host_surface.shading_normal(tri, point)
    return -sn if float(sn @ face_normal) < 0.0 else sn


def smooth_hit(host_surface, point, face_normal, polygon=-1, native_normal=None):
    """Refine a viewport hit's normal to the host's smooth shading normal without overhang teleportation.

    Uses the ray's exact polygon directly on un-modified hosts; elsewhere casts a tight distance-guarded
    probe and falls back to ``find_nearest`` so large hosts never snap onto an overhang lip above the click.
    """
    p = np.asarray(point, dtype=np.float64)
    fn = np.asarray(face_normal, dtype=np.float64)
    fn = fn / max(float(np.linalg.norm(fn)), 1e-30)
    if not len(host_surface.triangles):
        return fn
    if polygon is not None and int(polygon) >= 0 and host_surface._native and native_normal is not None:
        tri = host_surface._triangle(int(polygon), p, native_normal)
        return _hit_normal(host_surface, tri, p, fn, smooth=True)
    # Distance-guarded probe capped at 1 cm even on 100 m hosts so overhangs are never struck.
    step = min(max(host_surface.diagonal * 1e-4, 1e-4), 1e-2)
    found = host_surface.ray_cast(p + fn * step, -fn)
    if found is not None and float(np.linalg.norm(found[0] - p)) <= step * 1.5:
        return _hit_normal(host_surface, found[2], found[0], fn, smooth=True)
    nearest = host_surface.find_nearest(p)
    if nearest is not None:
        return _hit_normal(host_surface, nearest[2], nearest[0], fn, smooth=True)
    return fn


def _ray_to_surface(host_surface, origin, direction, smooth=False):
    found = host_surface.ray_cast(origin, direction)
    if found is None:
        return None
    point, face_normal, tri = found
    normal = _hit_normal(host_surface, tri, point, face_normal, smooth=smooth)
    return point, (-normal if normal @ np.asarray(direction) > 0 else normal)


def seat(host_surface, spec):
    """Where the placement's centre lands and the surface normal there: ``at`` (nearest surface point) or the first
    surface seen looking at the host from ``towards``. None when the ray misses. ``facing`` (internal, a drop's: from
    the surface toward the eye of the view it landed in) turns ``at``'s normal to the side the person sees, so a drop on
    the hidden back of a single-sided plane is a miss, as by hand."""
    # Smooth placement normals apply to CONFORM wraps so decals seat cleanly on curved smooth-shaded meshes,
    # while PLANAR keeps exact geometric face normals so flat stickers on beveled hard surfaces never tilt.
    smooth = str(spec.get("projection", "PLANAR") or "PLANAR").upper() == "CONFORM"
    if spec["at"] is not None:
        found = host_surface.find_nearest(spec["at"])
        if found is None:
            return None
        point, face_normal, tri = found
        normal = _hit_normal(host_surface, tri, point, face_normal, smooth=smooth)
        facing = spec.get("facing")
        if facing is not None and normal @ np.asarray(facing, dtype=np.float64) < 0:
            normal = -normal
        return point, normal
    direction = np.array(spec["towards"], dtype=np.float64)
    direction /= np.linalg.norm(direction)
    reach = max(host_surface.diagonal, 1e-3) * 2.0
    found = _ray_to_surface(host_surface, host_surface.center + direction * reach, -direction, smooth=smooth)
    if found is not None:
        return found
    side = geo.frame(None, direction)
    best, best_distance = None, None
    steps = np.linspace(-0.5, 0.5, SEAT_RAYS) * host_surface.diagonal
    for u in steps:
        for v in steps:
            lateral = side[:, 0] * u + side[:, 1] * v
            hit = _ray_to_surface(host_surface, host_surface.center + lateral + direction * reach, -direction,
                                  smooth=smooth)
            if hit is not None and (best is None or np.hypot(u, v) < best_distance):
                best, best_distance = hit, np.hypot(u, v)
    return best
