# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reduce excess bending between the observed outlines of a fitted head."""

import numpy as np

from . import (
    char_conform_head2d_init as hinit,
    char_conform_mesh3d as mesh,
    char_conform_sil2d as sil,
    char_conform_sil2d_lm as projection,
    char_conform_sil2d_sdf as sdf,
    char_conform_transfer as transfer,
)


def _hinges(tris, movable):
    """Return two edge endpoints and two opposing corners per manifold interior edge."""
    sides = np.concatenate((tris, tris[:, [1, 2, 0]], tris[:, [2, 0, 1]]))
    a, b = sides[:, :2].T
    key = np.minimum(a, b).astype(np.int64) * len(movable) + np.maximum(a, b)
    order = np.argsort(key, kind="stable")
    bounds = np.flatnonzero(np.r_[True, np.diff(key[order]) != 0, True])
    start = bounds[:-1][np.diff(bounds) == 2]
    first, other = sides[order[start]], sides[order[start + 1]]
    paired = np.column_stack((first, other[:, 2]))
    valid = (first[:, 0] == other[:, 1]) & (first[:, 1] == other[:, 0]) & (first[:, 2] != other[:, 2])
    return paired[valid & movable[paired].any(axis=1)]


def _bends(verts, hinges, *, gradients=False):
    """Signed dihedral angles and their derivatives in head-height units."""
    a, b, c, d = verts[hinges.T]
    edge = b - a
    length = np.linalg.norm(edge, axis=1)
    axis = edge / np.maximum(length, 1e-10)[:, None]
    left, right = np.cross(axis, c - a), np.cross(d - a, axis)
    hc, hd = np.linalg.norm(left, axis=1), np.linalg.norm(right, axis=1)
    valid = (length > 1e-10) & (hc > 1e-10) & (hd > 1e-10)
    sine = np.sum((d - a) * left, axis=1)
    cosine = np.sum(left * right, axis=1)
    angle = np.arctan2(sine, cosine)
    # Exclude degenerate and sharply folded pairs from this small-angle solve.
    angle[~valid | (cosine <= 0)] = np.pi
    if not gradients:
        return angle
    # An opposite corner rotates its triangle by its normal displacement
    # divided by its altitude. Distribute the reaction along the shared edge.
    gc = left / np.maximum(hc, 1e-10)[:, None] ** 2
    gd = right / np.maximum(hd, 1e-10)[:, None] ** 2
    along = axis / np.maximum(length, 1e-10)[:, None]
    gb = -gc * np.sum((c - a) * along, axis=1)[:, None] - gd * np.sum((d - a) * along, axis=1)[:, None]
    return angle, np.stack((-gb - gc - gd, gb, gc, gd), axis=1)


def _bend_step(hinges, grad, excess, mobility):
    """Solve for a small displacement reducing excess angles, with a diagonal tether.

    Each Jacobian row touches only four corners. Apply J and J transpose
    directly so the conjugate gradient solve needs no dense system matrix.
    """
    indices = hinges.ravel()

    def scatter(values):
        return np.column_stack([np.bincount(indices, axis.ravel(), minlength=len(mobility))
                                for axis in values.transpose(2, 0, 1)])

    diagonal = scatter(grad ** 2)
    scale = np.maximum(diagonal.sum(axis=1), 1e-12)
    tether = 0.01 * scale[:, None] / np.maximum(mobility, 1e-8)
    inv_diag = (mobility > 0) / (diagonal + tether)
    residual = -scatter(grad * excess[:, None, None])
    step = np.zeros_like(mobility)
    direction = inv_diag * residual
    rz = np.sum(residual * direction)
    tolerance = max(1e-20, rz * 1e-8)
    for _ in range(32):
        if rz <= tolerance:
            break
        rotation = np.einsum("ijk,ijk->i", grad, direction[hinges])
        product = scatter(grad * rotation[:, None, None]) + tether * direction
        alpha = rz / max(np.sum(direction * product), 1e-20)
        step += alpha * direction
        residual -= alpha * product
        z = inv_diag * residual
        updated = np.sum(residual * z)
        direction = z + (updated / rz) * direction
        rz = updated
    return step


