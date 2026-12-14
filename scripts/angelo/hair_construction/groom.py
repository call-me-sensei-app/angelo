# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Expand artist-authored splits and root placement into ordinary construction guides."""

from copy import deepcopy
import json

import numpy as np

from hair_construction.schema import _fields, _range, _text, _unique, read
from hair_construction.sweep import sweep


def _landmarks(rings):
    center = rings.mean(1)
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(center, axis=0), axis=1))]
    arc /= arc[-1]
    # First harmonics recover the local width and depth vectors, including roll.
    angle = np.arange(rings.shape[1]) * (2 * np.pi / rings.shape[1])
    axes = np.stack([np.sin(angle), -np.cos(angle)]) * (2 / rings.shape[1])
    half = axes @ (rings - center[:, None])
    return arc, center, half


def _point(frame, t, side=0., outward=0.):
    arc, center, half = frame
    rail = center + side * half[:, 0] + outward * half[:, 1]
    return np.array([np.interp(t, arc, component) for component in rail.T])


def _branch(name, data, source, frame):
    _fields(data, {"source", "path"}, {"roll_deg", "azimuth_deg", "phase", "relief", "clearance_mm"})
    path = data["path"]
    if not isinstance(path, list) or not 3 <= len(path) <= 64:
        raise ValueError(f"Expected 3–64 path entries for {name!r}")
    knots = []
    last = -1.
    for row in path:
        if not isinstance(row, list) or len(row) != 8:
            raise ValueError(f"Expected [arc, side, outward, dx, dy, dz, width, depth] for {name!r}")
        t, side, outward, x, y, z, w, h = row
        _range(t, 0., 1., name)
        if t <= last:
            raise ValueError(f"Arc fractions on {name!r} must increase")
        last = t
        for offset in (side, outward):
            _range(offset, -4., 4., name)
        for offset in (x, y, z):
            _range(offset, -1000., 1000., name)
        point = _point(frame, t, side, outward) + [x, y, z]
        knots.append([*point.round(6).tolist(), w, h])
    branch = {k: v for k, v in source.items() if k not in ("knots_mm", "root_taper_mm", "comb")}
    branch.update({k: v for k, v in data.items() if k not in ("source", "path")})
    branch["knots_mm"] = knots
    return branch


def expand(spec, raw):
    """All attachments refer to the original curves so input order cannot move a root."""
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("Grooming recipe exceeds 4 MiB")
    settings = json.loads(raw, object_pairs_hook=_unique)
    _fields(settings, {"version", "roots", "branches"}, {"comb"})
    if type(settings["version"]) is not int or settings["version"] != 1:
        raise ValueError("Unsupported grooming version")
    roots, branches = settings["roots"], settings["branches"]
    if not isinstance(roots, dict) or not isinstance(branches, dict):
        raise ValueError("Roots and branches must be objects")
    originals = spec["guides"]
    if roots.keys() - originals.keys() or branches.keys() & originals.keys():
        raise ValueError("Unknown root name or duplicate branch name")
    if len(originals) + len(branches) > 256:
        raise ValueError("Expected at most 256 expanded guides")
    output = deepcopy(spec)
    guides = output["guides"]
    cache = {}

    def frame(key, samples):
        _text(key)
        if key not in originals:
            raise ValueError(f"Unknown source guide {key!r}")
        if key not in cache:
            cache[key] = _landmarks(sweep(samples[key], spec["sampling"]))
        return cache[key]

    for name, root in roots.items():
        _fields(root, {"taper_mm"}, {"attach"})
        _range(root["taper_mm"], 0., 1000., name)
        guides[name]["root_taper_mm"] = root["taper_mm"]
        if "attach" in root:
            attach = root["attach"]
            _fields(attach, {"source", "arc"})
            if name == attach["source"]:
                raise ValueError(f"Cannot attach {name!r} to itself")
            _range(attach["arc"], 0., 1., name)
            origin = _point(frame(attach["source"], originals), attach["arc"])
            guides[name]["knots_mm"][0][:3] = origin.round(6).tolist()
    # Split along the repositioned and tapered guides, before mesh fitting.
    cache.clear()
    for name, branch in branches.items():
        if not isinstance(branch, dict) or "source" not in branch:
            raise ValueError(f"Missing branch source for {name!r}")
        source = branch["source"]
        basis = frame(source, guides)
        guides[name] = _branch(name, branch, originals[source], basis)
    # Resolve branches before combing. A split and its parent can be routed independently.
    comb = settings.get("comb", {})
    if not isinstance(comb, dict) or comb.keys() - guides.keys():
        raise ValueError("Expected comb entries keyed by expanded guide names")
    for name, data in comb.items():
        guides[name]["comb"] = data
    return read(json.dumps(output, ensure_ascii=False, allow_nan=False).encode("utf-8"))
