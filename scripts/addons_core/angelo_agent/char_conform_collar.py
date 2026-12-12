# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative reduction of closed collars that extend beyond cropped target meshes."""

import numpy as np

from . import char_conform_transfer as transfer, face_rig_mesh


def _violations(points, bounds):
    """Check the cumulative deformation against the geometry before either step."""
    (a, b), length, (i, j, k), area = bounds
    updated = np.linalg.norm(points[a] - points[b], axis=1)
    current = np.cross(points[j] - points[i], points[k] - points[i])
    bad_edges = (updated < 0.4 * length) | (updated > 2.0 * length)
    bad_faces = np.sum(current * area, axis=1) < 0.1 * np.sum(area ** 2, axis=1)
    return bad_edges, bad_faces


def _bounded_step(base, delta, active, bounds, rest, tris, edges, *, minimum):
    """Back off stressed elements, keeping the same bounds over both steps."""
    (a, b), _, faces, _ = bounds
    interior = active[a] & active[b]
    u, v = a[interior], b[interior]
    step = active.astype(np.float64)
    for attempt in range(10):
        candidate = base + step[:, None] * delta
        bad_edges, bad_faces = _violations(candidate, bounds)
        stressed = np.zeros(len(base), dtype=bool)
        if bad_edges.any() or bad_faces.any():
            stressed[a[bad_edges]] = stressed[b[bad_edges]] = True
            stressed[faces[:, bad_faces]] = True
        else:
            folded = transfer.compute_local_foldover_mask(rest, candidate, tris, edges)[0]
            if not folded.any():
                return candidate
            stressed[tris[folded]] = True

        # Spread reductions one ring, independent of edge order. On the
        # first pass retain the conservative uniform half step as a fallback.
        shrink = stressed & active
        # A steep change in the main taper can itself crease the next
        # row. Reduce it gradually. The smaller refinement can be halved.
        if minimum:
            step[shrink] = np.maximum(minimum, step[shrink] * 0.875)
        else:
            step[shrink] *= 0.5 if attempt < 6 else 0.0
        average = 0.5 * (step[u] + step[v])
        np.minimum.at(step, u, average)
        np.minimum.at(step, v, average)
        if attempt == 8:
            step[active] = minimum
    return None


def taper_neck_overhang(verts, tris, edges, rest, target, target_tris, cut, collar, protected, diag, query):
    """Shorten excess collar below a capped head, keeping its thickness and the measured skin.

    Return distances to the actual target for every vertex, including the collar.
    """
    hit = np.asarray(query(verts)[0], dtype=np.float64).reshape(-1, 3)
    distance = np.linalg.norm(hit - verts, axis=1) * 1000.0
    if cut is None:
        return verts, distance
    center, normal = cut
    level = (verts - center) @ normal
    # Require actual overhang beyond the lowest target point. A sloping
    # cap alone, or a slight mismatch between two cuts, is insufficient.
    target_level = (target - center) @ normal
    if target_level.min() - level.min() < 0.04 * diag:
        return verts, distance
    active = level < 0.0
    if not active.any() or np.any(protected[active]) or np.any(collar[active] < 0.5):
        return verts, distance
    # A short or partially split open seam can escape semantic loop
    # classification. Do not reshape an attachment rim on either mesh.
    if any(active[loop].any() for loop in face_rig_mesh.open_loops(tris)):
        return verts, distance
    if any(target_level[loop].min() <= 0.035 * diag for loop in face_rig_mesh.open_loops(target_tris)):
        return verts, distance

    # Halve the excess height. Draw the cross section inward progressively
    # with depth, by at most half its radius, without projecting onto the cap.
    depth = -level[active, None]
    radial = verts[active] - center + depth * normal
    radius = np.linalg.norm(radial, axis=1, keepdims=True)
    delta = 0.5 * depth * (normal - radial / (depth + radius))
    # Stop at the closest approach to each original surface hit along this
    # direction. Points already on the target have no reason to move.
    toward = np.sum((hit[active] - verts[active]) * delta, axis=1)
    step = np.clip(toward / np.maximum(np.sum(delta ** 2, axis=1), 1e-18), 0.0, 1.0)
    delta *= step[:, None]

    a, b = edges[active[edges].any(axis=1)].T
    length = np.linalg.norm(verts[a] - verts[b], axis=1)
    faces = tris[active[tris].any(axis=1)].T
    i, j, k = faces
    area = np.cross(verts[j] - verts[i], verts[k] - verts[i])
    bounds = (a, b), length, faces, area
    move = np.zeros_like(verts)
    move[active] = delta
    trial = _bounded_step(verts, move, active, bounds, rest, tris, edges, minimum=0.5)
    if trial is None:
        return verts, distance
    nearest = np.asarray(query(trial)[0], dtype=np.float64).reshape(-1, 3)
    measured = np.linalg.norm(nearest - trial, axis=1) * 1000.0
    if not np.all(measured <= distance + 1e-6):
        return verts, distance

    # Spend at most a quarter of the remaining depth or of the surface
    # gap, whichever is less. Fade to zero at the cut.
    gap = nearest - trial
    remaining = (center - trial) @ normal
    scale = np.clip(remaining / np.maximum(np.linalg.norm(gap, axis=1), 1e-12), 0.0, 1.0)
    move = 0.25 * scale[:, None] * gap
    if np.any(move):
        refined = _bounded_step(trial, move, active, bounds, rest, tris, edges, minimum=0.0)
        if refined is not None and not np.array_equal(trial, refined):
            hit = np.asarray(query(refined)[0], dtype=np.float64).reshape(-1, 3)
            updated = np.linalg.norm(hit - refined, axis=1) * 1000.0
            if np.all(updated <= measured + 1e-6):
                return refined, updated
    return trial, measured