def _outline_mobility(verts, tris, center, half, res):
    """At an outline, permit movement only along that camera's viewing axis."""
    freedom = []
    for view in ("front", "left"):
        mask = projection.rasterize_ortho_mask_fast(verts, tris, view, center, half, res)
        px, py = projection._project_view_coords(verts, view, center, half, res)
        distance = sdf._bilinear_sample(sdf.chamfer_edge_dist(mask), px, py)
        freedom.append(hinit._smoothstep(distance, 1.5, 4.0))
    x, y = freedom
    return np.column_stack((x, y, np.minimum(x, y)))


def _bend_limits(rest, hinges):
    """Allow the source curvature to spread over neighbouring edges."""
    # A diagonal through a nearly planar quad may have almost no bend,
    # even on a rounded scalp. Use the incident bends at both endpoints
    # so the triangulation alone does not dictate where the surface turns.
    angles = _bends(rest, hinges)
    endpoints = hinges[:, :2]
    # Permit flattening. An outward bend does not justify a new inward dent.
    lower, upper = np.zeros(len(rest)), np.zeros(len(rest))
    incident = np.repeat(np.where(angles < np.pi, angles, 0.0), 2)
    np.minimum.at(lower, endpoints.ravel(), incident)
    np.maximum.at(upper, endpoints.ravel(), incident)
    high = np.where(angles < np.pi, upper[endpoints].mean(axis=1), np.pi)
    return lower[endpoints].mean(axis=1), high


def _face_areas(verts, tris):
    a, b, c = tris.T
    return np.cross(verts[b] - verts[a], verts[c] - verts[a])


def _limit_offset(offset):
    """Limit the combined correction in head-height units."""
    length = np.linalg.norm(offset, axis=1)
    return offset * np.minimum(1.0, 0.025 / np.maximum(length, 1e-12))[:, None]


def _fair_ripples(start, hinges, lower, upper, edges, mobility):
    """Reduce broad ridges before solving individual bends on the jaw and neck."""
    angle = _bends(start, hinges)
    valid = (np.abs(angle) < np.pi) & (upper < np.pi)
    excess = np.where(valid, angle - np.clip(angle, lower, upper), 0.0)
    if not np.any(np.abs(excess) > 1e-8):
        return np.zeros_like(start)

    def energy(turn):
        return np.bincount(hinges.ravel(), np.repeat(turn ** 2, 4), minlength=len(start))

    # Scale by the fraction of local bending outside the source envelope.
    # Spread the weight across two rings to avoid an abrupt transition.
    total = energy(np.where(valid, angle, 0.0))
    strength = np.sqrt(energy(excess) / np.maximum(total, 1e-9))
    strength = hinit._diffuse_mask(strength, edges, len(start), steps=2)
    weight = mobility * strength[:, None]
    # Only accumulate neighbours of moving vertices. Outline constraints
    # differ by axis and must hold throughout diffusion, including at pins.
    dest, src = np.concatenate((edges, edges[:, ::-1])).T
    active = np.any(weight > 0, axis=1)[dest]
    if not active.any():
        return np.zeros_like(start)
    dest, src = dest[active], src[active]
    # Cap the mean square diffusion distance at (one tenth of a head)^2.
    # A fixed iteration count alone spreads much farther on coarse meshes.
    steps = 16
    degree = np.maximum(np.bincount(dest, minlength=len(start)), 1)
    lengths_sq = np.sum((start[dest] - start[src]) ** 2, axis=1)
    spacing_sq = np.bincount(dest, lengths_sq, minlength=len(start)) / degree
    rate = np.minimum(0.45, 0.10 ** 2 / np.maximum(steps * spacing_sq, 1e-12))
    gain = weight * (rate / degree)[:, None]
    out = start.copy()
    for _ in range(steps):
        diff = out[src] - out[dest]
        for axis in range(3):
            out[:, axis] += gain[:, axis] * np.bincount(dest, diff[:, axis], minlength=len(start))
    return _limit_offset(out - start)


