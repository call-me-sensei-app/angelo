# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Resolve strand crossings in the same angular modes as the motion bake."""

import numpy as np

from hair_motion import swept
from hair_motion.dynamics import deform, length, rotate


_SKIN = 5.e-7


class _Stalled(ValueError):
    """No valid step found within the projection budget."""


def _keys(surface, hits):
    a, b = hits[:2]
    return surface.owners[a[:, 0]], surface.owners[b[:, 0]]


def _pairs(surface, hits):
    if hits is None:
        return []
    return sorted(set(zip(*_keys(surface, hits))))


def _hits(surface, previous, points):
    candidates = surface.candidates(previous, points, _SKIN)
    return swept.advance(previous, points, *candidates, _SKIN)


def _modes(bundle, count):
    if count == 1:
        return bundle.weight
    tip = bundle.weight * bundle.free_arc**2
    return np.concatenate([bundle.weight - tip, tip], axis=2)


def _positions(surface, center, turn):
    i, r = surface.owners, surface.rows
    incoming = turn[i, r-1]
    incoming[r == 0] = 0.
    return center[i, r] + rotate(incoming, surface.offsets)


def _bound(bundle, modes):
    return modes * np.minimum(1., bundle.limit / np.maximum(length(modes), 1.e-12))


def _correction(surface, points, center, modes, mobility, hits, clearance):
    # Use the earliest contact per pair. A later face can already be on
    # the opposite side of a thin clump by the end of the same frame.
    a, b = _keys(surface, hits)
    times = hits[2]
    order = np.lexsort((times, b, a))
    first = order[np.r_[True, (np.diff(a[order]) != 0) | (np.diff(b[order]) != 0)]]
    left, right, _, normal, final = (x[first] for x in hits)
    # A small angular change moves a vertex by theta cross lever. Include
    # the rotation of the section as well as its centerline displacement.
    arms = np.cumsum(np.diff(center, axis=1)[:, :, None] * modes[:, :, :, None], axis=1)

    def jacobian(corners, n):
        support = np.argmin(swept.project(points[corners], n), axis=1)
        vertex = corners[np.arange(len(corners)), support]
        owner, row = surface.owners[vertex], surface.rows[vertex]
        offset = points[vertex] - center[owner, row]
        lever = arms[owner, row-1] + modes[owner, row-1, :, None] * offset[:, None]
        lever[row == 0] = 0.
        return owner, np.cross(lever, n[:, None])

    i, grad_i = jacobian(left, normal)
    j, grad_j = jacobian(right, -normal)
    mass = mobility[i] * np.sum(grad_i**2, axis=(1, 2)) + mobility[j] * np.sum(grad_j**2, axis=(1, 2))
    impulse = np.maximum(0., clearance - final) / np.maximum(mass, 1.e-16)
    delta = np.zeros((len(center), modes.shape[-1], 3))
    np.add.at(delta, i, grad_i * (mobility[i] * impulse)[:, None, None])
    np.add.at(delta, j, grad_j * (mobility[j] * impulse)[:, None, None])
    return delta


def _project(bundle, bends, surface, modes, mobility, rest, decay, clearance):
    """Project contacts forward in time and release corrections exponentially."""
    memory = np.zeros_like(bends[0])
    previous = rest
    changes = []
    for frame in range(1, len(bends)):
        trial = _bound(bundle, bends[frame] + memory * decay)
        contacts = {}
        for iteration in range(20):
            turn = bundle.turns(trial)
            center = deform(bundle.rest, turn)
            points = _positions(surface, center, turn)
            hits = _hits(surface, previous, points)
            if hits is None:
                break
            for i, j, t in zip(*_keys(surface, hits), hits[2]):
                contacts[i, j] = min(contacts.get((i, j), 1.), t)
            if iteration < 8:
                delta = _correction(surface, points, center, modes, mobility, hits, clearance)
                trial = _bound(bundle, trial + delta)
            else:
                # For a jammed group shorten only the offending step. Recheck
                # every pair, including new neighbours, after each reduction.
                active = np.unique(_keys(surface, hits))
                active = active[mobility[active] > 0]
                alpha = 0. if iteration >= 13 else .5
                prior = bends[frame-1, active]
                trial[active] = prior + (trial[active] - prior) * alpha
        else:
            raise _Stalled(f"Could not resolve contact at frame {frame+1}")
        if contacts:
            changes.append(dict(frame=frame+1, iterations=iteration, pairs=[
                [int(i), int(j), round(float(t), 6)] for (i, j), t in sorted(contacts.items())]))
        memory = trial - bends[frame]
        bends[frame] = trial
        previous = points
    return changes


def _mobility(bundle, sections):
    # Thinner locks yield more. A locked guide acts as a stationary obstacle.
    radius = np.array([s.radius.max() for s in sections])
    return (bundle.limit[:, 0, 0] > 0) / np.maximum(radius, 1.e-4)


def solve(bundle, bends, sections, faces, config, fps):
    """Correct in place. Keep the active surface for the final stored-position check."""
    surface = swept.Surface(sections, faces, config["start_arc"])
    modes = _modes(bundle, bends.shape[2])
    mobility = _mobility(bundle, sections)
    rest = _positions(surface, bundle.rest, bundle.turns(bends[0]))
    initial = _pairs(surface, _hits(surface, rest, rest))
    surface.exclude(set(initial))
    decay = np.exp(-1000. / (fps * config["release_ms"]))
    clearance = config["gap_mm"] * .001
    original = bends.copy()
    first = _project(bundle, bends, surface, modes, mobility, rest, decay, clearance)
    second = []
    if first:
        # Smooth only the response to impact over two neighbouring frames.
        # Filtering a valid trajectory can create fresh crossings, so project
        # the result again with a smaller clearance for residual contacts.
        delta = bends - original
        for _ in range(2):
            delta[1:-1] = .25 * (delta[2:] + 2 * delta[1:-1] + delta[:-2])
        bends[:] = _bound(bundle, original + delta)
        second = _project(bundle, bends, surface, modes, mobility, rest, decay, clearance * .5)
    report = dict(start_arc=config["start_arc"], excluded_rest_pairs=[[int(i), int(j)] for i, j in initial],
                  skin_mm=_SKIN * 1000., projection=first, refinement=second, checked_intervals=0)
    return surface, report


def reconcile(surface, bundle, bends, sections, held, config, fps):
    """Give neighbours one chance to yield to the body-limited trajectories."""
    mobility = _mobility(bundle, sections)
    mobility[held] = 0.
    modes = _modes(bundle, bends.shape[2])
    rest = _positions(surface, bundle.rest, bundle.turns(bends[0]))
    decay = np.exp(-1000. / (fps * config["release_ms"]))
    clearance = config["gap_mm"] * .001
    trial = bends.copy()
    try:
        changes = _project(bundle, trial, surface, modes, mobility, rest, decay, clearance * .5)
    except _Stalled as exc:
        # Keep the body-safe path and let the stored mesh check diagnose the conflict.
        return dict(projection=[], stalled=str(exc))
    if changes:
        bends[:] = trial
    return dict(projection=changes)


def check_interval(surface, previous, current):
    """Check final positions after rounding, body retries and any local compression."""
    return _pairs(surface, _hits(surface, previous, current))
