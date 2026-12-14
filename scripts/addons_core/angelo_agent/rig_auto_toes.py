# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fit five toe chains from an unlabelled forefoot surface. NumPy only.

The tips on a bare foot often overlap in space. A cut across the mesh still
reveals five distinct ends. Trace back along edges so that a vertex on one
toe cannot move with an adjacent tip just because it is closer in space.
"""

import heapq
from dataclasses import dataclass

import numpy as np

from .rig_auto_body import parts

DIGITS = ("big", "second", "middle", "fourth", "little")
MAX_VERTICES = 12000  # Bound the local topology search on very dense sculpts.


@dataclass
class Digit:
    joints: np.ndarray
    indices: np.ndarray
    shares: np.ndarray  # Existing toe weight split among the shared hinge and the phalanges.


def _islands(points, edges, mask):
    sub = edges[mask[edges].all(axis=1)]
    if not len(sub):
        return []
    # A repeated endpoint lets the shared triangle component finder handle bare edges.
    return parts(points, sub[:, (0, 1, 0)])


def _tips(points, edges):
    """Find five distinct ends, favouring cuts that expose all five tips well.
    Try oblique cuts for feet with a short outer toe.
    """
    best = None
    for slope in (0., 0.2, 0.4, 0.6, -0.2, -0.4):
        station = points[:, 1] + slope * points[:, 0]
        for cut in np.linspace(0.25, 0.85, 13):
            ends = [j for j in _islands(points, edges, station >= cut) if len(j) >= 8]
            if len(ends) != 5:
                continue
            ends.sort(key=lambda j: np.median(points[j, 0]))
            centres = np.array([np.median(points[j], axis=0) for j in ends])
            gaps = np.diff(centres[:, 0])
            if (min(gaps) < 0.08 or max(gaps) > 3 * np.median(gaps)
                    or np.ptp(centres[:, 2]) > 0.45):
                continue
            depths = np.array([np.percentile(station[j], 98) - cut for j in ends])
            if min(depths) < 0.12 or max(depths) > 3.5 * min(depths):
                continue
            score = np.min(depths) + 0.25 * np.mean(depths)
            if best is None or score > best[0]:
                best = score, ends
    return None if best is None else best[1]


def _flood(neighbours, ends):
    """Multi-source shortest paths on the skin, including the webbing."""
    heap = [(0., k, int(v)) for k, end in enumerate(ends) for v in end]
    heapq.heapify(heap)
    owner = np.full(len(neighbours), -1, dtype=int)
    distance = np.full(len(neighbours), np.inf)
    while heap:
        cost, k, i = heapq.heappop(heap)
        if owner[i] >= 0:
            continue
        owner[i] = k
        distance[i] = cost
        for j, length in neighbours[i]:
            if owner[j] < 0:
                heapq.heappush(heap, (cost + length, k, j))
    return owner, distance


def _regions(points, edges, ends):
    neighbours = [[] for _ in points]
    lengths = np.linalg.norm(points[edges[:, 0]] - points[edges[:, 1]], axis=1)
    for (a, b), length in zip(edges.tolist(), lengths.tolist()):
        neighbours[a].append((b, length))
        neighbours[b].append((a, length))
    owner, _ = _flood(neighbours, ends)
    # Keep both ends of an edge across the web on the common hinge. Fade
    # in along the surface, so even an oblique web cannot tear on lifting.
    seams = np.unique(edges[owner[edges[:, 0]] != owner[edges[:, 1]]])
    _, clearance = _flood(neighbours, [seams])
    return owner, clearance


def _smooth(points, edges, region, ramps):
    """Diffuse joint weights along the surface. Keep the pad and web fixed."""
    fixed = ramps[:, 0] == 0.
    index = np.full(len(points), -1)
    index[region] = np.arange(len(region))
    pairs = index[edges]
    a, b = pairs[(pairs >= 0).all(axis=1)].T
    src, dst = np.r_[a, b], np.r_[b, a]
    weight = 1. / np.maximum(np.linalg.norm(points[region[src]] - points[region[dst]], axis=1), 1e-8)
    weight /= np.bincount(dst, weight)[dst]
    for _ in range(3):
        neighbours = np.zeros_like(ramps)
        np.add.at(neighbours, dst, ramps[src] * weight[:, None])
        ramps = (ramps + neighbours) * 0.5
        ramps[fixed] = 0.
    return ramps


def _digit(points, edges, seed, region, clearance, big):
    """Estimate centreline and split its length, keeping a soft handoff at each joint."""
    # Measure length in the foot's forward direction, independently of the
    # cut. The proximal third of the ball-to-tip span includes the toe pad.
    station = points[:, 1]
    tip = np.percentile(station[seed], 99)
    if tip < 0.18:
        return None
    base = tip / 3.
    start = points[region[np.abs(station[region] - 0.5 * tip) < 0.15 * tip]]
    end = points[region[station[region] >= 0.85 * tip]]
    if not len(start) or not len(end):
        return None
    # A metatarsal runs forward. Limit the influence of a slanted cap on
    # the estimated joint direction, especially on the small outer toes.
    centre = (np.min(start, 0) + np.max(start, 0)) * 0.5
    front = (np.min(end, 0) + np.max(end, 0)) * 0.5
    axis = np.clip((front - centre) / (0.42 * tip), -0.35, 0.35)
    axis[1] = 1.
    head = centre - (centre[1] - base) * axis
    head[1] = base
    fractions = np.array([0., 0.56, 1.] if big else [0., 0.47, 0.76, 1.])
    joints = head + fractions[:, None] * (tip - base) * axis

    # Spread the bend over roughly a pad's thickness. Abrupt weights
    # collapse the underside of short toes before their joints reach a stop.
    u = (station[region] - base) / (tip - base)
    width = np.clip(np.ptp(start[:, 2]) / (tip - base), 0.6, 0.9)
    ramps = np.clip(0.5 + (u[:, None] - fractions[:-1]) / width, 0., 1.)
    # Leave the pad behind the first knuckle on the foot. Fade the whole
    # chain together so the seam cannot inherit just the bent tip.
    ramps[:, 0] = np.clip(u / 0.55, 0., 1.)
    ramps *= np.clip(clearance[region, None] / (0.6 * (tip - base)), 0., 1.)
    # Anchor the proximal crease as well as the webbing before diffusion.
    # Otherwise even a barely moving web vertex can pick up tip rotation.
    ramps[u < 0.1] = 0.
    ramps = _smooth(points, edges, region, ramps)
    shares = -np.diff(ramps, axis=1, prepend=1., append=0.)
    keep = shares[:, 0] < 1.
    if not np.any(keep):
        return None
    return Digit(joints, region[keep], shares[keep])


def measure(points, edges, ball, tip, up, side):
    """Return {digit: Digit} or {} where five independent tips aren't clear.

    Inputs are the vertices already assigned to the shared toe, and their
    internal edges, in the same frame as the marker positions.
    """
    if not 50 <= len(points) <= MAX_VERTICES or not len(edges):
        return {}
    forward = tip - ball
    forward = forward - (forward @ up) * up
    length = np.linalg.norm(forward)
    if length < 1e-9:
        return {}
    forward /= length
    across = np.cross(up, forward) * (1 if side == "L" else -1)
    axes = np.column_stack((across, forward, up))
    local = (points - ball) @ axes
    span = np.percentile(local[:, 1], 99)
    if not 0.45 * length < span < 2. * length:
        return {}
    local /= span
    # Isolated toenails, clothing and disconnected trim cannot be a toe.
    groups = _islands(local, edges, np.ones(len(local), dtype=bool))
    if not groups:
        return {}
    foot = max(groups, key=len)
    if len(foot) < 50:
        return {}
    keep = np.zeros(len(points), dtype=bool)
    keep[foot] = True
    edges = edges[keep[edges].all(axis=1)]
    ends = _tips(local, edges)
    if ends is None:
        return {}
    owner, clearance = _regions(local, edges, ends)
    fitted = {}
    for k, label in enumerate(DIGITS):
        digit = _digit(local, edges, ends[k], np.flatnonzero(owner == k), clearance, k == 0)
        if digit is None:
            return {}
        digit.joints = ball + (span * digit.joints) @ axes.T
        fitted[label] = digit
    return fitted
