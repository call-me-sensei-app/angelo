# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Suggest a separate grooming JSON from a rest build and optional baked poses."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hair_construction import construct, groom, schema, spacing  # noqa: E402
from hair_construction.sweep import surface, sweep  # noqa: E402


def _read(path):
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError(f"File exceeds 4 MiB: {path.name}")
    return raw


def _positions(obj, parent, factor):
    transform = np.array(parent.matrix_world.inverted() @ obj.matrix_world)
    points = np.empty((len(obj.data.vertices), 3), dtype='f')
    obj.data.vertices.foreach_get('co', points.ravel())
    return (points @ transform[:3, :3].T + transform[:3, 3]) * factor


def _ends(name, rows, points, polygons, start):
    if not len(rows) or rows.min() < 0 or rows.max() >= len(rows):
        raise ValueError(f"Invalid row indices on {name!r}")
    counts = np.bincount(rows)
    if not counts.all():
        raise ValueError(f"Missing cross-sections on {name!r}")
    center = np.zeros((len(counts), 3))
    np.add.at(center, rows, points)
    center /= counts[:, None]
    arc = np.r_[0., np.linalg.norm(np.diff(center, axis=0), axis=1).cumsum()]
    selected = arc[rows] >= start * arc[-1]
    remap = selected.cumsum() - 1
    faces = [tuple(int(remap[i]) for i in face) for face in polygons if all(selected[i] for i in face)]
    if not faces:
        raise ValueError(f"No complete faces on {name!r}. Reduce start_arc")
    return selected, faces


def _open(path, spec):
    status = bpy.ops.wm.open_mainfile(filepath=str(path), use_scripts=False, load_ui=False)
    if 'FINISHED' not in status:
        raise ValueError(f"Failed to open {path}")
    if json.loads(bpy.data.texts["Construction.json"].as_string()) != spec:
        raise ValueError(f"Saved construction differs in {path.name}")
    return bpy.context.scene


def _samples(folder, spec, start, takes):
    path = folder / "Rest.blend"
    if any(not frames for _, frames in takes):
        raise ValueError("Select at least one frame from each take")
    if sum(len(frames) for _, frames in takes) > 24:
        raise ValueError("Select at most 24 extra poses")
    scene = _open(path, spec)
    scene.frame_set(1)
    parent = scene.objects[spec["parent"]]
    factor = scene.unit_settings.scale_length * 1000.
    samples, indices = {}, {}
    for name in spec["guides"]:
        obj = scene.objects[name]
        points = _positions(obj, parent, factor)
        rows = np.array([p.value for p in obj.data.attributes["angelo_hair_row"].data])
        polygons = (tuple(p.vertices) for p in obj.data.polygons)
        selected, faces = _ends(name, rows, points, polygons, start)
        indices[name] = selected
        samples[name] = [points[selected]], faces
    if takes:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        for take, frames in takes:
            audit = json.loads((take / "audit.json").read_bytes())
            if audit["source_sha256"] != digest:
                raise ValueError("Expected a motion bake from this rest file")
            scene = _open(take / "Motion.blend", spec)
            for frame in frames:
                if type(frame) is not int or not 1 <= frame <= audit["frames"]:
                    raise ValueError("Sample frame is outside the bake")
                scene.frame_set(frame)
                deps = bpy.context.evaluated_depsgraph_get()
                parent = scene.objects[spec["parent"]].evaluated_get(deps)
                for name, selected in indices.items():
                    obj = scene.objects[name].evaluated_get(deps)
                    samples[name][0].append(_positions(obj, parent, factor)[selected])
        scene = _open(path, spec)
        scene.frame_set(1)
    return scene, {name: (np.stack(points), faces) for name, (points, faces) in samples.items()}


def _comb(guide, step, settings):
    old = guide.get("comb", {}).get("offset_mm", [0., 0., 0.])
    return dict(from_arc=settings["from_arc"], to_arc=settings["to_arc"],
                offset_mm=(np.array(old) + step).round(6).tolist())


def run(folder, settings_path, destination, takes=()):
    if not bpy.app.background:
        raise RuntimeError("Use a separate background process")
    if not destination.is_dir():
        raise ValueError("Expected an existing destination directory")
    spec = schema.read(_read(folder / "construction.json"))
    settings = json.loads(_read(settings_path), object_pairs_hook=schema._unique)
    spacing.validate(settings, spec["guides"])
    if (folder / "grooming.json").is_file():
        raw = _read(folder / "grooming.json")
        original = schema.read(_read(folder / "guide-source.json"))
        if groom.expand(original, raw) != spec:
            raise ValueError("Rebuild after editing the original guide or grooming recipe")
        edits = json.loads(raw)
    else:
        original = spec
        edits = dict(version=1, roots={}, branches={})
    scene, samples = _samples(folder, spec, settings["start_arc"], takes)
    factor = scene.unit_settings.scale_length * 1000.
    obstacles = construct._trees(scene, scene.objects[spec["parent"]], spec, factor)

    def fit(name, offset):
        guide = spec["guides"][name]
        trial = dict(guide, comb=_comb(guide, offset, settings))
        try:
            schema._guide(name, trial)
            rings = sweep(trial, spec["sampling"])
        except ValueError:
            return None
        construct._fit(rings, obstacles, guide.get("clearance_mm", spec["clearance_mm"]))
        points, faces, rows, _ = surface(rings)
        xyz, contacts, fold = construct.check_surface(points, faces, factor, obstacles)
        if contacts or fold:
            return None
        # Refitting can change both the tangent and the arc length at the tip.
        stored = xyz.astype(float) * factor
        try:
            indices, distal = _ends(name, rows, stored, faces, settings["start_arc"])
        except ValueError:
            return None
        return stored[indices], distal

    changes, report = spacing.propose(samples, settings["max_shift_mm"], fit)
    for name, offset in changes.items():
        edits.setdefault("comb", {})[name] = _comb(spec["guides"][name], offset, settings)
    result = (json.dumps(edits, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    groom.expand(original, result)
    report.update(settings=settings, changes_mm=changes, frames=[list(frames) for _, frames in takes])
    output = Path(tempfile.mkdtemp(prefix="spacing-", dir=destination))
    (output / "grooming.json").write_bytes(result)
    (output / "spacing-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Proposed {len(changes)} changes in {output}. Rebuild to check the actual fit.", flush=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("settings", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--take", action="append", nargs=2, default=[], metavar=("BAKE", "FRAMES"))
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    selected = [(Path(path), [int(k) for k in frames.split(",")]) for path, frames in args.take]
    run(args.folder, args.settings, args.destination, selected)
