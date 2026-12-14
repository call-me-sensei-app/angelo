# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Estimate small translations of guide ends from sampled polygon intersections."""

import numpy as np
from mathutils.bvhtree import BVHTree

from hair_construction.schema import _fields, _range


# Full refits include collider and fold checks. Bound the work per guide per pass.
_MAX_FITS = 8


def validate(settings, guides):
    _fields(settings, {"version", "from_arc", "to_arc", "start_arc", "max_shift_mm"})
    if type(settings["version"]) is not int or settings["version"] != 1:
        raise ValueError("Unsupported spacing version")
    for key in ("from_arc", "to_arc", "start_arc"):
        _range(settings[key], 0., 1., key)
    if not settings["from_arc"] < settings["to_arc"] <= settings["start_arc"] < 1.:
        raise ValueError("Expected from_arc < to_arc <= start_arc < 1")
    limits = settings["max_shift_mm"]
    if not isinstance(limits, dict) or not limits or limits.keys() - guides.keys():
        raise ValueError("Expected movement limits keyed by guide name")
    for name, limit in limits.items():
        _range(limit, .01, 1000., name)
        comb = guides[name].get("comb")
        if comb and any(comb[k] != settings[k] for k in ("from_arc", "to_arc")):
            raise ValueError(f"Existing comb interval differs for {name!r}")


def _tree(points, faces):
    return BVHTree.FromPolygons(points.tolist(), faces)


def keep_clearances(fitted, name, candidate, max_pairs=None):
    """Require the predicted reduction after the refit, without introducing new pairs."""
    pairs = 0
    for other, tree in fitted.items():
        if other == name or not candidate.overlap(tree):
            continue
        pairs += 1
        if (max_pairs is not None and pairs > max_pairs) or not fitted[name].overlap(tree):
            return False
    fitted[name] = candidate
    return True


def rest_count(fitted):
    trees = list(fitted.values())
    return sum(bool(t.overlap(trees[j])) for i, t in enumerate(trees) for j in range(i))


def _counts(trees):
    counts = np.zeros(len(trees), dtype=int)
    history = []
    for pose in zip(*trees, strict=True):
        total = 0
        for i, tree in enumerate(pose):
            for j in range(i):
                if tree.overlap(pose[j]):
                    counts[i] += 1
                    counts[j] += 1
                    total += 1
        history.append(total)
    return counts, history


def _directions():
    # Axes, face diagonals and box diagonals in parent space. No random restarts.
    steps = np.array(list(np.ndindex(3, 3, 3)), dtype=float) - 1.
    steps = steps[np.any(steps, axis=1)]
    return steps / np.linalg.norm(steps, axis=1, keepdims=True)


def _rank_steps(points, faces, neighbors, current, limit, trials):
    """Score translations before paying for a complete sweep and body fit."""
    def score(offset, poses, cutoff):
        cost = float(offset @ offset) / (limit * limit)
        if cost >= cutoff:
            return cost, 0
        rest_pairs = 0
        for k, (tree, obstacles) in enumerate(zip(poses, neighbors, strict=True)):
            weight = len(points) if k == 0 else 1
            for other in obstacles:
                if tree.overlap(other):
                    cost += weight
                    if k == 0:
                        rest_pairs += 1
                    if cost >= cutoff:
                        return cost, rest_pairs
        return cost, rest_pairs

    initial, trees = current
    cutoff, _ = score(initial, trees, np.inf)
    options = []
    for offset in trials:
        if offset @ offset > limit * limit or np.array_equal(offset, initial):
            continue
        translated = (_tree(p + offset, faces) for p in points)
        cost, pairs = score(offset, translated, cutoff)
        if cost < cutoff:
            options.append((cost, pairs, offset))
            options.sort(key=lambda step: step[0])
            if len(options) >= _MAX_FITS:
                del options[_MAX_FITS:]
                cutoff = options[-1][0]
    return options


def propose(samples, limits, fit):
    """Search translations in mm. fit(name, offset) returns the rebuilt end or None.

    Use fitted geometry for rest. Motion samples remain estimates until the
    next bake, so their vertices and faces keep the original topology.
    """
    names = list(samples)
    geometry = list(samples.values())
    trees = [[_tree(p, faces) for p in poses] for poses, faces in geometry]
    bounds = np.array([np.stack([p.min(1), p.max(1)], axis=1) for p, _ in geometry])
    original = bounds.copy()
    offsets = np.zeros((len(names), 3))
    counts, before = _counts(trees)
    after = before
    directions = _directions()
    fitted = {name: seq[0] for name, seq in zip(names, trees, strict=True)}
    rejected = set()
    attempts = 0
    for iteration in range(2):
        # Most crowded ends move first. Use the name to break ties, independent of JSON order.
        for i in sorted(range(len(names)), key=lambda i: (-counts[i], names[i])):
            name = names[i]
            if name not in limits or not counts[i]:
                continue
            limit = limits[name]
            low, high = original[i].transpose(1, 0, 2)
            # Include the current fitted surface even if fitting moved a row
            # past the translation limit or changed which rows form the end.
            low = np.minimum(low - limit, bounds[i, :, 0])
            high = np.maximum(high + limit, bounds[i, :, 1])
            near = (low <= bounds[:, :, 1]) & (high >= bounds[:, :, 0])
            ids = [j for j in np.flatnonzero(near.all(-1).any(-1)) if j != i]
            points, faces = geometry[i]
            neighbors = [[trees[j][k] for j in ids] for k in range(len(points))]
            if iteration == 0:
                trials = np.vstack([directions * limit * r for r in (.2, .4, .6, .8, 1.)])
            else:
                trials = np.vstack([np.zeros(3), offsets[i] + directions * limit * .125,
                                    offsets[i] + directions * limit * .3, directions * limit * .95])
            current = offsets[i], trees[i]
            ranked = _rank_steps(points, faces, neighbors, current, limit, trials.round(5))
            for _, predicted, step in ranked:
                attempts += 1
                candidate = fit(name, step)
                if candidate is None:
                    rejected.add(name)
                    continue
                rest, polygons = candidate
                tree = _tree(rest, polygons)
                if not keep_clearances(fitted, name, tree, predicted):
                    rejected.add(name)
                    continue
                offsets[i] = step
                bounds[i] = original[i] + step
                bounds[i, 0] = rest.min(0), rest.max(0)
                trees[i] = [tree] + [_tree(p + step, faces) for p in points[1:]]
                break
        counts, after = _counts(trees)
    changes = {name: offset.tolist() for name, offset in zip(names, offsets) if offset.any()}
    return changes, dict(pairs_before=before, estimated_pairs_after=after, fitted_rest_pairs=after[0],
                         fit_attempts=attempts, rejected_trials=sorted(rejected))
