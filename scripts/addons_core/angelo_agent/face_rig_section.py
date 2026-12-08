# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a head ends on whatever it sits on (doc/angelo/face_expressions.rst, "Finding the head"). numpy only.

A head can be a mesh of its own, a bust, or the top of a whole character in one mesh with arms out, hair down to the
hips, a collar, headphones round the neck. The total width of the mesh at each height says little there: hair and
arms hide the neck. The mesh's own cross-sections do not: at each height the triangles crossing the plane are joined
through the edges they share into separate loops (the neck, each lock of hair, each arm, a collar), and the head is
followed down as the **core** loop: the one closed around the body's middle (a ray from the middle crosses it an odd
number of times in all four directions), and of several such loops (hair round a skull, a collar round a neck) the one
most like the core of the height above. The neck is where the core is narrowest between the head and the body below:
the core's area falls to a valley under the head and grows again by ``GROW`` below it. A head on its own, neck and all,
has no such valley and ends at the mesh's bottom.

Coordinates are the head's own (across, up, forward), as ``face_rig_landmarks`` reads it.
"""

import numpy as np

SLICES = 128           # Cross-sections from the mesh's top to its bottom.
NECK = 0.85            # Of the head's widest core: a core this narrow under it is a neck, not a jaw.
HEAD_TALL = 0.6        # Of the head's widest core: a head is at least this tall above its neck.
GROW = 1.5             # Of the neck's core area: the body below the neck is at least this much larger.
EDGES = ((0, 1), (1, 2), (2, 0))


def _labels(pairs, count):
    """Connected component label of each of ``count`` items joined by ``pairs`` (min-label propagation)."""
    labels = np.arange(count)
    if not len(pairs):
        return labels
    u, v = pairs[:, 0], pairs[:, 1]
    while True:
        low = np.minimum(labels[u], labels[v])
        before = labels.copy()
        np.minimum.at(labels, u, low)
        np.minimum.at(labels, v, low)
        labels = labels[labels]
        if np.array_equal(labels, before):
            return labels


def loops(a, b, c, triangles, height):
    """The loops the plane ``up == height`` cuts: a list of (segments (n, 2, 2) in (across, forward), bounds
    (a0, a1, c0, c1)), one per set of crossed triangles joined through shared edges."""
    tb = b[triangles]
    crossing = (tb.min(axis=1) < height) & (tb.max(axis=1) >= height)
    tris = triangles[crossing]
    if not len(tris):
        return []
    n = len(tris)
    keys, owners, points = [], [], []
    for i, j in EDGES:
        vi, vj = tris[:, i], tris[:, j]
        cut = (b[vi] < height) != (b[vj] < height)
        vi, vj = vi[cut], vj[cut]
        t = (height - b[vi]) / (b[vj] - b[vi])
        points.append(np.stack([a[vi] + t * (a[vj] - a[vi]), c[vi] + t * (c[vj] - c[vi])], axis=1))
        keys.append(np.minimum(vi, vj).astype(np.int64) * (int(b.size) + 1) + np.maximum(vi, vj))
        owners.append(np.flatnonzero(cut))
    keys, owners, points = np.concatenate(keys), np.concatenate(owners), np.concatenate(points)
    order = np.argsort(keys, kind="stable")
    same = np.flatnonzero(keys[order][1:] == keys[order][:-1])
    labels = _labels(np.stack([owners[order][same], owners[order][same + 1]], axis=1), n)
    # Each crossed triangle has exactly two cut edges (one side of the plane holds one or two of its corners): its
    # segment joins their two points.
    segments = points[np.argsort(owners, kind="stable")].reshape(n, 2, 2)
    out = []
    for label in np.unique(labels):
        seg = segments[labels == label]
        flat = seg.reshape(-1, 2)
        out.append((seg, (float(flat[:, 0].min()), float(flat[:, 0].max()),
                          float(flat[:, 1].min()), float(flat[:, 1].max()))))
    return out


def encloses(segments, point):
    """Whether the loop's segments close around ``point``: rays from it along +across, -across, +forward and
    -forward each cross them an odd number of times (an open shell, a lock of hair behind a neck, does not)."""
    p, q = segments[:, 0] - point, segments[:, 1] - point
    for axis in (0, 1):
        other = 1 - axis
        straddle = (p[:, other] > 0) != (q[:, other] > 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            at = p[:, axis] + (q[:, axis] - p[:, axis]) * (-p[:, other]) / (q[:, other] - p[:, other])
        hits = at[straddle]
        if (hits > 0).sum() % 2 == 0 or (hits < 0).sum() % 2 == 0:
            return False
    return True


def _area(bounds):
    return max(bounds[1] - bounds[0], 1e-12) * max(bounds[3] - bounds[2], 1e-12)


def core(a, b, c, triangles, slices=SLICES):
    """The core down the mesh from its top, lazily: (height, bounds or None) per height. It starts at the first height
    with a loop across the body's middle (the median across of its vertices: a prop in one hand moves it little) and
    goes on through the loop that encloses the last core's centre and is most like it in size and place."""
    top, bottom = float(b.max()), float(b.min())
    middle = float(np.median(a))
    size = max(float(np.ptp(a)), float(np.ptp(c)), 1e-12)
    last = None
    for height in np.linspace(top, bottom, slices + 2)[1:-1]:
        cut = loops(a, b, c, triangles, height)
        if last is None:
            pick = min((loop for loop in cut if loop[1][0] <= middle <= loop[1][1]), key=lambda loop: _area(loop[1]),
                       default=None)
        else:
            centre = np.array([0.5 * (last[0] + last[1]), 0.5 * (last[2] + last[3])])

            def unlike(loop, centre=centre, last=last):
                bounds = loop[1]
                shift = np.hypot(0.5 * (bounds[0] + bounds[1]) - centre[0], 0.5 * (bounds[2] + bounds[3]) - centre[1])
                return abs(np.log(_area(bounds) / _area(last))) + shift / size
            around = [loop for loop in cut if encloses(loop[0], centre)]
            # A mesh with holes (a body cut where a separate head sits) has no closed loop there: the loops whose
            # bounds hold the centre stand in.
            around = around or [loop for loop in cut if loop[1][0] <= centre[0] <= loop[1][1]
                                and loop[1][2] <= centre[1] <= loop[1][3]]
            pick = min(around, key=unlike, default=None)
        if pick is not None:
            last = pick[1]
        yield float(height), (pick[1] if pick is not None else None)


