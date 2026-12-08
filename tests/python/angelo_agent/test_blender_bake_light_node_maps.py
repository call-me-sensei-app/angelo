# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set's lighting maps and node maps: the baked numbers against closed forms and Cycles' own bakes.

Run through ``run_native_suites.py --include test_blender_bake_light_node_maps``
or an isolated Angelo with --background --factory-startup --python-exit-code 1
--python <this file> -- <receipt.json>. Real Cycles CPU bakes at 64 pixels.

Lighting maps (``light_maps``) are checked against values made another way than
the job's own bake: the block colours a Diffuse, Glossy or Glass BSDF reads (a
map's Color pass), an emitter's colour (Combined with Emit alone), a sun's shadow
behind an occluder of known shape (Shadow), and the product Cycles defines
between a pass with and without its colour; the bake panel's own pass settings
are set to something else first, so a map that read them would differ. Node maps
(``node_maps``) are checked against the closed form of the node's output from the
block images it reads, on its own material only. UDIM tiles, high-to-low, the
files read back (with ``stored`` ranges), the refusals and that nothing of the
person's changes are checked too. ``DEV`` cases were used while the feature was
developed; ``HELD_OUT`` ones never were, and their numbers are kept apart.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import unittest
from unittest import mock
from pathlib import Path

import bpy
import numpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bake_maps_fixtures as fx  # noqa: E402
from bake_maps_fixtures import N, Tree  # noqa: E402
from angelo_agent import bake_maps_extra as extra  # noqa: E402
from angelo_agent.job_spec import JobRequestError  # noqa: E402

from bake_light_fixtures import (EXACT, REQUEST, RESULTS, Case, away, channel_of, direct_only, light,  # noqa: E402
                                 occluder, sun, texel_centres)


