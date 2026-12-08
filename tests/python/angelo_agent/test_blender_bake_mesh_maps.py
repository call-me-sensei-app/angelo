# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The mesh maps of a texture set against closed forms (doc/angelo/long_jobs.rst, "Mesh maps").

Run through ``run_native_suites.py --include test_blender_bake_mesh_maps`` or an
isolated Angelo with --background --factory-startup --python-exit-code 1
--python <this file> -- <receipt.json>. Real Cycles CPU bakes at 128 pixels.

* Curvature: an open fold of two quads meeting at a right angle, bent one way
  (convex) and the other (concave): texels by the fold read above 0.5 and below
  0.5, texels far from it 0.5. The same at ten times the size and on a densely
  subdivided copy (held out), so the map follows the shape, not the scale or the
  vertex count.
* Thickness: a thin plate reads thinner than a cube everywhere it is read.
* Object-space Normal: an upward plane is (0.5, 0.5, 1), and so it stays when the
  object turns (object space, not world space).
* Material ID: a plane of two materials holds the colours the set lists, exactly.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

import bpy
import numpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bake_maps_fixtures as fx  # noqa: E402
from angelo_agent import bake_maps_names, bake_maps_pack, bake_maps_spec  # noqa: E402

SIZE = 128
RESULTS = {"DEV": {}, "HELD_OUT": {}}
REQUEST = {"resolution": [SIZE, SIZE], "margin": 2, "packing": "SEPARATE", "format": "PNG", "output": "maps",
           "maps": []}


