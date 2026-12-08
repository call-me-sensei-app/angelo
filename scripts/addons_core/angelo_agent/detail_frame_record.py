# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panels frame record's one schema, its validation, the frame admission rule and the sample fit.

Blender writes the same schema (``object_angelo_frame_record.cc``): ``{"r": 2, "b", "m", "n", "v", "mods"}``, the
observation being the object's own matrix rows, its mesh's full name, vertex count and sampled positions, and each
modifier's entry ``{"a": axes rows}`` or ``{"p": true}`` (pending: no axes yet), with its own observation ``"s"`` when
it was written at a state the record's observation does not describe.
"""

import json

import numpy as np

VERSION = 2
EPS32 = 2.0 ** -24   # float32's unit roundoff: positions and frames are floats.


def sample_indices(count):
    """Up to eight vertices spread over the mesh's index range, without repeats (object_angelo_frame_record.cc's
    sample_indices is the same)."""
    return sorted({((count - 1) * i) // 7 for i in range(8)}) if count else []


MAX_BYTES = 4 << 20   # Larger saved text is no record (Blender's reader has the same limit).


def _finite_array(values, shape):
    """A rows x columns list of JSON numbers (int or float, never bool or text), as Blender's reader takes them."""
    if (not isinstance(values, list) or len(values) != shape[0]
            or any(not isinstance(row, list) or len(row) != shape[1]
                   or any(type(item) not in (int, float) for item in row) for row in values)):
        return None
    try:
        array = np.asarray(values, dtype=np.float64).reshape(shape)
    except (TypeError, ValueError, OverflowError):
        return None
    return array if np.isfinite(array).all() else None


def _observation(record):
    """The observation of a record or an entry's ``"s"``: {b, m, n, v} validated, or None."""
    if not isinstance(record, dict):
        return None
    basis, mesh, count = _finite_array(record.get("b"), (4, 4)), record.get("m"), record.get("n")
    if basis is None or not isinstance(mesh, str) or type(count) is not int or not 0 <= count <= 2 ** 31 - 1:
        return None
    rows = len(sample_indices(count))
    samples = _finite_array(record.get("v"), (rows, 3)) if rows else (np.zeros((0, 3)) if record.get("v") == []
                                                                       else None)
    if not rows and samples is not None:
        return {"b": basis, "m": mesh, "n": count, "v": samples}
    if samples is None:
        return None
    return {"b": basis, "m": mesh, "n": count, "v": samples}


def _uid(key):
    try:
        value = int(key)
    except (TypeError, ValueError):
        return None
    return value if str(value) == key and -2 ** 31 <= value < 2 ** 31 else None


def parse(text):
    """A validated record {"obs": observation or None, "mods": {uid: {"a", "p", "s"}}, "whole": every entry read},
    or None when the text is no record of this schema (not JSON, another version, no modifier table). An unreadable
    entry is left out (its frame is kept as live); an unreadable observation is None (nothing older is followed)."""
    if not isinstance(text, str) or len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        return None
    try:
        record = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or record.get("r") != VERSION or type(record.get("r")) is not int:
        return None
    mods = record.get("mods")
    if not isinstance(mods, dict):
        return None
    entries = {}
    for key, entry in mods.items():
        if _uid(key) is None or not isinstance(entry, dict):
            continue
        if "p" in entry:
            if entry["p"] is not True:
                continue
            axes = None
        else:
            axes = _finite_array(entry.get("a"), (3, 3))
            if axes is None:
                continue
        own = None
        if "s" in entry:
            own = _observation(entry["s"])
            if own is None:
                continue
        entries[key] = {"a": axes, "p": axes is None, "s": own}
    return {"obs": _observation(record), "mods": entries, "whole": len(entries) == len(mods)}


def observation_text(basis, mesh, samples):
    """An observation as the schema writes it."""
    return {"b": [list(map(float, row)) for row in basis], "m": mesh, "n": samples[1],
            "v": [list(map(float, point)) for point in samples[0]]}


