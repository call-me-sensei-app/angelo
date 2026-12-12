# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Strict, data-only motion recipe. The same validation runs in CPython and Angelo."""

import json
import math
from pathlib import Path


LIMITS = {
    "pinned": (0., .95),
    "frequency_hz": (.25, 20.),
    "damping_ratio": (.01, 2.),
    "drag_per_m": (0., 4.),
    "max_bend_deg": (0., 85.),
}


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate key {key!r}")
        result[key] = value
    return result


def _keys(value, fields, path, required=False):
    if not isinstance(value, dict):
        raise ValueError(f"{path} must be an object")
    invalid = value.keys() - fields
    if required:
        invalid |= fields - value.keys()
    if invalid:
        raise ValueError(f"{path} unexpected or missing fields {sorted(invalid)}")


def _number(x, lo, hi, name, integer=False):
    if (type(x) not in ((int,) if integer else (int, float)) or not lo <= x <= hi
            or not math.isfinite(x)):
        raise ValueError(f"{name} should be {'an integer' if integer else 'a number'} in [{lo}, {hi}]")
    return x


def _name(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("Expected a nonempty name")
    return value


def validate(spec):
    if not isinstance(spec, dict):
        raise ValueError("recipe must be an object")
    optional = {"response", "max_section_compression", "strand_contact"}
    _keys({k: v for k, v in spec.items() if k not in optional},
          {"version", "source_blend", "head", "frames", "substeps", "gravity_m_s2",
           "wind_m_s", "colliders", "clearance_mm", "profiles", "locks"}, "recipe", True)
    _number(spec.get("max_section_compression", 0.), 0., .25, "max_section_compression")
    if "strand_contact" in spec:
        contact = spec["strand_contact"]
        _keys(contact, {"start_arc", "release_ms", "gap_mm"}, "strand_contact", True)
        _number(contact["start_arc"], 0., .99, "strand_contact.start_arc")
        _number(contact["release_ms"], 1., 1000., "strand_contact.release_ms")
        _number(contact["gap_mm"], .01, 5., "strand_contact.gap_mm")
    if "response" in spec:
        settings = spec["response"]
        bounds = {"tip_follow": (0., 1.), "tip_frequency_hz": (.25, 20.),
                  "tip_damping_ratio": (.01, 2.), "neighbor_strength": (0., 1.)}
        _keys(settings, bounds.keys(), "response", True)
        for name, value in settings.items():
            _number(value, *bounds[name], name)
    _number(spec["version"], 1, 1, "version", True)
    src = _name(spec["source_blend"])
    if "/" in src or "\\" in src or ":" in src or Path(src).suffix.lower() != ".blend":
        raise ValueError("source_blend must name a sibling Blend file")
    head = _name(spec["head"])
    frames = _number(spec["frames"], 2, 600, "frames", True)
    _number(spec["substeps"], 1, 16, "substeps", True)
    _number(spec["clearance_mm"], 0, 50, "clearance_mm")
    gravity = spec["gravity_m_s2"]
    if not isinstance(gravity, list) or len(gravity) != 3:
        raise ValueError("gravity_m_s2 expects three components")
    for value in gravity:
        _number(value, -50, 50, "gravity_m_s2")
    wind = spec["wind_m_s"]
    if not isinstance(wind, list) or not wind:
        raise ValueError("Provide at least one wind key")
    first = 1
    for key in wind:
        if not isinstance(key, list) or len(key) != 4:
            raise ValueError("Wind keys are [frame,x,y,z] in world coordinates")
        first = _number(key[0], first, frames, "wind frame", True) + 1
        for v in key[1:]:
            _number(v, -40, 40, "wind component")
    bodies = spec["colliders"]
    if not isinstance(bodies, list) or len(bodies) > 128 or len({_name(b) for b in bodies}) != len(bodies):
        raise ValueError("Expected up to 128 distinct named collider meshes")
    profiles, locks = spec["profiles"], spec["locks"]
    if not isinstance(profiles, dict) or not isinstance(locks, dict) or not 1 <= len(locks) <= 256:
        raise ValueError("Expected profiles and 1 to 256 named locks")
    if set(locks).intersection(bodies) or head in locks:
        raise ValueError("Head and colliders cannot be simulated locks")
    for name, config in profiles.items():
        _keys(config, LIMITS.keys(), _name(name))
        for key, value in config.items():
            _number(value, *LIMITS[key], f"{name}.{key}")
    options = {}
    for name, lock in locks.items():
        _keys(lock, LIMITS.keys() | {"profile"}, _name(name))
        profile = _name(lock.get("profile"))
        if profile not in profiles:
            raise ValueError(f"Unknown profile {profile!r} on {name}")
        values = {**profiles[profile], **lock}
        del values["profile"]
        _keys(values, LIMITS.keys(), name, True)
        for key, value in values.items():
            _number(value, *LIMITS[key], f"{name}.{key}")
        options[name] = values
    return options


def read_recipe(raw):
    if len(raw) > 1024 * 1024:
        raise ValueError("Motion recipe exceeds 1 MiB")
    data = json.loads(raw, object_pairs_hook=_unique)
    return data, validate(data)