class DevCases(Case):
    group = "DEV"

    def test_diffuse_colour_pass_is_the_bsdf_colour_not_the_panel(self):
        colour = self.rng.uniform(0.05, 0.95, (N // 4, N // 4, 3)).repeat(4, 0).repeat(4, 1).astype(numpy.float32)
        target, _tree = self.diffuse_plane("Albedo", colour)
        sun()
        result, = self.run_set([target], light_maps=[light("DIFFUSE", "COLOR")])
        got = self.channel(result, channel_of("DIFFUSE", "COLOR"))
        self.check("diffuse_colour_vs_blocks", got, colour, fx.interior())
        self.check_file(result, "DiffusePassColor", got, colour=True)

    def test_direct_with_colour_is_direct_times_colour(self):
        # Cycles defines a pass with Color as the pass without it times the surface colour: with one sun straight
        # down (angle 0, no noise) both bakes are deterministic.
        colour = fx.blocks(self.rng, low=0.1, high=0.9)
        target, _tree = self.diffuse_plane("Lit", colour)
        sun(strength=2.0)
        result, = self.run_set([target], light_maps=[light("DIFFUSE", "DIRECT"), light("DIFFUSE", "DIRECT", "COLOR")])
        direct = self.channel(result, channel_of("DIFFUSE", "DIRECT"))
        lit = self.channel(result, channel_of("DIFFUSE", "DIRECT", "COLOR"))
        self.assertGreater(float(direct.mean()), 0.1, "the sun lit nothing")
        self.check("direct_uniform", direct, numpy.full_like(direct, float(direct.mean())), tolerance=1e-3)
        self.check("direct_colour_vs_product", lit, direct * colour, fx.interior(), tolerance=2e-3)
        self.check_file(result, "DiffusePassDirectColor", lit, colour=True)

    def test_combined_emission_only_is_the_emitter_colour_hdr_stored_over_its_range(self):
        colour = fx.blocks(self.rng, low=0.0, high=1.0) * 4.0   # Above 1: stored over its range in a PNG.
        target = fx.plane("Glow")
        tree = Tree("GlowMat")
        emission = tree.node("ShaderNodeEmission", Color=tree.texture(fx.image_of("GlowImg", colour)), Strength=1.0)
        target.data.materials.append(tree.surface(emission.outputs[0]))
        result, = self.run_set([target], light_maps=[light("COMBINED", "EMIT")])
        got = self.channel(result, channel_of("COMBINED", "EMIT"))
        self.check("combined_emit_vs_emitter", got, colour, fx.interior(), tolerance=4 * EXACT)
        self.assertGreater(result[2]["stored"]["CombinedEmit"]["scale"], 1.0)
        self.check_file(result, "CombinedEmit", got, colour=True)

    def test_combined_matches_blenders_own_combined_bake(self):
        # Blender's bake panel always passes Color with Combined (its default, not shown for Combined): the job's
        # Combined, without it, must bake what a person's stock Combined bake gives. One sun, nothing to bounce
        # from, so both are deterministic and no clamp applies.
        colour = fx.blocks(self.rng, low=0.1, high=0.9)
        target, _tree = self.diffuse_plane("Stock", colour)
        sun(strength=2.0)
        result, = self.run_set([target], light_maps=[light("COMBINED")])
        got = self.channel(result, channel_of("COMBINED"))
        image = bpy.data.images.new("Stock", N, N, alpha=True, float_buffer=True, is_data=True)
        try:
            bpy.context.scene.cycles.samples = REQUEST["samples"]
            stock = fx.native_bake(target, image, "COMBINED", {'DIRECT', 'INDIRECT', 'COLOR', 'DIFFUSE', 'GLOSSY',
                                                                'TRANSMISSION', 'EMIT'})
        finally:
            bpy.data.images.remove(image)
        self.assertGreater(float(got.mean()), 0.05, "the sun lit nothing")
        self.check("combined_vs_stock_combined", got, stock[..., :3], tolerance=1e-4)

    def test_a_translucent_emitter_and_a_holdout_keep_what_blender_bakes(self):
        # A lighting map's alpha is the surface's opacity: a quarter emission over three quarters transparency bakes
        # colour under an alpha of 0.25, and a holdout's alpha is 0. The texels the map covers come from the bake's own
        # coverage pass, so every value is what Blender's own bake writes there (review M1).
        from angelo_agent import bake_maps_steps
        colour = fx.blocks(self.rng, low=0.2, high=0.9)
        for name, closure in (("Veil", "ShaderNodeBsdfTransparent"), ("Hold", "ShaderNodeHoldout")):
            target = fx.plane(name)
            tree = Tree(name + "Mat")
            glow = tree.node("ShaderNodeEmission", Color=tree.texture(fx.image_of(name + "Img", colour)), Strength=1.0)
            other = tree.nodes.new(closure)
            mix = fx.mix_shader(tree, None, glow.outputs[0], other.outputs[0])
            mix.node.inputs[0].default_value = 0.75
            target.data.materials.append(tree.surface(mix))
            for multi in (True, False):   # One session (with another map) and a bake of its own.
                maps = [light("COMBINED", "EMIT")] + ([light("DIFFUSE", "COLOR")] if multi else [])
                result, = self.run_set([target], light_maps=maps)
                self.assertEqual([len(step.key) for step in result[0].steps
                                  if step.bake_type == bake_maps_steps.LIGHTS], [len(maps)])
                got = self.channel(result, channel_of("COMBINED", "EMIT"))
                image = bpy.data.images.new("Plain" + name, N, N, alpha=True, float_buffer=True, is_data=True)
                try:
                    bpy.context.scene.cycles.samples = REQUEST["samples"]
                    plain = fx.native_bake(target, image, "COMBINED", {'EMIT'})
                finally:
                    bpy.data.images.remove(image)
                self.assertLess(float(plain[..., 3].max()), 0.5, "the fixture's alpha is under the old threshold")
                self.check("%s_%s_vs_plain_bake" % (name, "session" if multi else "own"), got, plain[..., :3],
                           tolerance=1e-5)
                self.assertGreater(float(got.mean()), 0.01, "the colour under a low alpha is kept")
            bpy.data.objects.remove(target)

    def test_shadow_behind_a_half_occluder(self):
        target, _tree = self.diffuse_plane("Floor", numpy.full((N, N, 3), 0.8, numpy.float32))
        direct_only()
        sun()
        occluder("Roof", (-2.0, 0.0), (-2.0, 2.0))
        result, = self.run_set([target], light_maps=[light("SHADOW")])
        got = self.channel(result, channel_of("SHADOW"))
        x, _y = texel_centres()
        lit = numpy.repeat((x > 0.0)[..., None], 3, axis=-1).astype(numpy.float32)
        self.check("shadow_vs_occluder", got, lit, away(x > 0.0), tolerance=0.02)
        self.check_file(result, "Shadow", got, colour=False)

    def test_node_map_value_and_its_own_material_only(self):
        values = fx.blocks(self.rng, 1)
        target = fx.split_plane("Split", ((0, 0), (0.5, 0), (0.5, 1), (0, 1)), ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
        tree = Tree("Masked")
        maths = tree.node("ShaderNodeMath", Value=tree.texture(fx.image_of("MaskImg", values)))
        maths.operation, maths.name = 'MULTIPLY', "Half"
        maths.inputs[1].default_value = 0.5
        target.data.materials.append(tree.surface(fx.principled(tree)))
        other = Tree("Other")
        target.data.materials.append(other.surface(fx.principled(other)))
        result, = self.run_set([target], node_maps=[{"material": "Masked", "node": "Half", "name": "HalfMask"}])
        channel = extra.node_channel("VALUE", "HalfMask")
        got = self.channel(result, channel)
        self.assertEqual(got.shape[-1], 1)
        x, _y = texel_centres()
        left = (x < 0.0)
        expected = numpy.where(left[..., None], 0.5 * values, 0.0).astype(numpy.float32)
        self.check("node_value_vs_closed_form", got, expected, fx.interior() & away(left))
        self.check_file(result, "HalfMask", got, colour=False)

    def test_node_map_vector_below_zero_comes_back_from_its_range(self):
        values = fx.blocks(self.rng)
        target = fx.plane("Vec")
        tree = Tree("VecMat")
        node = tree.node("ShaderNodeVectorMath", Vector=tree.texture(fx.image_of("VecImg", values)))
        node.operation, node.name = 'SUBTRACT', "Centred"
        node.inputs[1].default_value = (0.5, 0.5, 0.5)
        target.data.materials.append(tree.surface(fx.principled(tree)))
        result, = self.run_set([target], node_maps=[{"material": "VecMat", "node": "Centred", "output": "Vector"}])
        got = self.channel(result, extra.node_channel("VECTOR", "CentredVector"))
        self.check("node_vector_vs_closed_form", got, values - 0.5, fx.interior())
        self.assertLess(result[2]["stored"]["CentredVector"]["offset"], 0.0)
        self.check_file(result, "CentredVector", got, colour=False)

    def test_udim_tiles_each_get_their_lighting_map(self):
        colour = fx.blocks(self.rng, low=0.1, high=0.9)
        target = fx.split_plane("Tiles", ((0, 0), (1, 0), (1, 1), (0, 1)), ((1, 0), (2, 0), (2, 1), (1, 1)))
        tree = Tree("TilesMat")
        image = fx.image_of("TilesImg", colour)
        shader = tree.node("ShaderNodeBsdfDiffuse", Color=tree.texture(image))
        target.data.materials.append(tree.surface(shader.outputs[0]))
        # The image repeats in every tile (its UVs wrap), so each tile holds the same blocks.
        result, = self.run_set([target], light_maps=[light("DIFFUSE", "COLOR")])
        self.assertEqual(result[0].tiles, [1001, 1002])
        for index, tile in enumerate((1001, 1002)):
            got = self.channel(result, channel_of("DIFFUSE", "COLOR"), index)
            self.check("tile_%d" % tile, got, colour, fx.interior())
            self.check_file(result, "DiffusePassColor", got, colour=True, tile=tile)

    def test_lighting_maps_cover_the_texels_their_own_rays_hit(self):
        # High to low onto two UDIM tiles from a source that covers only part of the target, in one set with a
        # tangent normal and a colour node map (bakes with rays and margins of their own, which ran before): a lighting
        # map covers exactly the texels its own bake's rays hit (its coverage pass), holding the neutral value where
        # they missed. The whole source is shaded by a roof, so a covered Shadow texel is 0 and a missed one 1 (review
        # M1: coverage read from another bake kept missed texels as shadow and could drop covered ones).
        target = fx.split_plane("Under", ((0, 0), (1, 0), (1, 1), (0, 1)), ((1, 0), (2, 0), (2, 1), (1, 1)))
        for index in range(2):
            target.data.materials.append(bpy.data.materials.new("UnderMat%d" % index))
        mesh = bpy.data.meshes.new("Partial")
        mesh.from_pydata([(-1.0, -1, 0.02), (0.5, -1, 0.02), (0.5, 1, 0.02), (-1.0, 1, 0.02)], [], [(0, 1, 2, 3)])
        source = bpy.data.objects.new("Partial", mesh)
        bpy.context.scene.collection.objects.link(source)
        tree = Tree("PartialMat")
        paint = tree.node("ShaderNodeRGB")
        paint.name = "Paint"
        paint.outputs[0].default_value = (0.2, 0.6, 0.9, 1.0)
        # A Diffuse BSDF: its diffuse colour is its colour (a Principled BSDF's specular layer takes 3 to 4 %).
        source.data.materials.append(tree.surface(tree.node("ShaderNodeBsdfDiffuse",
                                                            Color=(0.7, 0.3, 0.1, 1.0)).outputs[0]))
        direct_only()
        sun()
        occluder("Roof", (-3.0, 3.0), (-3.0, 3.0), z=2.0)
        result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1, maps=["NORMAL"],
                               light_maps=[light("SHADOW"), light("DIFFUSE", "COLOR")],
                               node_maps=[{"material": "PartialMat", "node": "Paint", "output": "Color"}])
        self.assertEqual(result[0].tiles, [1001, 1002])
        u = numpy.meshgrid((numpy.arange(N) + 0.5) / N, numpy.arange(N))[0]
        for index, x in ((0, u - 1.0), (1, u)):   # Tile 1001 is the quad at x -1..0, tile 1002 the one at 0..1.
            hit = x < 0.5
            keep = away(hit) if hit.any() and not hit.all() else numpy.ones_like(hit)
            shadow = self.channel(result, channel_of("SHADOW"), index)
            self.check("shadow_tile_%d" % index, shadow, numpy.repeat((~hit)[..., None], 3, axis=-1).astype(
                numpy.float32), keep, tolerance=0.02)
            diffuse = self.channel(result, channel_of("DIFFUSE", "COLOR"), index)
            expected = numpy.where(hit[..., None], numpy.float32((0.7, 0.3, 0.1)), numpy.float32(0.0))
            self.check("diffuse_colour_tile_%d" % index, diffuse, expected.astype(numpy.float32), keep,
                       tolerance=0.02)
            self.check_file(result, "Shadow", shadow, colour=False, tile=1001 + index)

    def test_a_margin_pads_misses_next_to_hits_only(self):
        # A target island in the middle of its image with room for a margin, a source over its left half only. In
        # high to low Blender's writer leaves texels whose rays missed outside its mask, so its margin pads the misses
        # next to the hits as it pads outside the faces (as Blender's own bake writes them); a lighting map keeps
        # that padding and holds its neutral value on the misses farther than the margin (review r4 M1; a shared
        # set gives faces priority by the hits before the margin: test_native_bake_sets).
        target = fx.plane("Island", uvs=((0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)))
        mat = bpy.data.materials.new("IslandMat")
        if mat.node_tree is None:
            mat.use_nodes = True
        target.data.materials.append(mat)
        mesh = bpy.data.meshes.new("Half")
        mesh.from_pydata([(-1.0, -1, 0.02), (0.0, -1, 0.02), (0.0, 1, 0.02), (-1.0, 1, 0.02)], [], [(0, 1, 2, 3)])
        source = bpy.data.objects.new("Half", mesh)
        bpy.context.scene.collection.objects.link(source)
        tree = Tree("HalfMat")
        source.data.materials.append(tree.surface(tree.node("ShaderNodeBsdfDiffuse",
                                                            Color=(0.7, 0.3, 0.1, 1.0)).outputs[0]))
        direct_only()
        sun()
        occluder("Roof", (-3.0, 3.0), (-3.0, 3.0), z=2.0)
        result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1, margin=8,
                               light_maps=[light("SHADOW")])
        shadow = self.channel(result, channel_of("SHADOW"))[..., 0]
        u = (numpy.arange(N) + 0.5) / N
        uu, vv = numpy.meshgrid(u, u)
        inside = (uu > 0.25) & (uu < 0.75) & (vv > 0.25) & (vv < 0.75)
        hit = inside & (uu < 0.5)
        far = inside & (uu > 0.5 + 10 / N)   # Farther from the hits than the margin (8 texels) reaches.
        keep = away(hit, 2) & away(inside, 2)
        self.record["far_missed_texels"] = int(numpy.count_nonzero(far & keep))
        self.assertTrue(numpy.count_nonzero(far & keep) > 0)
        self.assertTrue((shadow[far & keep] == 1.0).all(), "a missed texel beyond the margin was not neutral")
        self.assertTrue((shadow[hit & keep] < 0.02).all(), "a hit texel is not shaded")
        margin_next_to_hit = (uu < 0.25) & (uu > 0.25 - 4 / N) & (vv > 0.3) & (vv < 0.7)
        self.assertTrue((shadow[margin_next_to_hit] < 0.02).all(), "the margin next to the hits is not their light")

    def test_a_shared_set_keeps_earlier_light_under_later_padding(self):
        # Two targets over the same UV square merged into one set (bake_maps_atlas), each baked high to low through
        # the native multi-pass bake: the first from a red source over all of it, the second from a blue source over
        # its left half, with an 8 px margin. The second's margin pads its misses next to its hits; its hits win, and
        # everywhere it missed (padded or not) the first one's red stays (review r4/r5 M1).
        from angelo_agent import bake_maps_atlas as atlas, bake_maps_steps
        runs = []
        read = bake_maps_steps.StepRun.read

        def keep(run):
            runs.append(run)
            return read(run)
        channel = channel_of("DIFFUSE", "COLOR")
        merged = atlas.Atlas("Set", [channel], [], (N, N), 8, {}, {channel: 3}, {channel: (0.0, 0.0, 0.0)})
        full = numpy.ones((N, N, 1), dtype=numpy.float32)
        for index, (colour, xs) in enumerate((((0.8, 0.1, 0.1), (-1.0, 1.0)), ((0.1, 0.1, 0.8), (-1.0, 0.0)))):
            target = fx.plane("Shared%d" % index, location=(6.0 * index, 0.0, 0.0))
            mat = bpy.data.materials.new("SharedMat%d" % index)
            if mat.node_tree is None:
                mat.use_nodes = True
            target.data.materials.append(mat)
            mesh = bpy.data.meshes.new("SharedSource%d" % index)
            mesh.from_pydata([(xs[0], -1, 0.02), (xs[1], -1, 0.02), (xs[1], 1, 0.02), (xs[0], 1, 0.02)], [],
                             [(0, 1, 2, 3)])
            source = bpy.data.objects.new("SharedSource%d" % index, mesh)
            source.location = target.location
            bpy.context.scene.collection.objects.link(source)
            tree = Tree("SharedSourceMat%d" % index)
            source.data.materials.append(tree.surface(tree.node("ShaderNodeBsdfDiffuse",
                                                                Color=(*colour, 1.0)).outputs[0]))
            runs.clear()
            with mock.patch.object(bake_maps_steps.StepRun, "read", keep):
                result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1, margin=8,
                                       light_maps=[light("DIFFUSE", "COLOR")])
            run, = [run for run in runs if run.step.bake_type == bake_maps_steps.LIGHTS]
            merged.merge("Shared%d" % index, {atlas.COVERAGE: [(None, full)],
                                              channel: [(None, self.channel(result, channel))]},
                         {channel: run.masks, (atlas.HITS, channel): run.hits}, {})
            if index == 1:
                self.record["second_padded_misses"] = int(numpy.count_nonzero(
                    run.masks[0][1] & ~run.hits[0][1]))
                self.assertGreater(self.record["second_padded_misses"], 0, "the margin padded no miss here")
        values = merged.result()[0][channel][0][1]
        u = numpy.meshgrid((numpy.arange(N) + 0.5) / N, numpy.arange(N))[0]
        hit = u < 0.5
        keep_mask = away(hit, 2)
        self.check("shared_hits_are_the_second", values, numpy.broadcast_to(numpy.float32((0.1, 0.1, 0.8)),
                   values.shape), hit & keep_mask, tolerance=0.02)
        self.check("shared_misses_keep_the_first", values, numpy.broadcast_to(numpy.float32((0.8, 0.1, 0.1)),
                   values.shape), ~hit & keep_mask, tolerance=0.02)

    def test_refusals_name_the_fix(self):
        from angelo_agent import bake_maps_plan
        target = fx.plane("Ref")
        tree = Tree("RefMat")
        target.data.materials.append(tree.surface(fx.principled(tree)))
        bsdf = [node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled"][0]
        cases = [({"material": "RefMat", "node": bsdf.name}, "colour, value or vector"),
                 ({"material": "RefMat", "node": "Nope"}, "no node named"),
                 ({"material": "Missing", "node": "Nope"}, "no material named"),
                 ({"material": "RefMat", "node": bsdf.name, "output": "Nope"}, "no output named")]
        for item, words in cases:
            with self.assertRaises(JobRequestError) as caught:
                bake_maps_plan.plan(target, [], None, dict(REQUEST, node_maps=[dict(item, name="X")]))
            self.assertIn(words, str(caught.exception))
        unread = Tree("Unread")
        unread.node("ShaderNodeMath").name = "M"
        with self.assertRaises(JobRequestError) as caught:
            bake_maps_plan.plan_all([(target, [], None)], dict(REQUEST, node_maps=[
                {"material": "Unread", "node": "M", "name": "M"}]))
        self.assertIn("None of the objects to bake reads the material Unread", str(caught.exception))


class HeldOutCases(Case):
    group = "HELD_OUT"

    def test_glossy_colour_pass_of_a_glossy_bsdf(self):
        # A Glossy BSDF's colour pass is its directional albedo (its microfacet model's, not the colour itself), so the
        # reference is Blender's own Glossy bake with Color alone, with the panel's passes set otherwise.
        colour = fx.blocks(self.rng, low=0.05, high=0.95)
        target, _tree = self.diffuse_plane("Shiny", colour, "ShaderNodeBsdfGlossy")
        result, = self.run_set([target], light_maps=[light("GLOSSY", "COLOR")])
        got = self.channel(result, channel_of("GLOSSY", "COLOR"))
        reference = fx.reference(target, "GLOSSY", {'COLOR'}, samples=REQUEST["samples"])
        self.check("glossy_colour_vs_stock_glossy_colour", got, reference[..., :3], tolerance=1e-5)
        self.record["glossy_colour_vs_blocks_info"] = fx.errors(got, colour, fx.interior())

    def test_transmission_colour_pass_of_a_glass_bsdf(self):
        colour = fx.blocks(self.rng, low=0.05, high=0.95)
        target, _tree = self.diffuse_plane("Pane", colour, "ShaderNodeBsdfRefraction")
        result, = self.run_set([target], light_maps=[light("TRANSMISSION", "COLOR")])
        got = self.channel(result, channel_of("TRANSMISSION", "COLOR"))
        self.check("transmission_colour_vs_blocks", got, colour, fx.interior())

    def test_shadow_of_a_square_hole(self):
        # A roof over all of the floor but a square hole: only the hole's texels are lit.
        target, _tree = self.diffuse_plane("Yard", numpy.full((N, N, 3), 0.5, numpy.float32))
        direct_only()
        sun()
        for name, xs, ys in (("W", (-2, -0.25), (-2, 2)), ("E", (0.5, 2), (-2, 2)),
                             ("S", (-0.25, 0.5), (-2, -0.5)), ("N", (-0.25, 0.5), (0.25, 2))):
            occluder(name, xs, ys)
        result, = self.run_set([target], light_maps=[light("SHADOW")])
        got = self.channel(result, channel_of("SHADOW"))
        x, y = texel_centres()
        hole = (x > -0.25) & (x < 0.5) & (y > -0.5) & (y < 0.25)
        self.check("shadow_vs_hole", got, numpy.repeat(hole[..., None], 3, axis=-1).astype(numpy.float32), away(hole),
                   tolerance=0.02)

    def test_a_coloured_shadow_keeps_its_colour_as_blender_bakes_it(self):
        # A tinted pane over half the floor: its shadow lets red through and stops green and blue. The map holds
        # Cycles' attenuation per channel, exactly what Blender's own Shadow bake writes (review S6).
        target, _tree = self.diffuse_plane("Ground", numpy.full((N, N, 3), 0.7, numpy.float32))
        direct_only()
        sun()
        pane = occluder("Pane", (-2.0, 0.0), (-2.0, 2.0))
        glass = Tree("Tint")
        tint = glass.node("ShaderNodeBsdfTransparent")
        tint.inputs["Color"].default_value = (1.0, 0.1, 0.1, 1.0)
        pane.data.materials.append(glass.surface(tint.outputs[0]))
        result, = self.run_set([target], light_maps=[light("SHADOW")])
        got = self.channel(result, channel_of("SHADOW"))
        image = bpy.data.images.new("PlainShadow", N, N, alpha=True, float_buffer=True, is_data=True)
        try:
            bpy.context.scene.cycles.samples = REQUEST["samples"]
            plain = fx.native_bake(target, image, "SHADOW", {'NONE'})
        finally:
            bpy.data.images.remove(image)
        self.check("coloured_shadow_vs_plain_bake", got, plain[..., :3], tolerance=1e-5)
        x, _y = texel_centres()
        under = (x < 0.0) & away(x < 0.0)
        self.assertGreater(float(got[under][:, 0].mean() - got[under][:, 1].mean()), 0.3, "the shadow keeps its tint")

    def test_a_group_output_is_found_by_identifier_before_name(self):
        # A group whose two outputs share a display name: the name alone is refused naming the identifiers; each
        # identifier bakes its own output (review M5).
        from angelo_agent.job_spec import JobRequestError as RequestError
        group = bpy.data.node_groups.new("Twins", "ShaderNodeTree")
        first = group.interface.new_socket("Value", in_out='OUTPUT', socket_type='NodeSocketFloat')
        second = group.interface.new_socket("Value", in_out='OUTPUT', socket_type='NodeSocketFloat')
        out = group.nodes.new("NodeGroupOutput")
        for index, number in ((0, 0.25), (1, 0.75)):
            value = group.nodes.new("ShaderNodeValue")
            value.outputs[0].default_value = number
            group.links.new(value.outputs[0], out.inputs[index])
        target = fx.plane("Twin")
        tree = Tree("TwinMat")
        holder = tree.nodes.new("ShaderNodeGroup")
        holder.node_tree, holder.name = group, "Twins"
        target.data.materials.append(tree.surface(fx.principled(tree)))
        with self.assertRaises(RequestError) as caught:
            self.run_set([target], node_maps=[{"material": "TwinMat", "node": "Twins", "output": "Value"}])
        self.assertIn(second.identifier, str(caught.exception))
        for socket, number in ((first, 0.25), (second, 0.75)):
            result, = self.run_set([target], node_maps=[{"material": "TwinMat", "node": "Twins",
                                                         "output": socket.identifier, "name": "Twin" + str(int(number * 100))}])
            got = self.channel(result, extra.node_channel("VALUE", "Twin" + str(int(number * 100))))
            self.check("group_%s" % socket.identifier, got, numpy.full((N, N, 1), number, numpy.float32))

    def test_node_map_colour_ramp_from_sources(self):
        # The node is in the source's material: high to low, its colour lands on the target.
        values = fx.blocks(self.rng, 1)
        target = fx.plane("Low")
        target.data.materials.append(bpy.data.materials.new("LowMat"))
        source = fx.plane("High", location=(0.0, 0.0, 0.02))
        tree = Tree("HighMat")
        ramp = tree.node("ShaderNodeValToRGB", Fac=tree.texture(fx.image_of("RampImg", values)))
        ramp.name = "Ramp"
        ramp.color_ramp.elements[0].color = (1.0, 0.0, 0.0, 1.0)
        ramp.color_ramp.elements[1].color = (0.0, 0.0, 1.0, 1.0)
        source.data.materials.append(tree.surface(fx.principled(tree)))
        result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1,
                               node_maps=[{"material": "HighMat", "node": "Ramp", "output": "Color"}])
        got = self.channel(result, extra.node_channel("COLOR", "RampColor"))
        fac = values[..., :1]
        expected = numpy.concatenate([1.0 - fac, numpy.zeros_like(fac), fac], axis=-1)
        self.check("ramp_vs_closed_form", got, expected, fx.interior())
        self.check_file(result, "RampColor", got, colour=True)


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else Path(os.environ["ANGELO_QA_DIR"]) / "bake-light-node-maps.json"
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
        raise AssertionError("Lighting and node map bakes failed; see the receipt and process log")
