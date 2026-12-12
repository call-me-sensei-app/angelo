# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Control the gradient of arm influence across a sewn shoulder."""

from .cloth_refit_weight_math import pack_sparse_row


def _limit_gradient(share, edges, caps):
    """Reduce abrupt changes on short edges. Stop once the remaining changes are negligible."""
    import numpy as np

    result = share.copy()
    i, j = edges.T
    for _ in range(96):
        diff = result[j] - result[i]
        exceed = np.abs(diff) - caps
        active = exceed > 1e-5
        if not np.any(active):
            break
        a, b = i[active], j[active]
        step = np.sign(diff[active]) * exceed[active] * 0.45
        count = np.bincount(a, minlength=len(share)) + np.bincount(b, minlength=len(share))
        delta = np.bincount(a, step, minlength=len(share)) - np.bincount(b, step, minlength=len(share))
        result += delta / np.maximum(count, 1)
    return result


def _assign_chain_fraction(indices, values, arm, chest, upper, fraction):
    """Keep relative influences within each chain, including elbow and shoulder helpers."""
    groups = {int(c): w for c, w in zip(indices, values) if c >= 0 and w > 0}
    arm_weights = {c: w for c, w in groups.items() if c in arm} or {upper: 1.0}
    body_weights = {c: w for c, w in groups.items() if c not in arm} or {chest: 1.0}
    # Add missing support to the main bone. Scaling a small corrective
    # bone up to carry the whole missing fraction creates another crease.
    for weights, anchor, amount in ((arm_weights, upper, fraction), (body_weights, chest, 1.0 - fraction)):
        deficit = amount - sum(weights.values())
        if deficit > 0.0:
            weights[anchor] = weights.get(anchor, 0.0) + deficit
    while len(arm_weights) + len(body_weights) > len(indices):
        largest = arm_weights if len(arm_weights) > len(body_weights) else body_weights
        del largest[min(largest, key=largest.get)]
    updated = {}
    for weights, amount in ((arm_weights, fraction), (body_weights, 1.0 - fraction)):
        factor = amount / sum(weights.values())
        updated.update((c, w * factor) for c, w in weights.items())
    indices[:], values[:] = pack_sparse_row(updated, len(indices))


def blend_armholes(idx, val, points, edges, cloth_mask, ctx, seam_pairs=None):
    """Limit skinning stretch near the shoulder in canonical meters, independently per arm.

    A rotation moves points farther from the pivot more. A fixed number of
    smoothing rings leaves excessive gradients on dense meshes and at the
    hard trunk/arm boundary. Limit the weight jump by edge length divided
    by the local lever arm. Never connect unsewn surfaces by proximity.
    """
    import numpy as np

    frame = ctx.body_frame
    paths = getattr(frame, "arm_paths", None)
    if not paths or not len(edges):
        return
    cols = {name: i for i, name in enumerate(ctx.bone_names)}
    chest = cols.get(frame.bone_roles.get("chest"))
    if chest is None or chest not in ctx.chains["trunk"]:
        return
    for side, sign in (("l", 1), ("r", -1)):
        upper = cols.get(frame.bone_roles.get("upper_arm_" + side))
        chain = ctx.chains["arm_" + side]
        if upper not in chain or side not in paths:
            continue
        joint, elbow = paths[side][:2]
        length = np.linalg.norm(elbow - joint)
        if length < 1e-6:
            continue
        dist = np.linalg.norm(points - joint, axis=1)
        eligible = cloth_mask & ((points[:, 0] - frame.center_x) * sign > 0) & (dist < 1.30 * length)
        rows = np.flatnonzero(eligible)
        if not len(rows):
            continue
        local = np.full(len(points), -1, dtype=np.int32)
        local[rows] = np.arange(len(rows))
        links = local[edges[eligible[edges[:, 0]] & eligible[edges[:, 1]]]]
        if not len(links):
            continue
        arm = np.isin(idx[rows], list(chain))
        share = np.sum(np.where(arm, val[rows], 0.0), axis=1)
        i, j = rows[links.T]
        lever = np.maximum(0.52 * length, 1.05 * (dist[i] + dist[j]))
        caps = np.linalg.norm(points[i] - points[j], axis=1) / lever
        if seam_pairs is not None and len(seam_pairs):
            boundary = len(edges) - len(seam_pairs)
            cap_edge = eligible[edges[:boundary, 0]] & eligible[edges[:boundary, 1]]
            caps[cap_edge.sum():] = 0.0
        result = _limit_gradient(share, links, caps)
        for k in np.flatnonzero(np.abs(result - share) > 1e-5):
            row = rows[k]
            _assign_chain_fraction(idx[row], val[row], chain, chest, upper, result[k])
