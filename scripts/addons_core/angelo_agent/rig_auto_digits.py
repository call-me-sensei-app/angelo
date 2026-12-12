# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure extended fingers by connected surface branches beyond the webs, in the body's frame.

The shorter branch that leaves the palm first identifies the thumb side even on a rolled hand.
Only accept a complete fan of four shafts plus that thumb. A mitten, ambiguous mesh or very
dense hand keeps the reference shape and the person's markers. No vertex or face labels needed.
"""

import numpy as np

from .rig_auto_body import parts

LONG = ("INDEX", "MIDDLE", "RING", "PINKY")
MAX_LOCAL = 60000  # Bound the repeated component search even on an unremeshed sculpt.


def _unit(v):
    return v / max(float(np.linalg.norm(v)), 1e-12)


def _islands(points, triangles, u):
    """An early, shorter thumb branch, then the first cut with four distinct long fingers."""
    thumb = None
    branches_seen = []
    for cut in np.arange(0.28, 0.80, 0.03):
        selected = triangles[np.all(u[triangles] >= cut, axis=1)]
        branches = [ids for ids in parts(points, selected)
                    if len(ids) >= 6 and np.ptp(u[ids]) > 0.065]
        if len(branches) < 2:
            continue
        branches.sort(key=lambda ids: -float(u[ids].max()))
        if thumb is None and len(branches) in (2, 5) and u[branches[-1]].max() < 0.85:
            thumb = branches[-1]
        branches_seen.extend(branches)
        if len(branches) < 4 or thumb is None:
            continue
        long = [ids for ids in branches if not np.intersect1d(ids, thumb).size]
        if len(long) == 4 and min(u[ids].max() for ids in long) > u[thumb].max() + 0.025:
            # The little finger can separate before its neighbours. Use its own first web.
            for part in reversed(branches_seen):
                overlap = [i for i, shaft in enumerate(long) if shaft[0] in part]
                if len(overlap) == 1 and not np.intersect1d(thumb, part).size:
                    long[overlap[0]] = part
            return thumb, long
    return None


def _ends(points, u, ids):
    """Centres at the web and the fingertip, with sparse caps handled by their furthest point."""
    cut = u[ids]
    near = points[ids[cut < cut.min() + 0.065]].mean(axis=0)
    cap = points[ids[cut > cut.max() - 0.022]].mean(axis=0)
    return near, cap


def measure(vertices, triangles, wrist, tip, side):
    """Hand measurements, or None without clear separation."""
    length = float(np.linalg.norm(tip - wrist))
    if not len(triangles) or length < 1e-8:
        return None
    along = (tip - wrist) / length
    rel = (vertices - wrist) / length
    u = rel @ along
    keep = (u > 0.2) & (u < 1.22) & ((np.einsum('ij,ij->i', rel, rel) - u * u) < 0.75 ** 2)
    ids = np.flatnonzero(keep)
    if not 30 <= len(ids) <= MAX_LOCAL:
        return None
    local = triangles[keep[triangles[:, 0]]]
    local = local[np.all(keep[local], axis=1)]
    band = (np.abs(u) < 0.23) & (np.einsum("ij,ij->i", rel, rel) < 0.48 ** 2)
    cuff, cuff_u = rel[band], u[band]
    points, u = rel[ids], u[ids]
    result = _islands(points, np.searchsorted(ids, local), u)
    if not result:
        return None
    thumb, shafts = result
    near, caps = np.array([_ends(points, u, branch) for branch in shafts]).transpose(1, 0, 2)
    centre = near.mean(axis=0)
    offsets = near - centre
    offsets -= np.outer(offsets @ along, along)
    _, axis = np.linalg.eigh(offsets.T @ offsets)
    across = axis[:, -1]
    thumb_web, thumb_tip = _ends(points, u, thumb)
    if (thumb_tip - centre) @ across > 0:
        across = -across
    order = np.argsort(near @ across, kind="stable")
    spread = np.diff(near[order] @ across)
    width = float(spread.sum())
    if (not 0.12 < width < 0.75 or spread.min() < 0.12 * width or
            (near[order[0]] - thumb_tip) @ across < 0.05 * width):
        return None
    dorsal = side * _unit(np.cross(along, across))
    if np.ptp(near @ dorsal) > 0.45 * width:
        return None

    def world(p):
        return wrist + p * length

    # Centre the wrist in the narrow section just before the palm broadens. Avoid
    # bias to one side from denser triangles by using the cross-section bounds.
    centre_wrist = np.zeros(3)
    best = float("inf")
    plane = np.array([across, dorsal])
    for section in np.linspace(-0.08, 0.18, 14):
        ring = cuff[np.abs(cuff_u - section) < 0.045]
        if len(ring) < 14:
            continue
        lo, hi = np.percentile(ring @ plane.T, [4, 96], axis=0)
        score = np.linalg.norm(hi - lo)
        if score < best:
            best = score
            centre_wrist = section * along + (lo + hi) @ plane / 2

    # The web sits a short way out from the knuckle. Keep the observed spacing across the palm,
    # backing up by a fraction of its width, and keep the splay at the ends.
    fingers = {}
    for digit, i in zip(LONG, order):
        start = near[i] - 0.23 * width * _unit(caps[i] - near[i])
        if (caps[i] - start) @ along < 0.12:
            return None
        fingers[digit] = (world(start), world(caps[i]))
    root = 0.5 * (centre_wrist + thumb_web)
    root += 0.12 * width * dorsal
    fingers["THUMB"] = (world(root), world(thumb_tip))
    return {"fingers": fingers, "across": across, "dorsal": dorsal, "arch": float(centre @ dorsal) * length,
            "wrist": world(centre_wrist)}


def fit_to_markers(measurement, wrist, tip):
    """Move the entire measured fan with a wrist or middle fingertip edit, in both preview and build."""
    from .rig_auto_fit import Map
    fingers = measurement["fingers"]
    mapping = Map(measurement["wrist"], fingers["MIDDLE"][1], wrist, tip)
    return dict(measurement, wrist=wrist, dorsal=mapping.axis(measurement["dorsal"]),
                across=mapping.axis(measurement["across"]),
                fingers={d: (mapping.point(base), mapping.point(end)) for d, (base, end) in fingers.items()})
