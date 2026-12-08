# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One multi-pass bake (object.bake's angelo_passes) against one bake each: the same values, every texel.

Run through ``run_native_suites.py --include test_blender_bake_light_sessions`` or an isolated Angelo with
--background --factory-startup --python-exit-code 1 --python <this file> -- <receipt.json>. Real Cycles CPU bakes at
64 pixels. doc/angelo/long_jobs.rst, "Lighting maps" ("One session for all of them"): every pass of a set's one
session must bake exactly what its own bake would, whatever pass ran before it: on a target, with the scene's
denoising on, with adjacent-face margins around islands (replayed, not found again) and, held out, from two sources
(the bake target switching inside the session). The reference side bakes the same canonical request with each map
a multi-pass bake of its own (its own engine session: ``bake_maps_steps.fit_lights`` splitting the batch down to one
map a bake, as a set over its memory budget does), so every other step is identical.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import unittest
from pathlib import Path

import bpy
import numpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bake_maps_fixtures as fx  # noqa: E402
from bake_light_fixtures import REQUEST, RESULTS, Case, Tree, channel_of, light, occluder, sun  # noqa: E402


def one_bake_each():
    """The planner's lighting batch split into one map a bake (``fit_lights`` under a one-byte budget): each map in a
    fresh engine session, the reference a kept session must equal."""
    from unittest import mock
    from angelo_agent import bake_maps_plan, bake_maps_steps
    planned = bake_maps_plan.plan

    def plan(*args, **kwargs):
        result = planned(*args, **kwargs)
        bake_maps_steps.fit_lights([result], (8, 8), memory=1)
        return result
    return mock.patch.object(bake_maps_plan, "plan", plan)


def multi_pass(target, lines, **extra):
    """object.bake with ``angelo_passes`` onto ``target`` (its materials' active image the first line's)."""
    properties = {"type": "EMIT", "use_clear": True, "margin": 0, "target": "IMAGE_TEXTURES", "save_mode": "INTERNAL",
                  "angelo_passes": "\n".join("\t".join(line) for line in lines), **extra}
    with bpy.context.temp_override(active_object=target, object=target, selected_objects=[target],
                                   selected_editable_objects=[target]):
        return bpy.ops.object.bake(**properties)


def filled(name, value, size=8):
    """A float image every texel of which holds ``value``: what a refused bake must leave as it was."""
    image = bpy.data.images.new(name, size, size, alpha=True, float_buffer=True, is_data=True)
    image.pixels.foreach_set(numpy.full(size * size * 4, value, numpy.float32))
    image.update()
    return image


def pixels(image):
    values = numpy.empty(len(image.pixels), dtype=numpy.float32)
    image.pixels.foreach_get(values)
    return values


def render_small():
    """An 8 x 8 one-sample render through a camera of its own (the scenes have none)."""
    scene = bpy.context.scene
    if scene.camera is None:
        camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
        camera.location = (0.0, 0.0, 6.0)
        scene.collection.objects.link(camera)
        scene.camera = camera
    scene.render.resolution_x = scene.render.resolution_y = 8
    scene.cycles.samples = 1
    bpy.ops.render.render()


def tiled(name, sizes):
    """A float UDIM image with tiles 1001, 1002, ... of the given (width, height)."""
    (width, height), *rest = sizes
    image = bpy.data.images.new(name, width, height, alpha=True, float_buffer=True, is_data=True, tiled=True)
    image.tiles[0].number = 1001
    len(image.pixels)
    with bpy.context.temp_override(edit_image=image):
        for number, (w, h) in enumerate(rest, 1002):
            bpy.ops.image.tile_add(number=number, count=1, fill=True, generated_type='BLANK', width=w, height=h,
                                   float=True, alpha=True, color=(0.0, 0.0, 0.0, 0.0))
    return image


def active_image(material, image):
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    material.node_tree.nodes.active, node.select = node, True
    return node


