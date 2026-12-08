# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which horizontal line the face looks along (doc/angelo/face_expressions.rst, "Finding the head"). numpy only.

A face is mirror-symmetric across the plane through its middle, so its side-to-side axis is the horizontal direction
(5 degree steps) the points are most nearly mirror images across. Read on the whole mesh, a symmetric body's
symmetry is the face's too, and long hair, a ponytail or a hat that make the head alone lopsided average out. A body
standing in a pose (an arm raised, a step taken, the hips turned) is not symmetric: there the head alone is the
better mirror. Each reading's error is a share of its own size, and the axis comes from whichever mirrors itself
better. A head turned on its shoulders is not caught: read on the head's own points, how much better its own axis
fits than the body's overlaps between turned heads and heads whose hair is lopsided (documented limit).

Which of the two ways along that axis is the face's side is decided by ``face_rig_landmarks.propose``.
"""

import numpy as np

from . import face_rig_section as section

STEP = 5.0             # Degrees between the horizontal directions tried.
SAMPLE = 300           # Points mirrored per direction.
TARGETS = 4000         # Points the mirror images are matched against.
HEAD_REACH = 0.75      # Of the head's core width: how far from its middle the head's points are taken.
HEAD_POINTS = 30       # Fewer points than this above the neck: too few to mirror; the whole mesh is read.


def mirror_error(p, axis, sample, targets):
    """How far the points are from mirror images across the plane through their middle square to ``axis``
    (mean nearest-neighbour distance of a sample's mirror images among ``targets``, a share of the points' size). The
    mean, never the median: on a head that is nearly an ellipsoid the face's features are a minority of its points,
    and only they tell the left-right plane from the front-back one."""
    along = p @ axis
    middle = 0.5 * (along.min() + along.max())
    size = float(np.ptp(p, axis=0).max()) or 1.0
    mirrored = sample - 2.0 * np.outer(sample @ axis - middle, axis)
    # Squared distances as |m|^2 + |t|^2 - 2 m.t: one matrix product, not a (sample, targets, 3) array.
    d = (mirrored ** 2).sum(axis=1)[:, None] + (targets ** 2).sum(axis=1)[None, :] - 2.0 * (mirrored @ targets.T)
    return float(np.sqrt(np.maximum(d.min(axis=1), 0.0)).mean()) / size


def _best_side(p, first, second):
    """(error, side axis) of the horizontal direction ``p`` is most nearly mirror-symmetric across."""
    rng = np.random.default_rng(7)
    sample = p[rng.choice(len(p), size=min(SAMPLE, len(p)), replace=False)]
    targets = p[rng.choice(len(p), size=min(TARGETS, len(p)), replace=False)]
    best = None
    for t in np.radians(np.arange(0.0, 180.0, STEP)):
        axis = np.cos(t) * first + np.sin(t) * second
        error = mirror_error(p, axis, sample, targets)
        if best is None or error < best[0]:
            best = (error, axis)
    return best


def _frame(p, up, side):
    facing = np.cross(side, up)
    return facing, p @ np.cross(up, facing), p @ up, p @ facing


def facing_axis(p, triangles, up):
    """(facing, (bottom, top, (across low, across high)), head) for the head in ``p``: ``facing`` is one of the two
    horizontal ways square to the face's side-to-side axis (the caller picks which), the span is
    ``face_rig_section.head_span`` read along it, and ``head`` says the head alone set the axis (the whole mesh
    mirrored itself worse)."""
    helper = np.array([0.0, 0.0, 1.0]) if abs(up[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    first = np.cross(up, helper)
    first /= np.linalg.norm(first)
    second = np.cross(up, first)
    whole, side = _best_side(p, first, second)
    facing, a, b, c = _frame(p, up, side)
    span = section.head_span(a, b, c, triangles)
    bottom, top, (lo, hi) = span
    # The head: above its neck, within reach of its core's middle (arms out or hair beside it left out).
    above = b >= bottom
    core = above & (a >= lo) & (a <= hi)
    if not core.any():
        return facing, span, False
    ca, cc = float(np.median(a[core])), float(np.median(c[core]))
    head = above & (np.hypot(a - ca, c - cc) <= HEAD_REACH * (hi - lo))
    if head.sum() < HEAD_POINTS or head.all():   # A head that is the whole mesh: the same reading.
        return facing, span, False
    own, head_side = _best_side(p[head], first, second)
    if own >= whole or abs(float(head_side @ side)) > np.cos(np.radians(0.5 * STEP)):
        return facing, span, False
    facing, a, b, c = _frame(p, up, head_side)
    return facing, section.head_span(a, b, c, triangles), True
