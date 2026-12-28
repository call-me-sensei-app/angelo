# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep contact projection from folding a support over itself before draping."""


def regularize_pin_offsets(rest, projected, edges, pin_weights):
    """Correct reversed support edges in place before capturing pin targets.

    Across a ridge on a collider, adjacent vertices can project in opposite
    directions. Relax only the *offsets* of displaced pins near a reversal.
    The original cut, clear anchors, disconnected panels and free cloth are
    not smoothing targets. The solver still checks actual contact afterwards.
    """
    import numpy as np

    a, b = edges.T
    supported = (pin_weights[a] > 0) & (pin_weights[b] > 0)
    if not np.any(supported):
        return
    a, b = a[supported], b[supported]
    span = rest[b] - rest[a]
    lengths = np.linalg.norm(span, axis=1)
    reversed_edges = (lengths > 1e-9) & (np.einsum("ij,ij->i", projected[b] - projected[a], span) <= 0)
    if not np.any(reversed_edges):
        return

    # Work on compact support indices. Inverse length weighting accounts
    # for densely sampled rolled edges next to much wider fabric panels.
    ids, local = np.unique(np.concatenate((a, b)), return_inverse=True)
    a, b = np.split(local, 2)
    i, j = local, np.concatenate((b, a))
    weights = np.tile(1.0 / np.maximum(lengths, 1e-9), 2)
    weights /= np.bincount(i, weights)[i]
    offset = projected[ids] - rest[ids]
    distance = np.linalg.norm(offset, axis=1)
    moved = distance > 1e-9
    direction = offset / np.maximum(distance[:, None], 1e-9)
    active = np.zeros(len(ids), dtype=bool)
    active[a[reversed_edges]] = active[b[reversed_edges]] = True
    active &= moved
    delta = offset.copy()
    # Damped Jacobi with a unilateral constraint along each original push.
    # Grow by at most one edge per iteration, stopping at untouched pins.
    # A positive dot product alone can hide an almost collapsed edge.
    # Require the reversed edges to recover most of their original span
    # along the cut, with bounded work for conflicting contact constraints.
    start, end = a[reversed_edges], b[reversed_edges]
    tangent = span[reversed_edges] / lengths[reversed_edges, None]
    for step in range(128):
        active[i[active[j]]] = True
        active &= moved
        average = np.stack([np.bincount(i, weights * axis[j]) for axis in delta.T], axis=1)
        delta[active] += (2.0 / 3.0) * (average[active] - delta[active])
        short = np.einsum("ij,ij->i", offset - delta, direction)
        delta += direction * np.maximum(short, 0.0)[:, None]
        if (step + 1) % 8 == 0:
            change = np.einsum("ij,ij->i", delta[end] - delta[start], tangent)
            if np.all(change >= -.25 * lengths[reversed_edges]):
                break

    candidate = rest[ids] + delta
    flipped = (lengths > 1e-9) & (np.einsum("ij,ij->i", candidate[b] - candidate[a], span) <= 0)
    if not np.any(flipped & ~reversed_edges) and np.any(reversed_edges & ~flipped):
        projected[ids[active]] = candidate[active]


def align_pinned_seam_targets(pin_targets, seam_pairs, pin_weights, max_gap_m=0.18):
    """Snap mutually pinned seam-pair targets to their midpoint so shoulder/collar pins close seams."""
    import numpy as np

    if seam_pairs is None or len(seam_pairs) == 0:
        return
    sa, sb = seam_pairs[:, 0], seam_pairs[:, 1]
    both_p = (pin_weights[sa] > 1e-4) & (pin_weights[sb] > 1e-4)
    if not np.any(both_p):
        return
    pa, pb = sa[both_p], sb[both_p]
    close = np.linalg.norm(pin_targets[pa] - pin_targets[pb], axis=1) <= float(max_gap_m)
    if np.any(close):
        mid = 0.5 * (pin_targets[pa[close]] + pin_targets[pb[close]])
        pin_targets[pa[close]] = mid
        pin_targets[pb[close]] = mid
