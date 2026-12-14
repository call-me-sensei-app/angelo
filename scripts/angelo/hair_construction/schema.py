# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Strict data-only guide descriptions. All geometric dimensions are millimetres."""

import json
from pathlib import Path


def _unique(entries):
    out = {}
    for key, value in entries:
        if key in out:
            raise ValueError(f"Duplicate key {key!r}")
        out[key] = value
    return out


def _fields(data, required, optional=()):
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    missing = required - data.keys()
    extra = data.keys() - required - set(optional)
    if missing or extra:
        raise ValueError(f"Missing {sorted(missing)} or unexpected {sorted(extra)} fields")


def _text(name):
    if not isinstance(name, str) or not name.strip() or "\x00" in name:
        raise ValueError("Expected a nonempty name")


def _range(x, lo, hi, label):
    if type(x) not in (int, float) or not lo <= x <= hi:
        raise ValueError(f"{label} must be a number between {lo} and {hi}")


def _guide(name, g):
    _text(name)
    _fields(g, {"azimuth_deg", "knots_mm"}, {"roll_deg", "relief", "phase", "clearance_mm", "root_taper_mm", "comb"})
    _range(g["azimuth_deg"], -720., 720., name)
    _range(g.get("phase", 0.), -1.e4, 1.e4, name)
    _range(g.get("relief", 0.), 0., .25, name)
    _range(g.get("clearance_mm", 0.), 0., 100., name)
    _range(g.get("root_taper_mm", 0.), 0., 1000., name)
    if "comb" in g:
        comb = g["comb"]
        _fields(comb, {"from_arc", "to_arc", "offset_mm"})
        _range(comb["from_arc"], 0., 1., "from_arc")
        _range(comb["to_arc"], 0., 1., "to_arc")
        if comb["from_arc"] >= comb["to_arc"]:
            raise ValueError(f"Comb arc interval must increase on {name!r}")
        delta = comb["offset_mm"]
        if not isinstance(delta, list) or len(delta) != 3:
            raise ValueError(f"Expected three comb offsets on {name!r}")
        for value in delta:
            _range(value, -1000., 1000., "offset_mm")
    roll = g.get("roll_deg", [0.])
    if not isinstance(roll, list) or not 1 <= len(roll) <= 64:
        raise ValueError(f"Expected 1–64 roll samples on {name}")
    for deg in roll:
        _range(deg, -720., 720., name)
    points = g["knots_mm"]
    if not isinstance(points, list) or not 3 <= len(points) <= 64:
        raise ValueError(f"Expected 3–64 guide points on {name}")
    for i, pt in enumerate(points):
        if not isinstance(pt, list) or len(pt) != 5:
            raise ValueError(f"Expected x, y, z, width and depth at {name} point {i}")
        for x in pt[:3]:
            _range(x, -1.e6, 1.e6, name)
        for x in pt[3:]:
            _range(x, .01 if i < len(points)-1 else 0., 1000., name)
    if points[-1][3:] != [0., 0.]:
        raise ValueError(f"End {name} with zero width and depth")


def read(raw):
    if len(raw) > 4*1024*1024:
        raise ValueError("Guide recipe exceeds 4 MiB")
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    s = json.loads(text, object_pairs_hook=_unique)
    _fields(s, {"version", "source_blend", "parent", "guides", "sampling", "colliders", "clearance_mm"},
            {"material", "sheen"})
    if type(s["version"]) is not int or s["version"] != 1:
        raise ValueError("Unsupported construction version")
    src = s["source_blend"]
    _text(src)
    if any(v in src for v in "/\\:") or Path(src).suffix.lower() != ".blend":
        raise ValueError("Expected a sibling source Blend")
    _text(s["parent"])
    if "material" in s:
        _text(s["material"])
    if "sheen" in s:
        from hair_construction.sheen import validate
        if "material" not in s:
            raise ValueError("Sheen needs a named source material")
        validate(s["sheen"])
    _range(s["clearance_mm"], 0., 100., "clearance_mm")
    sampling = s["sampling"]
    _fields(sampling, {"spacing_mm", "max_sides", "equator_mm", "crown_rise_mm"})
    _range(sampling["spacing_mm"], .1, 100., "spacing_mm")
    _range(sampling["equator_mm"], -1.e6, 1.e6, "equator_mm")
    _range(sampling["crown_rise_mm"], .1, 1.e5, "crown_rise_mm")
    if type(sampling["max_sides"]) is not int or sampling["max_sides"] not in range(6, 33, 2):
        raise ValueError("max_sides must be even and between 6 and 32")
    if not isinstance(s["colliders"], dict) or len(s["colliders"]) > 64:
        raise ValueError("Expected up to 64 named collider meshes")
    for name, mode in s["colliders"].items():
        _text(name)
        if mode not in ("outward", "inward", "two_sided"):
            raise ValueError(f"Invalid collider orientation on {name}")
    if not isinstance(s["guides"], dict) or not 1 <= len(s["guides"]) <= 256:
        raise ValueError("Expected 1–256 named guides")
    for name, guide in s["guides"].items():
        _guide(name, guide)
    return s
