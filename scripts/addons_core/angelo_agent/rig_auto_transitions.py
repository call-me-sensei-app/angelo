# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Smooth load transfers at the shoulder, hip and neck of a new auto-rig.

Diffuse along edges inside a joint-sized patch. At the shoulder, also
filter the arm's total share in space so the sides of the underarm fold
move together. The caller handles final four-influence normalization.
"""

import numpy as np


def _diffuse(points, edges, values, radius):
    """Average along the surface. Short edges receive more weight than long ones."""
    a, b = edges.T
    src, dst = np.r_[a, b], np.r_[b, a]
    length = np.linalg.norm(points[src] - points[dst], axis=1)
    weight = 1. / np.maximum(length, radius * 1e-5)
    total = np.bincount(dst, weight, minlength=len(points))
    weight /= total[dst]
    # A bounded number of passes keeps the work linear on very dense meshes.
    step = max(float(np.median(length)), radius / 8.)
    passes = int(np.clip(np.ceil((radius / step) ** 2), 2, 24))
    for _ in range(passes):
        neighbours = np.column_stack([np.bincount(dst, weight * col[src], minlength=len(points))
                                      for col in values.T])
        neighbours[total == 0] = values[total == 0]
        values = 0.5 * (values + neighbours)
    return values


def _patch(points, edges, weights, dirty, centre, size, names, smooth):
    """Keep unrelated influences and taper into the original weights at the boundary."""
    if size < 1e-9:
        return
    offset = points - centre
    near = np.flatnonzero(np.einsum("ij,ij->i", offset, offset) < size * size)
    if len(near) < 8:
        return
    original = np.array([[weights[i].get(name, 0.) for name in names] for i in near])
    mass = original.sum(axis=1)
    good = mass > 0.5
    if np.count_nonzero(good) < 8:
        return
    ids = near[good]
    mass = mass[good, None]
    before = original[good] / mass
    index = np.full(len(points), -1, dtype=np.int32)
    index[ids] = np.arange(len(ids))
    local = index[edges]
    local = local[(local >= 0).all(axis=1)]
    if not len(local):
        return
    after = smooth(points[ids], local, before, size)
    fade = np.clip(3. * (1. - np.linalg.norm(offset[ids], axis=1) / size), 0., 1.)[:, None]
    fade *= np.clip(4. * (mass - 0.5), 0., 1.)
    target = before + fade * (after - before)
    for row in np.flatnonzero(np.max(np.abs(target - before), axis=1) > 1e-5):
        i = int(ids[row])
        for name, value in zip(names, target[row] * mass[row, 0]):
            if value > 1e-6:
                weights[i][name] = float(value)
            else:
                weights[i].pop(name, None)
        dirty.add(i)


def _limb(count, grid=None):
    """Blend the share carried by the limb without flattening its twist distribution."""
    def smooth(points, edges, before, size):
        fraction = before[:, :count].sum(axis=1, keepdims=True)
        desired = _diffuse(points, edges, fraction, size * 0.32)
        if grid:
            desired = grid(points, np.hstack((desired, 1. - desired)))[:, :1]
        after = np.zeros_like(before)
        for start, end, mass, target in ((0, count, fraction, desired),
                                         (count, None, 1. - fraction, 1. - desired)):
            prior = before[:, start:end]
            share = np.divide(prior, mass, out=np.zeros_like(prior), where=mass > 1e-8)
            share[mass[:, 0] <= 1e-8, 0] = 1.
            after[:, start:end] = share * target
        return after
    return smooth


def _neck(start, end, up, jaw):
    """Keep the throat with the neck, tapering jaw influence towards the collar."""
    def smooth(points, edges, before, size):
        after = before.copy()
        height = np.dot(end - start, up)
        if jaw and height > 1e-9:
            t = np.clip((points - start) @ up / height, 0., 1.)
            removed = after[:, 4] * (1. - t * t * (3. - 2. * t))
            after[:, 4] -= removed
            after[:, 1] += removed * (1. - t)
            after[:, 2] += removed * t
        # Redistribute only the combined neck and head weight.
        moving = after[:, 1:4]
        total = moving.sum(axis=1, keepdims=True)
        avg = _diffuse(points, edges, moving, size * 0.32)
        moving[:] = avg * total / np.maximum(avg.sum(axis=1, keepdims=True), 1e-8)
        return after
    return smooth


def blend(points, edges, into, bones, groups, weights, dirty, spatial_average):
    """Use fitted bone lengths in the same space as the vertex positions."""
    def point(co):
        return into[:3, :3] @ np.asarray(co) + into[:3, 3]

    edges = edges.reshape((-1, 2))
    if not len(edges):
        return
    for side in ("L", "R"):
        for limb, base in (("upper_arm", ("shoulder." + side, "breast." + side, "spine.003", "spine.002")),
                           ("thigh", ("pelvis." + side, "spine", "spine.001"))):
            proximal = "DEF-" + limb + "." + side
            chain = sorted(g for g in groups if g == proximal or g.startswith(proximal + "."))
            trunk = ["DEF-" + g for g in base if "DEF-" + g in groups]
            if proximal not in chain or not trunk:
                continue
            pivot = point(bones[proximal].head_local)
            length = max(np.linalg.norm(point(bones[g].tail_local) - pivot) for g in chain)

            def by_position(p, values):
                axes = into[:3, :3] @ np.array(bones[proximal].matrix_local)[:3, :3]
                axes /= np.maximum(np.linalg.norm(axes, axis=0), 1e-12)
                return spatial_average((p - pivot) @ axes / (length * 0.12), values)

            grid = by_position if limb == "upper_arm" else None
            _patch(points, edges, weights, dirty, pivot, length * 0.8, chain + trunk, _limb(len(chain), grid))
    neck = ["DEF-spine.%03d" % i for i in range(3, 7)]
    if all(n in groups for n in neck):
        start, end = (point(bones[n].head_local) for n in neck[1::2])
        span = np.linalg.norm(end - start)
        names = neck + [n for n in ("DEF-jaw", "DEF-shoulder.L", "DEF-shoulder.R") if n in groups]
        up = point(bones[neck[-1]].tail_local) - end
        _patch(points, edges, weights, dirty, 0.5 * (start + end), 2. * span, names,
               _neck(start, end, up, "DEF-jaw" in groups))