def admissible(axes):
    """The frame rule Blender applies (BKE_object_angelo_frame_admissible): as floats, each axis finite with a
    length within [1e-8, 1e8] and the axes independent (|det| > 1e-6 times the product of their lengths, in double),
    so the node's float inverse exists and is finite."""
    try:
        stored = np.asarray(axes, dtype=np.float64)
    except (TypeError, ValueError):
        return False
    if stored.shape != (3, 3) or not np.isfinite(stored).all() or np.abs(stored).max() > 3.0e38:
        return False
    stored = stored.astype(np.float32).astype(np.float64)
    lengths = np.linalg.norm(stored, axis=0)
    if not ((lengths >= 1e-8) & (lengths <= 1e8)).all():
        return False
    return abs(float(np.linalg.det(stored))) > 1e-6 * float(np.prod(lengths))


def near(a, b, atol):
    """``np.allclose`` (its default rtol too) without its overhead on these small arrays."""
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    return a.shape == b.shape and bool((np.abs(a - b) <= atol + 1e-5 * np.abs(b)).all())


def same_axes(live, recorded):
    """Live float axes equal to recorded ones: recorded doubles round to the floats the sockets hold."""
    live = np.asarray(live, dtype=np.float32)
    recorded = np.asarray(recorded, dtype=np.float64)
    return live.shape == recorded.shape and bool(
        (np.abs(live.astype(np.float64) - recorded) <= 4 * EPS32 * np.abs(recorded) + 1e-30).all())


def same_samples(observation, mesh, samples):
    """Whether ``observation`` still describes the mesh: same mesh, count and sampled positions, exactly (both are
    the floats the mesh holds)."""
    points, count = samples
    return (observation is not None and observation["m"] == mesh and observation["n"] == count
            and np.array_equal(observation["v"], np.asarray(points, dtype=np.float64).reshape(-1, 3)))


FLAT = "flat"   # sampled_change's answer for an apply-like change of a flat mesh it cannot verify.


def sampled_change(before, after, old_samples, new_samples):
    """D (old local to new local) when the object's own matrix (``before`` -> ``after``, 4x4) and its mesh changed
    together with every sampled vertex where it was in the parent's space, up to one common move, within the float
    error of each component; else None (``FLAT`` when it looked like one on a flat mesh). The samples verify D only across the directions they span: on a flat mesh
    the normal direction is unverified, so a D that changes it (a scale or turn out of the plane) is declined, as an
    ordinary edit batched with such a change would look the same. Declined too when the matrix is not invertible."""
    before, after = np.asarray(before, dtype=np.float64), np.asarray(after, dtype=np.float64)
    old = np.asarray(old_samples, dtype=np.float64).reshape(-1, 3)
    new = np.asarray(new_samples, dtype=np.float64).reshape(-1, 3)
    if old.shape != new.shape or len(old) < 3 or np.array_equal(old, new) or np.array_equal(before, after):
        return None
    if np.linalg.cond(after[:3, :3]) > 1e10:
        return None
    lin_b, lin_a = before[:3, :3], after[:3, :3]
    change = np.linalg.inv(lin_a) @ lin_b
    _u, spread, directions = np.linalg.svd(old - old.mean(axis=0))
    if not spread[0] > 0.0 or spread[1] < 1e-4 * spread[0]:
        return None   # A line or a point: two directions unverified.
    flat_unverified = spread[2] < 1e-4 * spread[0] and np.abs(change @ directions[2] - directions[2]).max() > 1e-6
    p_old, p_new = old @ lin_b.T + before[:3, 3], new @ lin_a.T + after[:3, 3]
    moved = p_old - p_new
    residual = moved - moved.mean(axis=0)
    # Each component's float error: the positions' products with each matrix and the translations, both sides.
    scale = np.abs(old) @ np.abs(lin_b).T + np.abs(new) @ np.abs(lin_a).T + np.abs(before[:3, 3]) + np.abs(
        after[:3, 3])
    bound = 16 * EPS32 * (scale + scale.max(axis=0)) + 1e-12
    if (np.abs(residual) > bound).any():
        return None
    if flat_unverified:
        return FLAT   # Flat, and D moves the normal: an apply cannot be told from an edit batched with a scale.
    return None if near(change, np.eye(3), 1e-7) else change   # A location-only apply: no frame change.
