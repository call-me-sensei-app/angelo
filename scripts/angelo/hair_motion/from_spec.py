# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Print a starter motion recipe from an Angelo hair spec or a guide construction."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hair_motion.recipe import read_recipe, validate  # noqa: E402


def template(spec, selection=()):
    if "guides" in spec:
        from hair_construction.schema import read
        construction = read(json.dumps(spec))
        ids = list(construction["guides"])
        head = construction["parent"]
        source = "Rest.blend"
        bodies = list(construction["colliders"])
    else:
        ids = [lock["id"] for layer in spec["layers"] for lock in layer["locks"]
               if lock.get("mode") == "spline_3d"]
        head = spec["head_object"]
        source = spec["output_blend"]
        bodies = list(dict.fromkeys([head, *spec.get("anatomy_colliders", [])]))
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Expected one or more uniquely named spline_3d locks")
    unknown = set(selection) - set(ids)
    if unknown:
        raise ValueError(f"Unknown or unsupported lock IDs {sorted(unknown)}")
    # Provide a calm lead-in, a short crosswind and a still tail. Parameters are editable.
    recipe = {
        "version": 1,
        "source_blend": source,
        "head": head,
        "frames": 96,
        "substeps": 6,
        "gravity_m_s2": [0, 0, -9.81],
        "wind_m_s": [[1, 0, 0, 0], [24, 0, 0, 0], [36, 4, 0, 1], [54, 3, 0, 1], [65, 0, 0, 0]],
        "colliders": bodies,
        "clearance_mm": .5,
        "profiles": {"soft": {"pinned": .4, "frequency_hz": 3.6, "damping_ratio": .4,
                              "max_bend_deg": 25., "drag_per_m": .6}},
        "locks": {name: {"profile": "soft"} for name in ids if not selection or name in selection},
    }
    validate(recipe)
    return recipe


def reuse(construction, previous):
    """Carry artist overrides forward into a new guide build, preserving static primary guides."""
    from hair_construction.schema import read

    def snapshot(path):
        with path.open("rb") as stream:
            return stream.read(4 * 1024 * 1024 + 1)

    spec = read(snapshot(construction))
    with previous.open("rb") as stream:
        motion, _ = read_recipe(stream.read(1024 * 1024 + 1))
    if motion["head"] != spec["parent"]:
        raise ValueError("The previous motion and construction must use the same head")
    edits = construction.with_name("grooming.json")
    sources = {}
    if edits.is_file():
        from hair_construction.groom import expand
        original = read(snapshot(construction.with_name("guide-source.json")))
        raw = snapshot(edits)
        if expand(original, raw) != spec:
            raise ValueError("The grooming snapshots differ from the expanded construction")
        sources = {name: data["source"] for name, data in json.loads(raw)["branches"].items()}
    old = motion["locks"]
    locks = {}
    for name in spec["guides"]:
        source = name if name in old else sources.get(name)
        if source in old:
            locks[name] = old[source].copy()
    if not locks:
        raise ValueError("No selected motion locks match this construction")
    motion.update(source_blend="Rest.blend", locks=locks)
    validate(motion)
    return motion


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--reuse", type=Path, help="Apply a previous motion recipe to a new guide build")
    options.add_argument("--lock", action="append", help="Select one or more spline IDs. Repeat per selection")
    args = parser.parse_args()
    if args.reuse:
        recipe = reuse(args.spec, args.reuse)
    else:
        recipe = template(json.loads(args.spec.read_text(encoding="utf-8")), args.lock or ())
    print(json.dumps(recipe, indent=2, ensure_ascii=False))