def fold(name, convex, scale=1.0, cuts=0):
    """Two unit quads sharing the edge x = 0, z = 0: a floor (x 0..1) and a wall. Concave: the wall rises at x = 0
    facing +x, over the floor (an inside corner). Convex: the wall drops below x = 0 facing -x (an outside edge).
    The floor's UVs are the left half, the wall's the right; u = 0.5 is the fold on both."""
    s = scale
    if convex:
        verts = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, -s), (0, s, -s)]
        faces = [(0, 1, 2, 3), (4, 0, 3, 5)]
    else:
        verts = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (0, s, s)]
        faces = [(0, 1, 2, 3), (0, 3, 5, 4)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    layer = mesh.uv_layers.new(name="UVMap")
    corners = {0: (0.5, 0.0), 1: (0.02, 0.0), 2: (0.02, 1.0), 3: (0.5, 1.0), 4: (0.98, 0.0), 5: (0.98, 1.0)}
    for polygon in mesh.polygons:
        for loop in polygon.loop_indices:
            vertex = mesh.loops[loop].vertex_index
            u, v = corners[vertex]
            layer.data[loop].uv = (u, v)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if cuts:
        modifier = obj.modifiers.new("Dense", "SUBSURF")
        modifier.subdivision_type, modifier.levels, modifier.render_levels = 'SIMPLE', cuts, cuts
    obj.data.materials.append(bpy.data.materials.new(name + " material"))
    return obj


def column(values, u):
    """Mean over the middle rows of the texel column at u (0..1)."""
    index = min(SIZE - 1, int(u * SIZE))
    return float(values[SIZE // 4:3 * SIZE // 4, index].mean())


class Case(unittest.TestCase):
    group = "DEV"

    def setUp(self):
        fx.scene_setup()
        self.folder = Path(tempfile.mkdtemp(prefix="bake-mesh-maps-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.record = RESULTS[self.group].setdefault(self.id().rsplit(".", 1)[-1], {})

    def channel(self, target, channel, **request):
        result = fx.bake([target], dict(REQUEST, mesh_maps=[channel], **request), self.folder)[0]
        plan, _entries, _facts, sums = result
        sums = {key: (value[0][1] if isinstance(value, list) else value) for key, value in sums.items()}
        channels, _facts = bake_maps_pack.finish(sums, (SIZE, SIZE), "PNG")
        self.record["mesh"] = {key: round(value, 6) for key, value in plan.mesh.items() if key != "ids"}
        return channels[channel][..., 0] if channels[channel].shape[-1] == 1 else channels[channel], plan

    def curvature(self, convex, **shape):
        values, _plan = self.channel(fold("Fold", convex, **shape), "CURVATURE")
        # The fold is at u = 0.5; a texel and a half on either side, then far out on each face.
        near = (column(values, 0.5 - 1.5 / SIZE) + column(values, 0.5 + 1.5 / SIZE)) / 2
        far = (column(values, 0.2) + column(values, 0.8)) / 2
        self.record.update(near=round(near, 4), far=round(far, 4))
        return near, far

    def check_fold(self, **shape):
        near, far = self.curvature(True, **shape)
        self.assertGreater(near, 0.56, "a convex fold reads above flat")
        self.assertAlmostEqual(far, 0.5, delta=0.03)
        near, far = self.curvature(False, **shape)
        self.assertLess(near, 0.44, "a concave fold reads below flat")
        self.assertAlmostEqual(far, 0.5, delta=0.03)


class DevCases(Case):
    def test_curvature_sign(self):
        self.check_fold()

    def test_thickness(self):
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        cube = bpy.context.active_object
        cube.data.materials.append(bpy.data.materials.new("Cube material"))
        thick, _plan = self.channel(cube, "THICKNESS")
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(5, 0, 0), scale=(1.0, 1.0, 0.03))
        bpy.ops.object.transform_apply(scale=True)
        plate = bpy.context.active_object
        plate.data.materials.append(bpy.data.materials.new("Plate material"))
        thin, _plan = self.channel(plate, "THICKNESS")
        covered = lambda values: values[(values < 0.999)] if numpy.any(values < 0.999) else values.ravel()  # noqa: E731
        self.record.update(cube=round(float(numpy.median(covered(thick))), 4),
                           plate=round(float(numpy.median(covered(thin))), 4))
        self.assertLess(self.record["plate"], 0.2)
        self.assertGreater(self.record["cube"], self.record["plate"] + 0.2)

    def test_object_space_normal(self):
        flat = fx.plane("Flat")
        flat.data.materials.append(bpy.data.materials.new("Flat material"))
        values, _plan = self.channel(flat, "OBJECT_NORMAL")
        numpy.testing.assert_allclose(values[SIZE // 2, SIZE // 2], (0.5, 0.5, 1.0), atol=0.01)
        flat.rotation_euler = (math.radians(90.0), 0.0, 0.0)
        values, _plan = self.channel(flat, "OBJECT_NORMAL")
        numpy.testing.assert_allclose(values[SIZE // 2, SIZE // 2], (0.5, 0.5, 1.0), atol=0.01)

    def test_material_ids(self):
        split = fx.split_plane("Split", ((0, 0), (0.5, 0), (0.5, 1), (0, 1)), ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
        for name in ("Paint", "Steel"):
            split.data.materials.append(bpy.data.materials.new(name))
        result = fx.bake([split], dict(REQUEST, mesh_maps=["MATERIAL_ID"]), self.folder)[0]
        plan, entries, _facts, _sums = result
        linear, hexes = bake_maps_names.id_colours(["Paint", "Steel"])
        path = self.folder / next(entry["file"] for entry in entries if entry["map"] == "MaterialID")
        stored = fx.read_file(path)
        for name, u in (("Paint", 0.25), ("Steel", 0.75)):
            codes = tuple(int(round(float(value) * 255)) for value in stored[SIZE // 2, int(u * SIZE), :3])
            self.assertEqual("#%02X%02X%02X" % codes, hexes[name], name)


class HeldOutCases(Case):
    group = "HELD_OUT"

    def test_curvature_at_ten_times_the_size(self):
        self.check_fold(scale=10.0)

    def test_curvature_on_a_dense_mesh(self):
        self.check_fold(cuts=4)


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else Path(os.environ["ANGELO_QA_DIR"]) / "bake-mesh-maps.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(DevCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(HeldOutCases)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    receipt.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": [str(test) for test, _trace in result.failures],
                                   "errors": [str(test) for test, _trace in result.errors],
                                   "numbers": RESULTS, "blender": bpy.app.version_string}, indent=2) + "\n")
    print("RECEIPT " + receipt.read_text())
    if not result.wasSuccessful():
        raise AssertionError("Mesh map correctness failed; see the receipt and process log")