def _guard_areas(verts, candidate, tris, source, fitted, facing):
    """Back off locally where a step would flatten or reverse a compressed face."""
    # Respect the signed area margin used by fold repair, and limit the
    # fractional loss even when a triangle has expanded since the rest pose.
    floor = np.minimum(facing, 0.10 * np.sum(source * source, axis=1))
    preserve = 0.5 * np.sum(fitted * fitted, axis=1)
    for step in range(8):
        current = _face_areas(candidate, tris)
        bad = np.sum(source * current, axis=1) < floor
        bad |= np.sum(fitted * current, axis=1) < preserve
        if not bad.any():
            return candidate
        corners = tris[bad].ravel()
        if step < 6:
            candidate[corners] = 0.5 * (verts[corners] + candidate[corners])
        else:
            candidate[corners] = verts[corners]
    return verts


def _row_offset(points, rest, edges, relief):
    """Redistribute compressed rows using their relative spacing in the source.

    For each movable vertex, estimate a height on either side. Weight
    neighbours by the vertical component of the edge divided by its
    length squared. Interpolate at the original fraction between those
    two heights, so uniform scaling and translation need no correction.
    """
    a, b = np.concatenate((edges, edges[:, ::-1])).T
    use = relief[a] > 0
    a, b = a[use], b[use]
    edge = rest[b] - rest[a]
    dz = edge[:, 2]

    def gather(values):
        return np.bincount(a, values, minlength=len(points))

    weight = np.abs(dz) / np.maximum(np.sum(edge ** 2, axis=1), 1e-12)
    above = weight * (dz > 0)
    below = weight * (dz < 0)
    above /= np.maximum(gather(above)[a], 1e-12)
    below /= np.maximum(gather(below)[a], 1e-12)
    up, down = gather(above * dz), gather(-below * dz)
    fraction = down / np.maximum(up + down, 1e-12)
    blend = above * fraction[a] + below * (1.0 - fraction[a])
    rate = 0.5 * relief * (up > 0) * (down > 0)
    z = points[:, 2].copy()
    for _ in range(8):
        z += rate * gather(blend * (z[b] - z[a]))
    return z - points[:, 2]


def relax_surface(verts, rest, tris, edges, protected, lock, side, center, half, res, mirror, *, front=None):
    """Fair the scalp, lateral jaw and neck within the fitted outlines."""
    if not side or not len(tris) or not len(edges):
        return verts
    height = side["z_crown"] - side["z_men"]
    throat = side["y_cerv"] - side["y_nose"]
    if height <= 0 or throat <= 0:
        return verts
    # Approach the jaw from the sides, outside the measured mouth. Fade
    # below the eye line, at the base of the neck and near protected detail.
    ramp = hinit._smoothstep
    scalp = ramp((verts[:, 2] - side["z_nasion"]) / height, 0.04, 0.18)
    rear = ramp((verts[:, 1] - side["y_nose"]) / throat, 0.75, 1.25)
    rise = (verts[:, 2] - side["z_men"]) / height
    eye = (side["z_nasion"] - side["z_men"]) / height
    low = 1.0 - ramp(rise, min(0.20, 0.5 * eye), min(0.36, eye))
    pivot = front["x_mid_w"] if front else center[0]
    mouth = front.get("mouth_curve") if front else None
    radius = max(0.12, mouth[2]) if mouth else 0.12
    jaw = low * ramp(np.abs(verts[:, 0] - pivot) / height, radius, radius + 0.10)
    weight = np.maximum(np.maximum(scalp, rear), jaw) * ramp(rise, -0.35, -0.16)
    fixed = protected | (lock >= 0.99) | mesh._boundary_vertex_mask(len(verts), tris)
    # Keep the fold repair margin. Check more compressed proposals locally
    # so a single thin but upright triangle does not freeze an entire patch.
    source = _face_areas(rest, tris)
    fitted = _face_areas(verts, tris)
    facing = np.sum(source * fitted, axis=1)
    fragile = facing <= 0.10 * np.sum(source * source, axis=1)
    # Compressed but upright rows at the nape can form a horizontal
    # crease. Let them recover, subject to the signed area guard above.
    depth = side.get("y_nape", side["y_cerv"] + throat) - side["y_cerv"]
    nape = low * ramp((verts[:, 1] - side["y_cerv"]) / max(depth, 1e-8), 0.4, 0.7)
    recover = fragile & (facing > 0.0) & (nape[tris].min(axis=1) > 0.5) & (depth > 0.0)
    fixed[tris[fragile & ~recover].ravel()] = True
    weight *= (1.0 - hinit._diffuse_mask(fixed, edges, len(verts), steps=2)) ** 2
    weight *= (1.0 - lock) * ~fixed
    if not np.any(weight):
        return verts
    mobility = weight[:, None] * _outline_mobility(verts, tris, center, half, res)
    relief = limit = None
    if recover.any():
        # The profile pins depth even where neighbouring rows fall in the
        # same pixel. Allow half a pixel there, tapering into the interior.
        support = np.zeros(len(verts), dtype=bool)
        support[tris[recover].ravel()] = True
        relief = weight * nape * hinit._diffuse_mask(support, edges, len(verts), steps=3)
        half_pixel = half / (max(res - 1, 1) * height)
        limit = np.where(relief > mobility[:, 1], half_pixel + 0.025 * mobility[:, 1], 0.025)
        mobility[:, 1] = np.maximum(mobility[:, 1], relief)
    # Validate each pass separately. A failed local refinement must not
    # undo the accepted surface or spend the displacement allowance twice.
    base = _relax_pass(verts, verts, rest, tris, edges, height, mirror, mobility, low, limit)
    if base is verts or not low.any():
        return base
    return _relax_pass(base, verts, rest, tris, edges, height, mirror, mobility, low, limit,
                       refine=True, relief=relief)


