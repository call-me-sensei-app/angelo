# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sample exposed root caps around a saved static guide build in parent space."""

import json
from pathlib import Path

import bpy
from mathutils.bvhtree import BVHTree
import numpy as np


def _geometry(scene, spec, occluders):
    points, faces, caps = [], [], {}
    parent = scene.objects[spec["parent"]]
    inverse = parent.matrix_world.inverted()
    deps = bpy.context.evaluated_depsgraph_get()
    scale = scene.unit_settings.scale_length * 1000.
    names = dict.fromkeys([*spec["guides"], *spec["colliders"], *occluders])
    for name in names:
        obj = scene.objects.get(name)
        if obj is None or obj.type != 'MESH':
            raise ValueError(f"Missing visibility mesh {name!r}")
        obj = obj.evaluated_get(deps)
        mesh = obj.data
        if not mesh.polygons:
            raise ValueError(f"Empty visibility mesh {name!r}")
        xyz = np.empty((len(mesh.vertices), 3), dtype='f')
        mesh.vertices.foreach_get("co", xyz.ravel())
        transform = np.array(inverse @ obj.matrix_world)
        xyz = (xyz @ transform[:3, :3].T + transform[:3, 3]) * scale
        start = len(points)
        points.extend(xyz.tolist())
        faces.extend(tuple(start + i for i in p.vertices) for p in mesh.polygons)
        if name in spec["guides"]:
            # surface() emits a single reversed polygon for the cap after all side faces.
            root = list(mesh.polygons[-1].vertices)
            rows = mesh.attributes.get("angelo_hair_row")
            if rows is None or len(root) < 3 or any(rows.data[i].value != 0 for i in root):
                raise ValueError(f"Expected a static construction root on {name!r}")
            cap = xyz[root]
            center = cap.mean(0)
            delta = cap - center
            area = np.cross(delta, np.roll(delta, -1, axis=0)).sum(0) * .5
            samples = np.vstack([center, center + .78 * delta])
            caps[name] = len(faces) - 1, area, samples
    reach = float(np.linalg.norm(np.ptp(points, axis=0))) + 1.
    return BVHTree.FromPolygons(points, faces), caps, reach


def inspect(scene, spec, occluders=()):
    """Return per-view projected areas. All participating mesh surfaces are opaque."""
    scene.frame_set(1)
    tree, caps, reach = _geometry(scene, spec, occluders)
    views = {}
    for angle in range(0, 360, 15):
        radians = np.radians(angle)
        toward = np.array([np.sin(radians), -np.cos(radians), 0.])
        visible = {}
        for name, (index, normal, samples) in caps.items():
            area = abs(float(normal @ toward))
            if area < .001:
                continue
            hits = sum(tree.ray_cast(p + reach * toward, -toward)[2] == index for p in samples)
            if hits:
                visible[name] = round(area * hits / len(samples), 5)
        views[str(angle)] = visible
    return dict(projected_mm2_by_yaw=views, occluders=list(dict.fromkeys([*spec["colliders"], *occluders])),
                mean_projected_mm2=sum(sum(v.values()) for v in views.values()) / len(views))


def check(folder, occluders=()):
    if not bpy.app.background:
        raise RuntimeError("Run in a separate background process")
    bpy.ops.wm.open_mainfile(filepath=str(folder / "Rest.blend"), use_scripts=False, load_ui=False)
    recipe = json.loads((folder / "construction.json").read_bytes())
    if json.loads(bpy.data.texts["Construction.json"].as_string()) != recipe:
        raise ValueError("The saved construction and the recipe differ")
    return inspect(bpy.context.scene, recipe, occluders)


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Saved groom directory")
    parser.add_argument("report", type=Path, help="New root visibility JSON file")
    parser.add_argument("--occluder", action="append", default=[], help="Extra mesh, for example an underlayer")
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    report = check(args.folder, args.occluder)
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
