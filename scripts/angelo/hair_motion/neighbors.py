# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Soft separation between nearby clumps in the reduced angular coordinates.

This approximates contact at samples on moving guides. It intentionally permits
authored layering and cannot certify triangle separation between hair meshes.
"""

import numpy as np


def _anchors(bundle, radii):
    # Select actual rows along the free arc, including short or upturned tips.
    owners, rows, padding = [], [], []
    for i, guide in enumerate(bundle.rest):
        arc = np.r_[0., np.linalg.norm(np.diff(guide, axis=0), axis=1).cumsum()]
        root = np.argmax(bundle.weight[i, :, 0] > 0)
        goals = np.linspace(arc[root], arc[-1], 9)[1:]
        selected = np.unique(np.searchsorted(arc, goals))
        owners.extend([i] * len(selected))
        rows.extend(selected)
        padding.extend([(arc[-1] - arc[root]) / 16.] * len(selected))
    who = np.asarray(owners)
    row = np.asarray(rows)
    return who, row, np.hypot(radii[who, row], padding)


def _constraints(bundle, radii, modes):
    who, row, radius = _anchors(bundle, radii)
    anchors = bundle.rest[who, row]
    # Limit the work for dense grooms. Use the nearest twelve other-guide
    # samples per anchor and remove duplicates regardless of pair order.
    pairs = set()
    for i, p in enumerate(anchors):
        dist = np.linalg.norm(anchors - p, axis=1)
        candidates = np.flatnonzero((who != who[i]) & (dist > 1.e-9) & (dist < 2. * (radius[i] + radius)))
        for j in candidates[np.argsort(dist[candidates], kind="stable")[:12]]:
            pairs.add((min(i, j), max(i, j)))
    if not pairs:
        return None
    a, b = np.asarray(sorted(pairs)).T
    delta = anchors[a] - anchors[b]
    gap = np.linalg.norm(delta, axis=1)
    normal = delta / gap[:, None]
    # Do not disturb existing rest overlaps. Only resist further compression.
    slack = np.maximum(0., gap - radius[a] - radius[b])
    arm = np.diff(bundle.rest, axis=1) * bundle.weight
    weights = [arm]
    if modes == 2:
        tip = arm * bundle.free_arc**2
        weights = [arm - tip, tip]
    levers = np.stack([np.cumsum(w, axis=1)[who, row-1] for w in weights], axis=1)
    # The directional derivative of dot(n, theta x r) is r x n.
    left = np.cross(levers[a], normal[:, None])
    right = np.cross(levers[b], -normal[:, None])
    left *= (bundle.limit[who[a]] > 0)
    right *= (bundle.limit[who[b]] > 0)
    return who[a], who[b], left, right, slack


def separate(bundle, bends, radii, strength):
    """Project both angular modes in place. Report linearized pressure before body retries."""
    constraints = _constraints(bundle, radii, bends.shape[2])
    if constraints is None:
        return dict(pairs=0, before_mm=0., after_mm=0.)
    a, b, left, right, slack = constraints
    denom = np.maximum(np.sum(left**2 + right**2, axis=(1, 2)), 1.e-16)

    def depth(angles):
        projected = np.sum(left * angles[a] + right * angles[b], axis=(1, 2))
        return np.maximum(0., -slack - projected)

    before = after = 0.
    for angles in bends:
        intrusion = depth(angles)
        before += intrusion.sum()
        for _ in range(5):
            if intrusion.max() < 1.e-7:
                break
            # Simultaneous updates avoid iteration-order bias between locks.
            active = intrusion > 0.
            # Fade tiny contacts into the average continuously. A discrete
            # count would change the response of every neighbor at onset.
            influence = np.minimum(1., intrusion[active] / (.02 * np.sqrt(denom[active])))
            count = np.bincount(np.r_[a[active], b[active]], weights=np.tile(influence, 2), minlength=len(angles))
            push = (strength * influence * intrusion[active] / denom[active])[:, None, None]
            correction = np.zeros_like(angles)
            np.add.at(correction, a[active], left[active] * push)
            np.add.at(correction, b[active], right[active] * push)
            angles += correction / np.maximum(1, count[:, None, None])
            norm = np.linalg.norm(angles, axis=-1, keepdims=True)
            angles *= np.minimum(1., bundle.limit / np.maximum(norm, 1.e-12))
            intrusion = depth(angles)
        after += intrusion.sum()
    scale = 1000. / (len(bends) * len(a))
    return dict(pairs=len(a), before_mm=float(before * scale), after_mm=float(after * scale))