class DevCases(Case):
    group = "DEV"

    def test_guarded_lighting_allows_an_empty_unreached_slot_but_rejects_its_image(self):
        tree = Tree("Guarded lighting")
        surface = tree.surface(tree.node("ShaderNodeEmission", Color=(0.25, 0.5, 0.75, 1.0)).outputs[0])
        target = fx.plane("Guarded lighting receiver")
        target.data.materials.append(surface)
        target.data.materials.append(None)
        first, cover = filled("Lighting first", 0.125), filled("Lighting coverage", 0.375)
        active_image(surface, first)
        lines = [("EMIT", "", first.name), ("COVERAGE", "", cover.name)]
        guarded = {"angelo_image": str(first.session_uid)}
        self.assertEqual(multi_pass(target, lines, **guarded), {'FINISHED'})
        numpy.testing.assert_allclose(pixels(first).reshape(8, 8, 4)[4, 4, :3], (0.25, 0.5, 0.75), atol=0.01)
        self.assertEqual(float(pixels(cover).reshape(8, 8, 4)[4, 4, 0]), 1.0)

        spare, foreign = bpy.data.materials.new("Unused lighting slot"), filled("Unused slot image", 0.625)
        target.material_slots[1].material = spare
        active_image(spare, foreign)
        before = [pixels(image) for image in (first, cover, foreign)]
        with self.assertRaisesRegex(RuntimeError, "does not bake into the bake's image"):
            multi_pass(target, lines, **guarded)
        for image, expected in zip((first, cover, foreign), before):
            numpy.testing.assert_array_equal(pixels(image), expected)

    def test_one_session_bakes_what_one_bake_each_does(self):
        # Every lighting map of a target goes out as one object.bake (angelo_passes): one Cycles session, its scene
        # synced once and then updated for what a pass changes. Each pass must bake exactly what its own bake does,
        # whatever pass ran before it (a Combined without Emit, a Shadow that marks a shadow catcher), on a target
        # and from sources.
        from angelo_agent import bake_maps_steps
        self.assertTrue(bake_maps_steps.multi_pass(), "this build's object.bake has no angelo_passes")
        colour = fx.blocks(self.rng, low=0.1, high=0.9)
        target, _tree = self.diffuse_plane("Session", colour, "ShaderNodeBsdfPrincipled")
        glow = Tree("Lamp")
        lamp = fx.plane("Lamp", location=(0.0, 1.5, 0.8))
        lamp.data.materials.append(glow.surface(glow.node("ShaderNodeEmission", Strength=4.0).outputs[0]))
        sun(strength=2.0)
        occluder("Roof", (-2.0, 0.0), (-2.0, 2.0))
        maps = [light("COMBINED", "DIRECT", "INDIRECT", "DIFFUSE", "GLOSSY"), light("SHADOW"),
                light("DIFFUSE", "INDIRECT"), light("GLOSSY"), light("COMBINED"), light("DIFFUSE", "COLOR")]
        shared, = self.run_set([target], light_maps=maps)
        # Lighting maps alone: one multi-pass bake of them all, its coverage its own (no other bake).
        self.assertEqual([step.bake_type for step in shared[0].steps], [bake_maps_steps.LIGHTS])
        with one_bake_each():
            each, = self.run_set([target], light_maps=maps)
        self.assertEqual([len(step.key) for step in each[0].steps], [1] * len(maps))   # A bake per map.
        for channel in shared[0].channels:
            self.check("session_vs_each_" + channel, self.channel(shared, channel), self.channel(each, channel),
                       tolerance=1e-5)

    def test_one_session_with_denoising_bakes_what_one_bake_each_does(self):
        # Combined and Shadow keep the scene's denoising setting (as Blender's own bake), the colour pass cannot be
        # denoised: each pass puts the setting back, so a denoised pass followed by one that is not bakes as alone.
        bpy.context.scene.cycles.use_denoising = True
        colour = fx.blocks(self.rng, low=0.1, high=0.9)
        target, _tree = self.diffuse_plane("Denoised", colour)
        sun(strength=2.0)
        occluder("Eave", (-2.0, -0.4), (-2.0, 2.0))
        maps = [light("COMBINED"), light("DIFFUSE", "COLOR"), light("SHADOW"), light("GLOSSY", "DIRECT")]
        shared, = self.run_set([target], light_maps=maps)
        with one_bake_each():
            each, = self.run_set([target], light_maps=maps)
        self.record["denoiser_on"] = bool(bpy.context.scene.cycles.use_denoising)
        for channel in shared[0].channels:
            self.check("denoised_session_vs_each_" + channel, self.channel(shared, channel),
                       self.channel(each, channel), tolerance=1e-5)

    def test_one_session_keeps_the_margin_of_one_bake_each(self):
        # The margin around UV islands (adjacent faces, 16 px) is found once for every pass of the session and
        # replayed (RE_texture_margin.h): every texel, margins included, as each pass's own bake writes it.
        colour = fx.blocks(self.rng, low=0.1, high=0.9)
        target = fx.split_plane("Islands", ((0.05, 0.1), (0.45, 0.05), (0.4, 0.9), (0.1, 0.95)),
                                ((0.55, 0.05), (0.95, 0.1), (0.9, 0.95), (0.6, 0.9)))
        for name in ("IslandA", "IslandB"):
            tree = Tree(name)
            shader = tree.node("ShaderNodeBsdfDiffuse", Color=tree.texture(fx.image_of(name + "Img", colour)))
            target.data.materials.append(tree.surface(shader.outputs[0]))
        sun(strength=2.0)
        occluder("Roof", (-2.0, -0.3), (-2.0, 2.0))
        maps = [light("COMBINED"), light("SHADOW"), light("DIFFUSE", "COLOR"), light("GLOSSY", "DIRECT")]
        shared, = self.run_set([target], light_maps=maps, margin=16)
        with one_bake_each():
            each, = self.run_set([target], light_maps=maps, margin=16)
        for channel in shared[0].channels:
            self.check("margin_session_vs_each_" + channel, self.channel(shared, channel),
                       self.channel(each, channel), tolerance=1e-5)

    def test_a_refused_multi_pass_bake_leaves_every_image_as_it_was(self):
        # Nothing is cleared before the whole destination table passes (review M4): the materials a modifier puts in
        # place of the object's own bake into another image than the first pass's, and a Render Result is no image
        # of its own pixels. Each is refused; every image keeps its texels.
        glow = Tree("Own")
        own = glow.surface(glow.node("ShaderNodeEmission", Strength=1.0).outputs[0])
        target = fx.plane("Swapped")
        target.data.materials.append(own)
        first, cover = filled("First", 0.5), filled("Cover", 0.25)
        active_image(own, first)
        other = Tree("Other")
        swapped = other.surface(other.node("ShaderNodeEmission", Strength=2.0).outputs[0])
        active_image(swapped, filled("OtherImage", 0.75, size=16))
        group = bpy.data.node_groups.new("Swap", "GeometryNodeTree")
        group.is_modifier = True
        group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        inputs, outputs = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
        replace = group.nodes.new("GeometryNodeReplaceMaterial")
        replace.inputs["Old"].default_value, replace.inputs["New"].default_value = own, swapped
        group.links.new(inputs.outputs[0], replace.inputs[0])
        group.links.new(replace.outputs[0], outputs.inputs[0])
        target.modifiers.new("Swap", "NODES").node_group = group
        with self.assertRaises(RuntimeError):
            multi_pass(target, [("EMIT", "", "First"), ("COVERAGE", "", "Cover")])
        self.assertTrue((pixels(first) == 0.5).all() and (pixels(cover) == 0.25).all(), "a refused bake cleared")
        target.modifiers.clear()
        render_small()
        with self.assertRaises(RuntimeError):
            multi_pass(target, [("EMIT", "", "First"), ("EMIT", "", "Render Result")])
        self.assertTrue((pixels(first) == 0.5).all(), "a refused bake cleared")
        # A modifier that gives the faces a material the object's slots do not have (Geometry Nodes' Set Material):
        # the evaluated object has more materials than the bake has images for (review r4/r5 M4).
        extra = Tree("Added")
        added = extra.surface(extra.node("ShaderNodeEmission", Strength=3.0).outputs[0])
        group = bpy.data.node_groups.new("AddMaterial", "GeometryNodeTree")
        group.is_modifier = True
        group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        inputs, outputs = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
        setter = group.nodes.new("GeometryNodeSetMaterial")
        setter.inputs["Material"].default_value = added
        index, second = group.nodes.new("GeometryNodeInputIndex"), group.nodes.new("FunctionNodeCompare")
        second.data_type, second.operation = 'INT', 'EQUAL'
        a, b = (next(socket for socket in second.inputs if socket.name == name and socket.enabled) for name in "AB")
        b.default_value = 1   # The second face only.
        group.links.new(index.outputs[0], a)
        group.links.new(second.outputs[0], setter.inputs["Selection"])
        group.links.new(inputs.outputs[0], setter.inputs[0])
        group.links.new(setter.outputs[0], outputs.inputs[0])
        two = fx.split_plane("TwoFaces", ((0, 0), (0.5, 0), (0.5, 1), (0, 1)), ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
        two.data.polygons[1].material_index = 0
        two.data.materials.append(own)
        two.modifiers.new("AddMaterial", "NODES").node_group = group
        with self.assertRaisesRegex(RuntimeError, "material slot the bake has no image for"):
            multi_pass(two, [("EMIT", "", "First"), ("COVERAGE", "", "Cover")])
        self.assertTrue((pixels(first) == 0.5).all() and (pixels(cover) == 0.25).all(), "a refused bake cleared")

    def test_each_run_has_its_own_outcome_and_masks_replace_their_buffers(self):
        # A run that baked every pass marks its first image complete; a later run on the same image that is refused
        # (an unknown filter on its first line) marks it 0, never leaving the earlier 1 (review r6). With use_clear
        # off the pass keeps pixels outside what it writes, while the coverage and hits masks replace their whole
        # buffers: no stale positive stays where the bake wrote nothing.
        glow = Tree("Outcome")
        own = glow.surface(glow.node("ShaderNodeEmission", Strength=1.0).outputs[0])
        target = fx.plane("Outcome", uvs=((0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)))
        target.data.materials.append(own)
        first, cover, hits = filled("OutcomeFirst", 0.5), filled("OutcomeCover", 0.25), filled("OutcomeHits", 0.25)
        active_image(own, first)
        lines = [("EMIT", "", "OutcomeFirst"), ("COVERAGE", "", "OutcomeCover"), ("COVERAGE", "HITS", "OutcomeHits")]
        multi_pass(target, lines, use_clear=False)
        self.assertEqual(first.get("angelo_bake_complete"), 1)
        for image in (cover, hits):
            values = pixels(image).reshape(8, 8, 4)
            self.assertTrue(((values == 0.0) | (values == 1.0)).all(), image.name + " kept a stale value")
            self.assertEqual(float(values[0, 0, 0]), 0.0, image.name + " outside the face")
        self.assertEqual(float(pixels(first).reshape(8, 8, 4)[0, 0, 0]), 0.5, "use_clear off cleared the pass")
        with self.assertRaises(RuntimeError):
            multi_pass(target, [("EMIT", "NO_SUCH_FILTER", "OutcomeFirst"), ("COVERAGE", "", "OutcomeCover")])
        self.assertEqual(first.get("angelo_bake_complete"), 0, "a refused run left the earlier outcome")
        # The same after another success, the refused run's passes led by blank lines (review r7): the outcome is
        # resolved from its first pass line, as the parser reads it.
        multi_pass(target, lines, use_clear=False)
        self.assertEqual(first.get("angelo_bake_complete"), 1)
        with self.assertRaises(RuntimeError):
            multi_pass(target, [("",), ("",), ("EMIT", "NO_SUCH_FILTER", "OutcomeFirst"),
                                ("COVERAGE", "", "OutcomeCover")])
        self.assertEqual(first.get("angelo_bake_complete"), 0, "a blank-led refused run left the earlier outcome")

    def test_a_multi_pass_bake_with_persistent_data_leaves_rendering_and_baking_working(self):
        # The kept engine is the bake's own from creation to release (review M2): with Persistent Data on, a render
        # before keeps its engine in the scene's render, which the bake leaves alone (it never takes the scene's
        # engine), and after it a Persistent Data change, a plain bake and a render all work; the session's passes
        # bake what their own bakes do.
        scene = bpy.context.scene
        scene.render.use_persistent_data = True
        colour = fx.blocks(self.rng, low=0.1, high=0.9)
        target, _tree = self.diffuse_plane("Persist", colour)
        sun(strength=2.0)
        render_small()
        samples = scene.cycles.samples
        maps = [light("COMBINED"), light("DIFFUSE", "COLOR")]
        shared, = self.run_set([target], light_maps=maps)
        scene.render.use_persistent_data = False
        plain = fx.reference(target, "DIFFUSE", {'COLOR'}, samples=REQUEST["samples"])   # The set's samples.
        render_small()
        scene.cycles.samples = samples
        self.check("persistent_session_vs_plain_diffuse_colour", self.channel(shared, channel_of("DIFFUSE", "COLOR")),
                   plain[..., :3], tolerance=1e-4)
        self.check("persistent_session_diffuse_colour_vs_closed_form",
                   self.channel(shared, channel_of("DIFFUSE", "COLOR")), colour, fx.interior(), tolerance=1e-4)
    def test_tiles_read_back_from_disk_land_in_their_own_tile(self):
        # Cycles renders a bake in tiles and reads them back from disk when its image is larger than a tile; each
        # result read back then names the image it was baked for, whatever the tile sizes (review r3 M3). Two UDIM
        # tiles of different sizes, each a different colour: every texel of each tile is its own colour.
        scene = bpy.context.scene
        # Tiles of 128 (Cycles' smallest) under images larger than one: the bake is rendered in tiles written to disk
        # and read back once the frame finishes.
        scene.cycles.use_auto_tile, scene.cycles.tile_size = True, 128
        target = fx.split_plane("Tiled", ((0, 0), (1, 0), (1, 1), (0, 1)), ((1, 0), (2, 0), (2, 1), (1, 1)))
        colours = ((0.8, 0.2, 0.1), (0.1, 0.3, 0.9))
        for index, colour in enumerate(colours):
            tree = Tree("TiledMat%d" % index)
            target.data.materials.append(tree.surface(tree.node("ShaderNodeBsdfDiffuse",
                                                                Color=(*colour, 1.0)).outputs[0]))
        sizes = ((256, 256), (192, 320))
        first, cover = tiled("TiledFirst", sizes), tiled("TiledCover", sizes)
        for slot in target.material_slots:
            active_image(slot.material, first)
        multi_pass(target, [("DIFFUSE", "COLOR", "TiledFirst"), ("COVERAGE", "", "TiledCover")])
        for index, (width, height) in enumerate(sizes):
            values = pixels(first).reshape(height, width, 4)[2:-2, 2:-2, :3]   # The tile Python reads: the first.
            covered = pixels(cover).reshape(height, width, 4)[2:-2, 2:-2, 0]
            self.record["tile_%d_size" % index] = [width, height]
            self.check("disk_tile_%d_colour" % index, values,
                       numpy.broadcast_to(numpy.float32(colours[index]), values.shape), tolerance=1e-3)
            self.assertTrue((covered == 1.0).all(), "tile %d's coverage" % index)
            if index == 0:
                for image in (first, cover):
                    image.tiles.remove(image.tiles[0])   # The next tile becomes the first, which Python reads.
        scene.cycles.use_auto_tile = False


class HeldOutCases(Case):
    group = "HELD_OUT"

    def test_one_session_from_two_sources(self):
        # High to low from two sources: every (source, pass) in the one session, its bake target switching between
        # the sources; each pass as its own bake would give.
        from angelo_agent import bake_maps_steps, job_settings

        target = fx.plane("Under")
        under = bpy.data.materials.new("UnderMat")
        if under.node_tree is None:
            under.use_nodes = True
        target.data.materials.append(under)
        sources = []
        for name, xs, value in (("West", (-1.0, 0.0), 0.2), ("East", (0.0, 1.0), 0.8)):
            mesh = bpy.data.meshes.new(name)
            mesh.from_pydata([(xs[0], -1, 0.02), (xs[1], -1, 0.02), (xs[1], 1, 0.02), (xs[0], 1, 0.02)], [],
                             [(0, 1, 2, 3)])
            obj = bpy.data.objects.new(name, mesh)
            bpy.context.scene.collection.objects.link(obj)
            tree = Tree(name + "Mat")
            obj.data.materials.append(tree.surface(fx.principled(tree, **{"Base Color": (value, 0.5, 1 - value, 1)})))
            sources.append(obj)
        sun(strength=2.0)
        occluder("Bar", (-0.3, 0.3), (-2.0, 2.0))
        maps = [light("COMBINED"), light("SHADOW"), light("DIFFUSE", "COLOR")]
        request = dict(extrusion=0.05, ray_distance=0.1, light_maps=maps)
        shared, = self.run_set([target], sources, **request)
        with one_bake_each():
            each, = self.run_set([target], sources, **request)
        for channel in shared[0].channels:
            self.check("sources_session_vs_each_" + channel, self.channel(shared, channel),
                       self.channel(each, channel), tolerance=1e-5)
        # And against Blender's own bake of each map from both sources (an engine afresh per source, no kept
        # session on either side), so a source-switch defect both session sides shared would still show (review r3).
        # Match the batch's Cycles settings. In particular the factory indirect clamp can change sampled lighting.
        overrides = job_settings.Overrides(bpy.context.scene, "plain-light-reference")
        try:
            overrides.apply({**bake_maps_steps.SCENE_VALUES, "cycles.samples": REQUEST["samples"]})
            for kind, passes, channel in (
                ("DIFFUSE", {'COLOR'}, channel_of("DIFFUSE", "COLOR")),
                ("SHADOW", set(), channel_of("SHADOW")),
                ("COMBINED", {'DIRECT', 'INDIRECT', 'DIFFUSE', 'GLOSSY', 'TRANSMISSION', 'EMIT'}, channel_of("COMBINED")),
            ):
                with self.subTest(bake_type=kind):
                    image = bpy.data.images.new("Plain" + kind, fx.N, fx.N, alpha=True, float_buffer=True, is_data=True)
                    try:
                        plain = fx.native_bake(target, image, kind, passes, sources=sources,
                                               cage_extrusion=request["extrusion"], max_ray_distance=request["ray_distance"])
                    finally:
                        bpy.data.images.remove(image)
                    self.check("sources_session_vs_plain_" + kind.lower(), self.channel(shared, channel), plain[..., :3],
                               tolerance=1e-4)
        finally:
            overrides.restore()


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else Path(os.environ["ANGELO_QA_DIR"]) / "bake-light-sessions.json"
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
        raise AssertionError("One-session bakes differ from one bake each; see the receipt and process log")
