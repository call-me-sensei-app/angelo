# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scenes and checks of the lighting and node map suites (test_blender_bake_light_node_maps, _sessions).

Blender-only (imports ``bpy``): a sun, occluders, texel centres, the shared ``Case`` (a canonical request planned and
baked as the job does, the person's materials and temporary data checked, every comparison over the whole shape on
its raw error) and the light-map request helpers. ``RESULTS`` holds each suite's numbers by group.
"""

import shutil
import tempfile
import time
import unittest
import zlib
from pathlib import Path

import bpy
import numpy

import bake_maps_fixtures as fx
from bake_maps_fixtures import N, Tree  # noqa: F401  (the suites read Tree from here too)
from test_native_bake_light_node_files import read_baked_file, srgb_decode
from angelo_agent import bake_maps_extra as extra

RESULTS = {"DEV": {}, "HELD_OUT": {}}
EXACT = 2e-3   # Float bakes of closed forms (a texel's antialiasing samples land inside one block).
REQUEST = {"resolution": [N, N], "margin": 0, "packing": "SEPARATE", "format": "PNG", "output": "maps", "maps": [],
           "samples": 16}


def direct_only():
    """No bounces: a shadow's closed form is the sun's direct light (bounced light reaches under any occluder)."""
    bpy.context.scene.cycles.max_bounces = 0


def sun(strength=3.0, angle=0.0):
    """A sun straight down (no world: only it lights the scene)."""
    data = bpy.data.lights.new("Sun", 'SUN')
    data.energy, data.angle = strength, angle
    light = bpy.data.objects.new("Sun", data)
    bpy.context.scene.collection.objects.link(light)
    return light


def occluder(name, xs, ys, z=1.0):
    """A quad over the rectangle ``xs`` x ``ys`` at height ``z``: it shades what is under it from a sun overhead."""
    mesh = bpy.data.meshes.new(name)
    (x0, x1), (y0, y1) = xs, ys
    mesh.from_pydata([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], [], [(0, 1, 2, 3)])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def texel_centres():
    """Each texel's centre on a 2 x 2 plane whose UVs fill 0..1: (x, y) arrays, row 0 at the bottom."""
    centre = (numpy.arange(N) + 0.5) / N * 2.0 - 1.0
    return numpy.meshgrid(centre, centre)


def away(mask, texels=2):
    """Texels at least ``texels`` from where ``mask`` changes (a shadow's edge is filtered over a texel)."""
    keep = numpy.ones_like(mask)
    for axis in (0, 1):
        for shift in range(1, texels + 1):
            for sign in (1, -1):
                keep &= numpy.roll(mask, sign * shift, axis=axis) == mask
    return keep


class Case(unittest.TestCase):
    group = "DEV"

    def setUp(self):
        scene = fx.scene_setup()
        scene.world = None   # Only the scene's own lights.
        bake = scene.render.bake   # The panel's passes, set to what no map here asks for: a map must not read them.
        bake.use_pass_direct, bake.use_pass_indirect, bake.use_pass_color = False, True, False
        bake.use_pass_diffuse = bake.use_pass_glossy = bake.use_pass_transmission = bake.use_pass_emit = False
        self.rng = numpy.random.default_rng(zlib.crc32(self.id().encode()))
        self.folder = Path(tempfile.mkdtemp(prefix="bake-light-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.record = RESULTS[self.group].setdefault(self.id().rsplit(".", 1)[-1], {})

    def run_set(self, targets, sources=(), **request):
        # The canonical request, as the job host hands it to the planner (job_spec.validate_job): every lighting map
        # with its passes in order, every node map with its file name.
        if "light_maps" in request:
            request["light_maps"] = extra.check_light(request["light_maps"])
        if "node_maps" in request:
            request["node_maps"] = extra.check_node(request["node_maps"])
        states = {material.name: fx.tree_state(material) for material in bpy.data.materials}
        before = (len(bpy.data.images), len(bpy.data.node_groups))
        started = time.monotonic()
        results = fx.bake(targets, dict(REQUEST, **request), self.folder, sources)
        self.record["seconds"] = round(time.monotonic() - started, 3)
        for name, state in states.items():
            self.assertEqual(fx.tree_state(bpy.data.materials[name]), state, "material %s changed" % name)
        self.assertEqual((len(bpy.data.images), len(bpy.data.node_groups)), before, "temporary data left behind")
        return results

    def channel(self, result, channel, tile=0):
        """A baked channel's float values (one tile), before it is stored."""
        sums = result[3]
        value = sums[channel]
        return value[tile][1] if isinstance(value, list) else value

    def check(self, label, got, expected, mask=None, tolerance=EXACT):
        # The whole shape, components included: a map that lost components never passes on the ones it kept.
        self.assertEqual(tuple(got.shape), tuple(expected.shape), label + ": shape")
        self.record[label] = fx.errors(got, expected, mask)
        difference = numpy.abs(numpy.asarray(got, dtype=numpy.float64) - numpy.asarray(expected, dtype=numpy.float64))
        largest = float((difference[mask] if mask is not None else difference).max())   # Raw, before the receipt rounds.
        self.assertLessEqual(largest, tolerance, label)

    def check_file(self, result, name, expected, colour, tile=None, depth=None):
        """A written file read back and decoded (sRGB, then its ``stored`` range) against ``expected``."""
        plan, entries, facts, _sums = result
        entry = next(e for e in entries if e["map"] == name and e.get("tile") == tile)
        path = self.folder / entry["file"]
        got, types = read_baked_file(path)
        if path.suffix == ".exr":
            depth = depth or 32
            self.assertEqual(entry["depth"], depth)
            self.assertEqual(types, ({16: "half", 32: "float"}[depth],) * expected.shape[-1])
            self.check("file_" + name, got, expected)
            return
        channel = next(c for c in plan.channels if extra.is_extra(c) and extra.file_name(c) == name)
        depth = depth or (16 if extra.parse(channel)[0] == extra.LIGHT else 8)
        self.assertEqual(entry["depth"], depth)
        self.assertEqual(types, (f"uint{depth}",) * expected.shape[-1])
        got = got.astype(numpy.float64)
        if colour:
            got = srgb_decode(got)
        stored = (facts.get("stored") or {}).get(name)
        if stored:
            got = got * stored["scale"] + stored["offset"]
        scale = stored["scale"] if stored else 1.0
        # Half a code step, with the largest slope of the sRGB decode and room for float32 arithmetic.
        step = scale * (0.5 / (2 ** depth - 1) + 4 * numpy.finfo(numpy.float32).eps) * (2.4 / 1.055 if colour else 1.0)
        self.check("file_" + name, got, expected, tolerance=step + EXACT)

    def diffuse_plane(self, name, colour, bsdf="ShaderNodeBsdfDiffuse"):
        target = fx.plane(name)
        tree = Tree(name + "Mat")
        socket = "Base Color" if bsdf == "ShaderNodeBsdfPrincipled" else "Color"
        shader = tree.node(bsdf, **{socket: tree.texture(fx.image_of(name + "Img", colour))})
        target.data.materials.append(tree.surface(shader.outputs[0]))
        return target, tree


def light(name, *passes):
    return {"map": name, "passes": list(passes)} if passes else {"map": name}


def channel_of(name, *passes):
    allowed = extra.PASSES[name]
    return extra.light_channel(name, [p for p in allowed if p in (passes or allowed)])