def head_span(a, b, c, triangles, slices=SLICES):
    """(bottom, top, (across low, across high)) of the head: from the core's top to its neck (or the mesh's bottom),
    and the across span of the core over that height (hair or arms beside the head left out)."""
    step = (float(b.max()) - float(b.min())) / (slices + 1)
    top = bottom = None
    widest = valley = 0.0
    spans, neck = [], None
    for height, bounds in core(a, b, c, triangles, slices):
        if bounds is None:
            continue
        if top is None:
            top = min(float(b.max()), height + step)
        width, area = bounds[1] - bounds[0], _area(bounds)
        if valley and area > GROW * valley:
            if top - neck[0] >= HEAD_TALL * widest and neck[1][1] - neck[1][0] < NECK * widest:
                bottom = neck[0]
                break
        spans.append((height, bounds))
        if width > widest:
            widest, valley = width, 0.0
        elif top - height >= HEAD_TALL * widest and (not valley or area < valley):
            valley, neck = area, (height, bounds)
    if top is None:
        return float(b.min()), float(b.max()), (float(a.min()), float(a.max()))
    bottom = float(b.min()) if bottom is None else bottom
    spans = [bounds for height, bounds in spans if height >= bottom]
    return bottom, top, (min(s[0] for s in spans), max(s[1] for s in spans))


FEET = 0.03            # Of the mesh's height: the band above its lowest point that holds the soles.
ANKLES = (0.06, 0.10)  # Of the mesh's height: the band that holds the ankles.
BODY = 3.0             # Head heights: a mesh at least this tall is a body standing on its feet.
TOES = 0.01            # Of the mesh's height: how much further the toes reach than the heels to count.


def feet_forward(b, c, head_tall):
    """+1 or -1: the way along ``c`` the feet point (the toes reach past the ankles much further than the heels do),
    or 0 when the mesh is no standing body (shorter than ``BODY`` heads) or its feet do not show it (a long skirt).
    ``b`` and ``c`` are of surface samples (``face_rig_mesh.surface_samples``): a coarse mesh has no vertex at its
    ankles."""
    bottom, height = float(b.min()), float(np.ptp(b))
    if not head_tall or height < BODY * head_tall:
        return 0
    soles = c[b <= bottom + FEET * height]
    ankles = c[(b >= bottom + ANKLES[0] * height) & (b <= bottom + ANKLES[1] * height)]
    if len(soles) < 3 or len(ankles) < 3:
        return 0
    ahead = (soles.max() - ankles.max()) - (ankles.min() - soles.min())   # Toes past the ankles, less heels behind.
    return int(np.sign(ahead)) if abs(ahead) >= TOES * height else 0