def _relax_pass(verts, origin, rest, tris, edges, height, mirror, mobility, low, limit, *, refine=False, relief=None):
    """Reduce residual bending while keeping the original outline and displacement bounds."""
    if refine:
        mobility = mobility * low[:, None]
    hinges = _hinges(tris, (mobility > 0).any(axis=1))
    if not len(hinges):
        return verts
    lower, upper = _bend_limits(rest / height, hinges)
    current = verts / height
    start = origin / height if refine else current
    if relief is not None:
        # At the back of the neck, let compressed rows slide along the
        # profile. Depth still has the same half-pixel allowance.
        mobility[:, 2] = np.maximum(mobility[:, 2], relief)
    fairing = mobility if refine else mobility * low[:, None]
    delta = _fair_ripples(current, hinges, lower, upper, edges, fairing)
    if relief is not None:
        delta[:, 2] += _row_offset(current, rest / height, edges, relief)
    if refine and not delta.any():
        return verts
    offset = _limit_offset(current - start + delta) if refine else delta
    for _ in range(1 if refine else 2):
        angle, grad = _bends(start + offset, hinges, gradients=True)
        valid = (np.abs(angle) < np.pi) & (upper < np.pi)
        excess = angle - np.clip(angle, lower, upper)
        if not np.any(valid & (np.abs(excess) > 1e-8)):
            if not np.any(offset):
                return verts
            break
        # A bend already within its source range resists further changes.
        delta = _bend_step(hinges[valid], grad[valid], excess[valid], mobility)
        offset = _limit_offset(offset + 0.75 * delta)
        if limit is not None:
            offset[:, 1] = np.clip(offset[:, 1], -limit, limit)
    offset = sil._apply_mirror_cache(offset, mirror, 0.0, 1.0)
    if limit is not None:
        offset[:, 1] = np.clip(offset[:, 1], -limit, limit)
    candidate = np.where(mobility > 0, origin + height * offset, verts)
    source = _face_areas(rest, tris)
    fitted = _face_areas(verts, tris)
    facing = np.sum(source * fitted, axis=1)
    lengths = np.linalg.norm(verts[edges[:, 0]] - verts[edges[:, 1]], axis=1)
    for attempt in range(2):
        candidate = sil._damp_bad_geom(verts, candidate, tris, edges, lengths)
        candidate = _guard_areas(verts, candidate, tris, source, fitted, facing)
        if candidate is verts:
            return verts
        folded, _ = transfer.compute_local_foldover_mask(rest, candidate, tris, edges)
        if not folded.any():
            return candidate
        if attempt:
            break
        # A rotated local frame can still disagree with the source facing.
        # Restore the affected one-rings and check the new seam once.
        affected = np.zeros(len(verts), dtype=bool)
        affected[tris[folded].ravel()] = True
        ring = edges[affected[edges].any(axis=1)].ravel()
        candidate[ring] = verts[ring]
    return verts
