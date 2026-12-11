# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Node maps on sources whose modifiers give faces a material no slot holds: the bake shades what its render
evaluation gives (doc/angelo/long_jobs.rst, "Node maps").

Run through ``run_native_suites.py --include test_blender_bake_modifier_materials``
or an isolated Angelo with --background --factory-startup --python-exit-code 1
--python <this file> -- <receipt.json>. Real Cycles CPU bakes at 64 pixels.

A two-face source, high to low; a Geometry Nodes Set Material gives its second face
an emissive material. The node map of the first face's material must read the
node's value on the first face and 0 where the bake shades the emissive material:
with the modifier on everywhere (review r6), on for render only (review r7), with
its selection off in the viewport by Is Viewport (held out), and, the reverse, on
in the viewport only, where the bake never shades it and both faces read the value.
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
from bake_maps_fixtures import Tree  # noqa: E402
from angelo_agent import bake_maps_extra as extra  # noqa: E402
from angelo_agent import bake_maps_plan, bake_maps_scratch, bake_maps_steps  # noqa: E402
from angelo_agent.job_spec import JobRequestError  # noqa: E402

from bake_light_fixtures import REQUEST, RESULTS, Case, away, texel_centres  # noqa: E402

DRIVER_CALLS = []


def qa_bake_driver():
    """A scripted driver's own Python (outside the shipped scripts): counted each time an evaluation runs it."""
    DRIVER_CALLS.append(1)
    return 0.02


def replace_material(obj, name, old, new, render_only=True):
    """A Geometry Nodes Replace Material modifier (``old`` by ``new`` on every face), enabled for render only."""
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group.is_modifier = True
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inputs, outputs = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
    swap = group.nodes.new("GeometryNodeReplaceMaterial")
    swap.inputs["Old"].default_value, swap.inputs["New"].default_value = old, new
    group.links.new(inputs.outputs[0], swap.inputs[0])
    group.links.new(swap.outputs[0], outputs.inputs[0])
    modifier = obj.modifiers.new(name, "NODES")
    modifier.node_group = group
    modifier.show_viewport = not render_only
    return modifier


def set_material(obj, name, material, second_only=True, render_only=False):
    """A Geometry Nodes Set Material modifier giving ``material`` to the second face (else every face)."""
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group.is_modifier = True
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inputs, outputs = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
    setter = group.nodes.new("GeometryNodeSetMaterial")
    setter.inputs["Material"].default_value = material
    if second_only:
        index, compare = group.nodes.new("GeometryNodeInputIndex"), group.nodes.new("FunctionNodeCompare")
        compare.data_type, compare.operation = 'INT', 'EQUAL'
        a, b = (next(socket for socket in compare.inputs if socket.name == letter and socket.enabled)
                for letter in "AB")
        b.default_value = 1
        group.links.new(index.outputs[0], a)
        group.links.new(compare.outputs[0], setter.inputs["Selection"])
    group.links.new(inputs.outputs[0], setter.inputs[0])
    group.links.new(setter.outputs[0], outputs.inputs[0])
    modifier = obj.modifiers.new(name, "NODES")
    modifier.node_group = group
    modifier.show_viewport = not render_only
    return modifier


def scratch(name, value=0.0):
    image = bpy.data.images.new(name, 8, 8, alpha=True, float_buffer=True, is_data=True)
    image.pixels.foreach_set(numpy.full(8 * 8 * 4, value, numpy.float32))
    image.update()
    return image


def pointed(material, image):
    """``material``'s active, selected image node holds ``image`` (where a bake writes)."""
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    material.node_tree.nodes.active, node.select = node, True
    return node


def native_bake(target, staged, image):
    """object.bake as a texture set's Emit step calls it: the staged materials and the set's own image."""
    with bpy.context.temp_override(active_object=target, object=target, selected_objects=[target],
                                   selected_editable_objects=[target]):
        return bpy.ops.object.bake(type="EMIT", use_clear=True, margin=0, target="IMAGE_TEXTURES",
                                   save_mode="INTERNAL", angelo_image=str(image.session_uid),
                                   angelo_materials=" ".join(str(material.session_uid) for material in staged))


def values(image):
    out = numpy.empty(len(image.pixels), numpy.float32)
    image.pixels.foreach_get(out)
    return out


def masked(name, value=0.6):
    """A material whose Value node "Mask" holds ``value``: the node map's source."""
    tree = Tree(name)
    mask = tree.node("ShaderNodeValue")
    mask.name, mask.outputs[0].default_value = "Mask", value
    return tree.surface(fx.principled(tree))


def node_map(material):
    return {"material": material.name, "node": "Mask", "output": "Value"}


class ModifierCase(Case):
    """The shared fixture; its subclasses hold the cases."""

    def modifier_material_case(self, name, viewport, render, second, is_viewport=False):
        target = fx.plane("Under" + name)
        under = bpy.data.materials.new("UnderMat" + name)
        if under.node_tree is None:
            under.use_nodes = True
        target.data.materials.append(under)
        source = fx.split_plane("TwoSided" + name, ((0, 0), (0.5, 0), (0.5, 1), (0, 1)),
                                ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
        source.location.z = 0.02
        source.data.polygons[1].material_index = 0
        tree = Tree("Masked" + name)
        mask = tree.node("ShaderNodeValue")
        mask.name, mask.outputs[0].default_value = "Mask", 0.6
        masked = tree.surface(fx.principled(tree))
        source.data.materials.append(masked)
        glow = Tree("Glowing" + name)
        glowing = glow.surface(glow.node("ShaderNodeEmission", Color=(1.0, 1.0, 1.0, 1.0), Strength=5.0).outputs[0])
        group = bpy.data.node_groups.new("GlowSecond" + name, "GeometryNodeTree")
        group.is_modifier = True
        group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        inputs, outputs = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
        setter = group.nodes.new("GeometryNodeSetMaterial")
        setter.inputs["Material"].default_value = glowing
        index, compare = group.nodes.new("GeometryNodeInputIndex"), group.nodes.new("FunctionNodeCompare")
        compare.data_type, compare.operation = 'INT', 'EQUAL'
        a, b = (next(socket for socket in compare.inputs if socket.name == name_ and socket.enabled)
                for name_ in "AB")
        b.default_value = 1
        group.links.new(index.outputs[0], a)
        selection = compare.outputs[0]
        if is_viewport:   # The second face, but not in the viewport.
            gate = group.nodes.new("FunctionNodeBooleanMath")
            gate.operation = 'NIMPLY'
            group.links.new(selection, gate.inputs[0])
            group.links.new(group.nodes.new("GeometryNodeIsViewport").outputs[0], gate.inputs[1])
            selection = gate.outputs[0]
        group.links.new(selection, setter.inputs["Selection"])
        group.links.new(inputs.outputs[0], setter.inputs[0])
        group.links.new(setter.outputs[0], outputs.inputs[0])
        modifier = source.modifiers.new("GlowSecond", "NODES")
        modifier.node_group = group
        modifier.show_viewport, modifier.show_render = viewport, render
        result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1,
                               node_maps=[{"material": masked.name, "node": "Mask", "output": "Value"}])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        x, _y = texel_centres()
        expected = numpy.where(x < 0.0, 0.6, second).astype(numpy.float32)[..., None]
        self.check("node_map_on_the_modifier_material_" + name.lower(), got, expected, away(x < 0.0),
                   tolerance=0.01)


class DevCases(ModifierCase):
    group = "DEV"

    def test_a_node_map_is_zero_on_a_material_a_modifier_gives_the_source(self):
        # High to low from a two-face source whose second face Geometry Nodes' Set Material gives an emissive
        # material no slot holds. Cycles shades that face with it, so the node map's Emit graph covers it too: the
        # node's value on the first face, 0 on the second (review r6: its emission had leaked into the map).
        self.modifier_material_case("Both", viewport=True, render=True, second=0.0)

    def test_a_render_only_modifier_material_is_covered_too(self):
        # The same modifier enabled for render only: the bake evaluates for render, so the second face is still the
        # emissive material's and the map must read 0 there (review r7: the viewport graph never showed it).
        self.modifier_material_case("RenderOnly", viewport=False, render=True, second=0.0)


class HeldOutCases(ModifierCase):
    group = "HELD_OUT"

    def test_an_is_viewport_switch_material_is_covered_too(self):
        # Held out from r7's case: the modifier on in both, its selection off in the viewport by Is Viewport.
        self.modifier_material_case("IsViewport", viewport=True, render=True, second=0.0, is_viewport=True)

    def test_a_viewport_only_modifier_material_is_not_read(self):
        # The reverse: enabled in the viewport only, the bake never shades the emissive material, so both faces
        # are the masked material's and read its value.
        self.modifier_material_case("ViewportOnly", viewport=True, render=False, second=0.6)


class ReviewR8Cases(ModifierCase):
    group = "DEV"

    def source_over(self, name):
        target = fx.plane("Under" + name)
        under = bpy.data.materials.new("UnderMat" + name)
        if under.node_tree is None:
            under.use_nodes = True
        target.data.materials.append(under)
        source = fx.plane("Over" + name)
        source.location.z = 0.02
        return target, source

    def far(self):
        return dict(REQUEST, extrusion=0.05, ray_distance=0.1)

    def test_a_material_replaced_everywhere_at_render_is_not_a_node_map_source(self):
        # Replace Material swaps A for B on every face of the source, for render only: Cycles never shades A, so a
        # node map of A is refused and one of B reads B's value everywhere (review r8).
        target, source = self.source_over("Swap")
        a, b = masked("SwapA", 0.3), masked("SwapB", 0.6)
        source.data.materials.append(a)
        replace_material(source, "SwapAB", a, b)
        with self.assertRaises(JobRequestError):
            bake_maps_plan.plan_all([(target, [source], None)],
                                    dict(self.far(), node_maps=extra.check_node([node_map(a)])))
        result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1, node_maps=[node_map(b)])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        self.check("node_map_of_the_replacing_material", got, numpy.full(got.shape, 0.6, numpy.float32),
                   fx.interior(), tolerance=0.01)

    def test_a_material_left_in_an_unused_slot_is_not_a_node_map_source(self):
        # Set Material gives B to every face and leaves A in its slot: no face renders with A (review r9).
        target, source = self.source_over("Unused")
        a, b = masked("UnusedA", 0.3), masked("UnusedB", 0.6)
        source.data.materials.append(a)
        set_material(source, "UnusedAll", b, second_only=False)
        with self.assertRaises(JobRequestError):
            bake_maps_plan.plan_all([(target, [source], None)],
                                    dict(self.far(), node_maps=extra.check_node([node_map(a)])))
        result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1, node_maps=[node_map(b)])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        self.check("node_map_of_the_material_every_face_has", got, numpy.full(got.shape, 0.6, numpy.float32),
                   fx.interior(), tolerance=0.01)

    def test_an_empty_replacement_is_refused_with_its_fix(self):
        target, source = self.source_over("Emptied")
        a = masked("EmptiedA", 0.3)
        source.data.materials.append(a)
        replace_material(source, "EmptiedNone", a, None)
        with self.assertRaises(JobRequestError) as refused:
            bake_maps_plan.plan_all([(target, [source], None)], self.far())
        self.assertIn("renders with no material", str(refused.exception))

    def test_a_target_slot_replaced_at_render_bakes_into_the_set(self):
        # The target's second slot replaced at render by B, which has an image of its own active: B's faces bake
        # into the set's image (B's value there, 0 on the first slot's), and B's own image keeps its texels.
        target = fx.split_plane("TwoSlots", ((0, 0), (0.5, 0), (0.5, 1), (0, 1)), ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
        first, second, b = masked("SlotOne", 0.3), masked("SlotTwo", 0.9), masked("SlotB", 0.6)
        first.node_tree.nodes["Mask"].name = "Other"   # Only B has the node map's node.
        second.node_tree.nodes["Mask"].name = "Other"
        target.data.materials.append(first)
        target.data.materials.append(second)
        own = scratch("SlotBOwn", 0.25)
        pointed(b, own)
        replace_material(target, "SlotSwap", second, b)
        result, = self.run_set([target], node_maps=[node_map(b)])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        x, _y = texel_centres()
        expected = numpy.where(x < 0.0, 0.0, 0.6).astype(numpy.float32)[..., None]
        self.check("replaced_slot_bakes_into_the_set", got, expected, away(x < 0.0), tolerance=0.01)
        self.assertTrue((values(own) == 0.25).all(), "the replacing material's own image was written")

    def test_a_slot_a_modifier_adds_to_the_target_bakes_into_the_set(self):
        # A one-slot target whose second face Set Material gives B: the evaluated mesh has a slot the object has not.
        # Its faces bake through the last slot's image, the set's, with B's value there (review r9).
        target = fx.split_plane("AddedSlot", ((0, 0), (0.5, 0), (0.5, 1), (0, 1)), ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
        target.data.polygons[1].material_index = 0
        first, b = masked("AddedOne", 0.3), masked("AddedB", 0.6)
        first.node_tree.nodes["Mask"].name = "Other"
        target.data.materials.append(first)
        set_material(target, "AddedSecond", b)
        result, = self.run_set([target], node_maps=[node_map(b)])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        x, _y = texel_centres()
        expected = numpy.where(x < 0.0, 0.0, 0.6).astype(numpy.float32)[..., None]
        self.check("added_slot_bakes_into_the_set", got, expected, away(x < 0.0), tolerance=0.01)

    def test_a_view_layer_override_refuses_the_materials_maps_in_the_jobs_view_layer(self):
        # A Material Override renders in place of every material: a node map (an Emit step) is refused in the job's
        # own view layer, while the context's view layer (no override) plans the same request (review r8, r9).
        target = fx.plane("Overridden")
        own = masked("OverriddenMat")
        target.data.materials.append(own)
        layer = bpy.context.scene.view_layers.new("Clay")
        layer.material_override = masked("ClayMat")
        request = dict(REQUEST, node_maps=extra.check_node([node_map(own)]))
        try:
            with self.assertRaises(JobRequestError) as refused:
                bake_maps_plan.plan(target, [], None, request, view_layer=layer)
            self.assertIn("Material Override", str(refused.exception))
            planned = bake_maps_plan.plan(target, [], None, request)
            self.assertTrue(any(step.bake_type == "EMIT" for step in planned.steps))
        finally:
            bpy.context.scene.view_layers.remove(layer)

    def test_admission_runs_no_driver_python_and_sees_the_render_materials(self):
        # A scripted driver on the source, its graph left needing an update: admission reads the render materials
        # (B, which a render-only Replace Material gives) without running the driver's Python, which keeps its
        # value (review r8, r9); the bake then runs it as a render does and bakes B's value.
        target, source = self.source_over("Driven")
        a, b = masked("DrivenA", 0.3), masked("DrivenB", 0.6)
        source.data.materials.append(a)
        replace_material(source, "DrivenAB", a, b)
        bpy.app.driver_namespace["qa_bake_driver"] = qa_bake_driver
        driver = source.driver_add("location", 2).driver
        driver.type, driver.expression = 'SCRIPTED', "qa_bake_driver()"
        try:
            before = len(DRIVER_CALLS)
            planned = bake_maps_plan.plan(target, [source], None, dict(self.far(), node_maps=extra.check_node(
                [node_map(b)])))
            self.assertEqual(len(DRIVER_CALLS), before, "admission ran the driver's Python")
            self.assertEqual(planned.graph_materials, [b])
            result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1, node_maps=[node_map(b)])
            got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
            self.check("driven_source_node_map", got, numpy.full(got.shape, 0.6, numpy.float32), fx.interior(),
                       tolerance=0.01)
        finally:
            source.driver_remove("location", 2)
            del bpy.app.driver_namespace["qa_bake_driver"]

    def test_the_native_bake_refuses_what_was_not_staged_before_writing(self):
        # object.bake with the staged materials and the set's image refuses, writing nothing: a render-only material
        # it did not stage, a Material Override (even of a staged material), and a target slot pointed at another
        # image (a prefilled one of the person's, which keeps its texels: nothing was cleared ahead).
        target = fx.split_plane("Staged", ((0, 0), (0.5, 0), (0.5, 1), (0, 1)), ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
        target.data.polygons[1].material_index = 0
        a, b = masked("StagedA", 0.3), masked("StagedB", 0.6)
        target.data.materials.append(a)
        image = scratch("StagedScratch", 0.5)
        pointed(a, image)
        modifier = set_material(target, "StagedSecond", b, render_only=True)
        pointed(b, image)
        with self.assertRaisesRegex(RuntimeError, "did not prepare"):
            native_bake(target, [a], image)
        self.assertTrue((values(image) == 0.5).all(), "a refused bake wrote")
        modifier.show_render = False
        bpy.context.view_layer.material_override = a
        try:
            with self.assertRaisesRegex(RuntimeError, "Material Override"):
                native_bake(target, [a], image)
        finally:
            bpy.context.view_layer.material_override = None
        persons = scratch("StagedPersons", 0.25)
        pointed(a, persons)
        with self.assertRaisesRegex(RuntimeError, "does not bake into the bake's image"):
            native_bake(target, [a], image)
        self.assertTrue((values(persons) == 0.25).all(), "the person's image was cleared or written")
        pointed(a, image)
        native_bake(target, [a], image)   # As staged: it bakes.
        self.assertFalse((values(image) == 0.5).all(), "the staged bake wrote nothing")

    def test_a_one_slot_target_replaced_then_set_bakes_through_its_image_table(self):
        # Replace Material swaps the one slot's A for C, then Set Material gives B every face: B's faces bake through
        # the image table's only slot, C's, which the set must point at its image (review r10 M3); C's own image
        # keeps its texels.
        target = fx.plane("ReplacedSet")
        a, b, c = masked("ReplacedSetA", 0.3), masked("ReplacedSetB", 0.6), masked("ReplacedSetC", 0.9)
        a.node_tree.nodes["Mask"].name = c.node_tree.nodes["Mask"].name = "Other"
        target.data.materials.append(a)
        own = scratch("ReplacedSetCOwn", 0.25)
        pointed(c, own)
        replace_material(target, "ReplacedSetAC", a, c, render_only=False)
        set_material(target, "ReplacedSetB", b, second_only=False)
        result, = self.run_set([target], node_maps=[node_map(b)])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        self.check("replaced_then_set_one_slot_target", got, numpy.full(got.shape, 0.6, numpy.float32),
                   fx.interior(), tolerance=0.01)
        self.assertTrue((values(own) == 0.25).all(), "the replacing material's own image was written")

    def test_a_target_slot_emptied_at_render_is_refused_at_admission(self):
        # High to low onto a target whose only material a render-only Replace Material clears: its faces would
        # bake through a slot with no image, so admission refuses it with its fix (review r10 S2).
        target, source = self.source_over("EmptyDest")
        source.data.materials.append(masked("EmptyDestSrc", 0.6))
        replace_material(target, "EmptyDestNone", target.data.materials[0], None)
        with self.assertRaises(JobRequestError) as refused:
            bake_maps_plan.plan_all([(target, [source], None)], self.far())
        self.assertIn("empty material slot", str(refused.exception))

    def test_a_scratch_image_renamed_at_bake_start_is_bound_by_identity(self):
        # What a bake-start handler (object_bake_pre, on the invoked path; the check is the same) can leave: the
        # set's image renamed, the person's image under its name in the active node. The bake, bound by session
        # UID, refuses and the person's image keeps its texels; cleanup removes the renamed scratch image by its
        # token and never the person's image of the recorded name (review r10 M5).
        target = fx.plane("Renamed")
        a = masked("RenamedA", 0.6)
        target.data.materials.append(a)
        image = bake_maps_steps.scratch_image((8, 8), [])
        record = bake_maps_scratch.scratch_record(image)
        image.name = "RenamedMoved"
        persons = scratch(record[0], 0.25)
        pointed(a, persons)
        with self.assertRaisesRegex(RuntimeError, "does not bake into the bake's image"):
            native_bake(target, [a], image)
        self.assertEqual(persons.name, record[0])
        self.assertTrue((values(persons) == 0.25).all(), "the person's image was cleared or written")
        bake_maps_steps.restore_notes({"images": [record]})
        self.assertIn(record[0], bpy.data.images, "cleanup removed the person's image of the recorded name")
        self.assertNotIn("RenamedMoved", bpy.data.images, "cleanup left the renamed scratch image")

    def test_an_unreached_slot_replaced_at_render_keeps_its_image(self):
        # Every face is A's; a render-only Replace Material swaps the unused slot's B for C, whose selected image is
        # the person's. The bake's image table registers every slot's image, so C is staged too, and C's own image
        # keeps its texels while A's map bakes (review r11 M1: it was cleared).
        target = fx.plane("Unreached")
        a, b, c = masked("UnreachedA", 0.6), masked("UnreachedB", 0.3), masked("UnreachedC", 0.9)
        target.data.materials.append(a)
        target.data.materials.append(b)
        own = scratch("UnreachedCOwn", 0.25)
        pointed(c, own)
        replace_material(target, "UnreachedBC", b, c)
        result, = self.run_set([target], node_maps=[node_map(a)])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        self.check("unreached_slot_keeps_its_image", got, numpy.full(got.shape, 0.6, numpy.float32), fx.interior(),
                   tolerance=0.01)
        self.assertTrue((values(own) == 0.25).all(), "an unreached slot's image was cleared or written")

    def test_the_shader_cycles_resolves_through_the_data_slots_is_the_one_baked(self):
        # The source's second slot links B to the object; Geometry Nodes outputs a mesh whose only data material is
        # C, every face index 1. Cycles resolves index 1 through the data's one slot to C, so a node map of B is
        # refused and one of C reads C's value (review r11 M2: B was read, C's emission unstaged).
        target, source = self.source_over("DataSlot")
        a, b, c = masked("DataSlotA", 0.3), masked("DataSlotB", 0.9), masked("DataSlotC", 0.6)
        source.data.materials.append(a)
        source.data.materials.append(a)
        source.material_slots[1].link = 'OBJECT'
        source.material_slots[1].material = b
        # The geometry of an object outside the scene whose one data material is C (Object Info), every face index 1.
        held = bpy.data.meshes.new("DataSlotHeld")
        held.from_pydata([(-1.1, -1.1, 0), (1.1, -1.1, 0), (1.1, 1.1, 0), (-1.1, 1.1, 0)], [], [(0, 1, 2, 3)])
        held.materials.append(c)
        group = bpy.data.node_groups.new("DataSlotGeometry", "GeometryNodeTree")
        group.is_modifier = True
        group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        info, index = group.nodes.new("GeometryNodeObjectInfo"), group.nodes.new("GeometryNodeSetMaterialIndex")
        info.inputs["Object"].default_value = bpy.data.objects.new("DataSlotHeld", held)
        index.inputs["Material Index"].default_value = 1
        group.links.new(info.outputs["Geometry"], index.inputs[0])
        group.links.new(index.outputs[0], group.nodes.new("NodeGroupOutput").inputs[0])
        source.modifiers.new("DataSlotGeometry", "NODES").node_group = group
        evaluated = source.evaluated_get(bpy.context.evaluated_depsgraph_get())
        self.assertEqual([m.name for m in evaluated.data.materials], [c.name], "the fixture's premise")
        with self.assertRaises(JobRequestError):
            bake_maps_plan.plan_all([(target, [source], None)],
                                    dict(self.far(), node_maps=extra.check_node([node_map(b)])))
        result, = self.run_set([target], [source], extrusion=0.05, ray_distance=0.1, node_maps=[node_map(c)])
        got = self.channel(result, extra.node_channel("VALUE", "MaskValue"))
        self.check("node_map_of_the_data_slot_shader", got, numpy.full(got.shape, 0.6, numpy.float32),
                   fx.interior(), tolerance=0.01)

    def test_cleanup_takes_the_scratch_datablock_never_a_copy_or_an_unproven_image(self):
        # A copy keeps the token: live cleanup removes the scratch datablock by UID, renamed or not, never the copy
        # under its old name; a malformed or name-only record removes nothing; another process's record without
        # the scene's reference removes nothing, not even the one image carrying its token (r11 M3, r12).
        steps = bake_maps_steps
        image = steps.scratch_image((8, 8), [])
        record = bake_maps_scratch.scratch_record(image)
        copy = image.copy()
        image.name = "CleanupMoved"
        copy.name = record[0]
        plain = scratch("CleanupPlain", 0.25)
        steps.restore_notes({"images": [["CleanupPlain", None, 0, "x"], ["CleanupPlain"], "CleanupPlain",
                                        ["CleanupPlain", None]]})
        self.assertIn("CleanupPlain", bpy.data.images)
        steps.restore_notes({"images": [record]})
        self.assertNotIn("CleanupMoved", bpy.data.images, "the renamed scratch image was left")
        self.assertIn(record[0], bpy.data.images, "the copy under the old name was removed")
        reopened = list(record[:3]) + ["0" * 32]
        steps.restore_notes({"images": [reopened]})
        self.assertIn(record[0], bpy.data.images, "an unproven copy was removed")
        bpy.data.images.remove(bpy.data.images[record[0]])

    def test_the_query_refuses_an_evaluated_view_layer(self):
        target = fx.plane("Receiver")
        target.data.materials.append(masked("ReceiverMat"))
        depsgraph = bpy.context.evaluated_depsgraph_get()
        with self.assertRaises(RuntimeError):
            depsgraph.view_layer_eval.angelo_render_materials(target)
        shaded, table = bpy.context.view_layer.angelo_render_materials(target)   # One evaluation, both lists.
        self.assertEqual((list(shaded), list(table)), ([target.data.materials[0].session_uid],) * 2)

    def test_an_explicitly_empty_staged_list_refuses_the_native_bake(self):
        # An Emit step that read no material sends "0" (no material's UID): the bake refuses, clearing nothing.
        target = fx.plane("NoneStaged")
        a = masked("NoneStagedA", 0.6)
        target.data.materials.append(a)
        image = scratch("NoneStagedScratch", 0.5)
        pointed(a, image)
        with bpy.context.temp_override(active_object=target, object=target, selected_objects=[target],
                                       selected_editable_objects=[target]):
            with self.assertRaisesRegex(RuntimeError, "did not prepare"):
                bpy.ops.object.bake(type="EMIT", use_clear=True, margin=0, target="IMAGE_TEXTURES",
                                    save_mode="INTERNAL", angelo_image=str(image.session_uid), angelo_materials="0")
        self.assertTrue((values(image) == 0.5).all(), "a refused bake cleared or wrote")
        # High to low from a source with a slot but no face, which every per-face check passes (review r14).
        empty = bpy.data.meshes.new("NoneStagedFaceless")
        empty.from_pydata([(0, 0, 0.02), (1, 0, 0.02)], [(0, 1)], [])
        empty.materials.append(masked("NoneStagedSrc", 0.3))
        source = bpy.data.objects.new("NoneStagedFaceless", empty)
        bpy.context.scene.collection.objects.link(source)
        for staged in ("0", ""):   # An explicitly empty list is a list naming nothing, never "unset" (review r15).
            with bpy.context.temp_override(active_object=target, object=target, selected_objects=[source, target],
                                           selected_editable_objects=[source, target]):
                with self.assertRaisesRegex(RuntimeError, "did not prepare"):
                    bpy.ops.object.bake(type="EMIT", use_clear=True, margin=0, target="IMAGE_TEXTURES",
                                        save_mode="INTERNAL", use_selected_to_active=True, cage_extrusion=0.05,
                                        max_ray_distance=0.1, angelo_image=str(image.session_uid),
                                        angelo_materials=staged)
            self.assertTrue((values(image) == 0.5).all(), "a refused bake from a faceless source cleared or wrote "
                            "(staged %r)" % staged)

    def test_the_query_syncs_a_background_scene_layer_it_copies(self):
        # The render graph copies the background set's scenes with all their view layers: one just added, with an
        # object linked since, must be synced first (review r20; the lite build asserts VIEW_LAYER_OUT_OF_SYNC).
        target = fx.plane("BgTarget")
        target.data.materials.append(masked("BgTargetMat"))
        background = bpy.data.scenes.new("BgSet")
        background.view_layers.new("BgSecond")
        background.collection.objects.link(fx.plane("BgObject"))
        bpy.context.scene.background_set = background
        try:
            shaded, _table = bpy.context.view_layer.angelo_render_materials(target)
            self.assertEqual(list(shaded), [target.data.materials[0].session_uid])
        finally:
            bpy.context.scene.background_set = None
            bpy.data.scenes.remove(background)

    def test_the_query_refuses_a_temporary_mains_scene(self):
        # bpy.data.temp_data() holds another Main: its scene is refused, never evaluated (review r21).
        target = fx.plane("TempTarget")
        target.data.materials.append(masked("TempTargetMat"))
        with bpy.data.temp_data() as temp:
            scene = temp.scenes.new("TempScene")
            layer = scene.view_layers.new("TempSecond")
            with self.assertRaisesRegex(RuntimeError, "current file"):
                layer.angelo_render_materials(target)
            mesh = temp.meshes.new("TempMesh")
            foreign = temp.objects.new("TempObject", mesh)   # And the other way: this file's layer, a temp object.
            with self.assertRaisesRegex(RuntimeError, "current file"):
                bpy.context.view_layer.angelo_render_materials(foreign)

    def test_a_record_of_this_file_never_falls_back_to_the_saved_reference(self):
        # Undo keeps session UIDs: a record of the current file proves its image by UID alone. Its original gone and
        # a copy under the recorded name holding the reference, nothing is removed (review r20).
        steps, scene = bake_maps_steps, bpy.context.scene
        image = steps.scratch_image((8, 8), [])
        record = bake_maps_scratch.scratch_record(image)
        notes = dict(steps.new_notes(), images=[record])
        scene[steps.SCRATCH_REFS] = {}
        steps.hold_scratch(scene, notes)
        image.name = "EpochOriginal"
        copy = image.copy()
        copy.name = record[0]
        scene[steps.SCRATCH_REFS][record[1]] = copy
        bpy.data.images.remove(image)
        steps.restore_notes(notes, scene)
        self.assertIn(record[0], bpy.data.images, "a copy was taken through the saved reference within one file")
        self.assertEqual(scene[steps.SCRATCH_REFS][record[1]], copy)
        del scene[steps.SCRATCH_REFS]

    def test_the_query_reports_faces_without_a_slot_and_nothing_without_faces(self):
        # Faces and no slot: Cycles' default surface, reported as 0; no faces: nothing (review r14 NIT).
        bare = fx.plane("Slotless")
        shaded, table = bpy.context.view_layer.angelo_render_materials(bare)
        self.assertEqual((list(shaded), list(table)), ([0], []))
        mesh = bpy.data.meshes.new("Faceless")
        mesh.from_pydata([(0, 0, 0)], [], [])
        faceless = bpy.data.objects.new("Faceless", mesh)
        bpy.context.scene.collection.objects.link(faceless)
        shaded, table = bpy.context.view_layer.angelo_render_materials(faceless)
        self.assertEqual((list(shaded), list(table)), ([], []))

    def test_a_receiver_whose_faces_render_with_no_material_refuses_a_height_set(self):
        # High to low with Height: the target's own position and normal passes are Emit bakes of the target, so a
        # render-only Set Material that empties every face of it is refused at admission (review r13).
        target, source = self.source_over("EmptyReceiver")
        source.data.materials.append(masked("EmptyReceiverSrc", 0.6))
        set_material(target, "EmptyReceiverNone", None, second_only=False, render_only=True)
        with self.assertRaises(JobRequestError) as refused:
            bake_maps_plan.plan_all([(target, [source], None)], dict(self.far(), maps=["HEIGHT"]))
        self.assertIn("renders with no material", str(refused.exception))

    def test_an_unused_slot_holding_another_image_refuses_the_native_bake(self):
        # The used slot points at the set's image, the unused one still at the person's prefilled image: the bake
        # registers (and would clear) every table slot's image, so it refuses and both keep their texels (r12).
        target = fx.plane("UnusedImage")
        a, b = masked("UnusedImageA", 0.6), masked("UnusedImageB", 0.3)
        target.data.materials.append(a)
        target.data.materials.append(b)
        image, persons = scratch("UnusedImageScratch", 0.5), scratch("UnusedImagePersons", 0.25)
        pointed(a, image)
        pointed(b, persons)
        with self.assertRaisesRegex(RuntimeError, "does not bake into the bake's image"):
            native_bake(target, [a], image)
        self.assertTrue((values(image) == 0.5).all(), "a refused bake wrote")
        self.assertTrue((values(persons) == 0.25).all(), "the unused slot's image was cleared or written")

    def test_a_used_slot_whose_material_was_cleared_refuses_the_native_bake(self):
        # After admission, the used slot's object link is cleared while the data still holds A: Cycles shades the
        # default surface there, which nothing staged, so the bake refuses and writes nothing (review r12).
        target = fx.plane("ClearedLink")
        a = masked("ClearedLinkA", 0.6)
        target.data.materials.append(a)
        image = scratch("ClearedLinkScratch", 0.5)
        pointed(a, image)
        target.material_slots[0].link = 'OBJECT'
        target.material_slots[0].material = None
        with self.assertRaisesRegex(RuntimeError, "did not prepare"):
            native_bake(target, [a], image)
        self.assertTrue((values(image) == 0.5).all(), "a refused bake wrote")


    def test_an_emit_bake_refuses_a_required_material_no_face_reaches(self):
        target = fx.plane("One remaining material")
        missing, remaining = masked("Unused after staging"), masked("Still shaded")
        target.data.materials.append(missing)
        target.data.materials.append(remaining)
        target.data.polygons[0].material_index = 1
        image = scratch("Preserved bake destination", 0.5)
        pointed(missing, image)
        pointed(remaining, image)
        with self.assertRaisesRegex(RuntimeError, "no longer shades any faces"):
            native_bake(target, [missing, remaining], image)
        self.assertTrue((values(image) == 0.5).all(), "the failed bake cleared or wrote the image")

    def test_refused_tangent_normal_restores_multires_uv_smoothing(self):
        target = fx.plane("Multires refused destination")
        material = masked("Multires normal surface")
        target.data.materials.append(material)
        multires = target.modifiers.new("Multires normal", 'MULTIRES')
        smoothing = multires.uv_smooth = 'PRESERVE_BOUNDARIES'
        actual, expected = scratch("Actual normal destination", 0.5), scratch("Expected normal destination")
        pointed(material, actual)
        with bpy.context.temp_override(active_object=target, object=target, selected_objects=[target],
                                       selected_editable_objects=[target]):
            with self.assertRaisesRegex(RuntimeError, "does not bake into the bake's image"):
                bpy.ops.object.bake(type='NORMAL', normal_space='TANGENT', use_clear=True, target='IMAGE_TEXTURES',
                                    angelo_image=str(expected.session_uid))
        self.assertEqual(multires.uv_smooth, smoothing)
        self.assertTrue((values(actual) == 0.5).all(), "the refused normal bake cleared the active image")


class ReopenCases(ModifierCase):
    """Last: they open a saved file, replacing everything the other cases made."""
    group = "DEV"

    def reopen(self, name):
        """Save the current file as ``name`` and open it through the production load hook (job_ui._load_post)."""
        from angelo_agent import job_ui
        path = self.folder / name
        bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
        if job_ui._load_post not in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.append(job_ui._load_post)
        try:
            bpy.ops.wm.open_mainfile(filepath=str(path))
        finally:
            if job_ui._load_post in bpy.app.handlers.load_post:
                bpy.app.handlers.load_post.remove(job_ui._load_post)

    def test_a_file_saved_with_an_emit_step_staged_is_put_back_on_reopen(self):
        # A real Emit step staged (its nodes use the scratch image, its graph is in the material) when the file is
        # saved: reopened, the load hook puts the material back and removes the scratch image (review r14 M1: the
        # reference was never held while the nodes used the image).
        from angelo_agent import bake_maps_held, job_settings
        steps, scene = bake_maps_steps, bpy.context.scene
        target = fx.plane("ReopenStep")
        a = masked("ReopenStepA", 0.6)
        target.data.materials.append(a)
        before = fx.tree_state(a)
        request = dict(REQUEST, node_maps=extra.check_node([node_map(a)]))
        planned, = bake_maps_plan.plan_all([(target, [], None)], request)
        step = next(each for each in planned.steps if each.bake_type == "EMIT")
        notes = steps.new_notes()
        run = steps.StepRun(planned, step, tuple(request["resolution"]), notes, request.get("samples"))
        run.prepare()
        steps.hold_scratch(scene, notes)
        self.assertNotEqual(fx.tree_state(a), before, "the fixture's premise: the step staged the material")
        self.assertEqual(set(scene[steps.SCRATCH_REFS].keys()), {record[1] for record in notes["images"]},
                         "a staged scratch image's reference was not held")
        image_names = []
        for index, image in enumerate(run.images):
            image.name = "Reopen scratch renamed %s" % index
            image_names.append(image.name)
        a.name = "Reopened material renamed"
        group = bpy.data.node_groups.new("Temp shader group", 'ShaderNodeTree')
        notes["graphs"][0]["groups"].append(bake_maps_held.hold(group, scene))
        group.name = "Temp shader group renamed"
        cage = fx.plane("Temp cage")
        notes["objects"].append(bake_maps_held.cage_record(cage, scene))
        cage.name, cage.data.name = "Temp cage renamed", "Temp cage mesh renamed"
        scene[job_settings.TAG] = json.dumps({"job": "qa", "values": {}, "extras": {steps.NOTES_KEY: notes}})
        self.reopen("staged.blend")
        material = bpy.data.materials["Reopened material renamed"]
        self.assertEqual(fx.tree_state(material), before)
        self.assertFalse(set(image_names) & set(bpy.data.images.keys()), "the reopened file kept a renamed scratch image")
        self.assertNotIn("Temp shader group renamed", bpy.data.node_groups)
        self.assertNotIn("Temp cage renamed", bpy.data.objects)
        self.assertNotIn("Temp cage mesh renamed", bpy.data.meshes)
        self.assertNotIn(steps.SCRATCH_REFS, bpy.context.scene, "the scene kept its references")
        self.assertNotIn(bake_maps_held.REFERENCES, bpy.context.scene)
        self.assertNotIn(bake_maps_held.OWNERSHIP, bpy.context.scene)
        self.assertNotIn(bake_maps_held.OWNERSHIP, material)
        self.assertNotIn(job_settings.RECOVERY_EVIDENCE, bpy.context.scene)

    def test_copy_remapped_to_the_original_name_never_inherits_saved_recovery(self):
        from angelo_agent import bake_maps_held, job_settings, job_ui
        steps, scene = bake_maps_steps, bpy.context.scene
        target = fx.plane("Reopened replacement")
        material = masked("Finish before save", 0.6)
        target.data.materials.append(material)
        request = dict(REQUEST, node_maps=extra.check_node([node_map(material)]))
        planned, = bake_maps_plan.plan_all([(target, [], None)], request)
        step = next(each for each in planned.steps if each.bake_type == "EMIT")
        notes = steps.new_notes()
        steps.StepRun(planned, step, tuple(request["resolution"]), notes, request.get("samples")).prepare()
        steps.hold_scratch(scene, notes)
        material["Copy fixture"] = 7
        self.assertIn(bake_maps_held.OWNERSHIP, material)
        replacement = material.copy()   # Copies the temporary nodes and ordinary custom properties.
        name = material.name
        material.name += " original"
        replacement.name = name
        material.user_remap(replacement)
        identities = [notes["nodes"][0]["material"], notes["graphs"][0]["material"]]
        self.assertEqual(target.material_slots[0].material, replacement)
        self.assertTrue(all(scene[bake_maps_held.REFERENCES][item["ref"]] == replacement for item in identities))
        self.assertEqual(replacement["Copy fixture"], 7)
        self.assertNotIn(bake_maps_held.OWNERSHIP, replacement)
        bpy.data.materials.remove(material)
        before = fx.tree_state(replacement)
        scene[job_settings.TAG] = json.dumps({"job": "qa", "values": {}, "extras": {steps.NOTES_KEY: notes}})
        self.reopen("copied-namesake.blend")
        self.assertEqual(fx.tree_state(bpy.data.materials[name]), before)
        scene = bpy.context.scene
        self.assertTrue(all(scene[bake_maps_held.REFERENCES][item["ref"]] == bpy.data.materials[name]
                            for item in identities))
        evidence = json.loads(scene[job_settings.RECOVERY_EVIDENCE])["qa"][0][steps.NOTES_KEY]
        self.assertEqual(evidence["nodes"], notes["nodes"])
        self.assertEqual(evidence["graphs"][0]["material"], notes["graphs"][0]["material"])
        self.assertEqual(job_ui.status_item(None, 0)[1], 'ERROR')

    def test_live_cleanup_keeps_remapped_material_and_scratch_reference_evidence(self):
        from angelo_agent import bake_maps_held, bake_maps_lifecycle, job_settings, job_ui

        steps, scene = bake_maps_steps, bpy.context.scene
        target = fx.plane("Receiver before cleanup")
        original = masked("Material before cleanup", 0.55)
        target.data.materials.append(original)
        original_state = fx.tree_state(original)
        request = dict(REQUEST, node_maps=extra.check_node([node_map(original)]))
        planned, = bake_maps_plan.plan_all([(target, [], None)], request)
        step = next(each for each in planned.steps if each.bake_type == "EMIT")
        notes = steps.new_notes()
        run = steps.StepRun(planned, step, tuple(request["resolution"]), notes, request.get("samples"))
        run.prepare()
        steps.hold_scratch(scene, notes)
        image_name = run.image.name
        material_copy = original.copy()
        # Pack the survivor's edited pixels so the reopened file carries the same image data.
        image_copy = fx.image_of("Remapped scratch survivor", fx.blocks(self.rng))
        self.assertIsNotNone(image_copy.packed_file)
        survivor_pixels = values(image_copy)
        original.user_remap(material_copy)
        run.image.user_remap(image_copy)
        copied_state, copied_name, survivor_name = fx.tree_state(material_copy), material_copy.name, image_copy.name
        material_refs = [notes["nodes"][0]["material"]["ref"], notes["graphs"][0]["material"]["ref"]]
        scratch_ref = notes["images"][0][1]
        expected = json.loads(json.dumps(notes))
        overrides = job_settings.Overrides(scene, "live-remap")
        overrides.note(steps.NOTES_KEY, notes)

        def assert_evidence(owner):
            self.assertNotIn(job_settings.TAG, owner)
            evidence, = json.loads(owner[job_settings.RECOVERY_EVIDENCE])["live-remap"]
            pending = evidence[steps.NOTES_KEY]
            self.assertEqual(pending["nodes"], expected["nodes"])
            self.assertEqual(pending["graphs"][0]["material"], expected["graphs"][0]["material"])
            self.assertEqual((pending["images"], pending["held"]), (expected["images"], [scratch_ref]))
            refs = owner[bake_maps_held.REFERENCES]
            self.assertTrue(all(refs[key] == bpy.data.materials[copied_name] for key in material_refs))
            self.assertEqual(owner[steps.SCRATCH_REFS][scratch_ref], bpy.data.images[survivor_name])
            self.assertTrue(all(bake_maps_held.owns(owner, key) for key in [*material_refs, scratch_ref]))
            self.assertEqual(fx.tree_state(bpy.data.materials[copied_name]), copied_state)
            numpy.testing.assert_array_equal(values(bpy.data.images[survivor_name]), survivor_pixels)

        # This is the live finish after the native bake drains. The original material resolves by UID,
        # while Remap Users has redirected its saved reference and the scratch image's reference.
        bake_maps_lifecycle.restore_live(scene, notes, overrides)
        self.assertEqual(overrides.restore(), [])
        self.assertEqual(fx.tree_state(original), original_state)
        self.assertNotIn(image_name, bpy.data.images)
        assert_evidence(scene)
        self.reopen("live-remap-evidence.blend")
        assert_evidence(bpy.context.scene)
        self.assertEqual(job_ui.status_item(None, 0)[1], 'ERROR')

    def test_previous_name_only_records_remain_evidence_after_a_later_job(self):
        from angelo_agent import job_settings
        scene = bpy.context.scene
        image = scratch("Legacy scratch name")
        image.use_fake_user = True
        legacy = {"images": [image.name], "graphs": [{"material": "A previous material", "groups": []}]}
        scene[job_settings.TAG] = json.dumps({"job": "legacy", "values": {"cycles.samples": 19},
                                             "extras": {bake_maps_steps.NOTES_KEY: legacy}})
        self.reopen("legacy-recovery.blend")
        scene = bpy.context.scene
        self.assertEqual(scene.cycles.samples, 19)
        self.assertIn("Legacy scratch name", bpy.data.images)
        evidence = scene[job_settings.RECOVERY_EVIDENCE]
        entries = json.loads(evidence)["legacy"][0][bake_maps_steps.NOTES_KEY]
        self.assertEqual(entries["images"], legacy["images"])
        self.assertEqual(entries["graphs"], legacy["graphs"])
        later = job_settings.Overrides(scene, "later-job")
        later.apply({"cycles.samples": 1})
        self.assertEqual(later.restore(), [])
        self.assertEqual(scene[job_settings.RECOVERY_EVIDENCE], evidence)

    def test_references_saved_wrong_are_left_alone_and_never_take_another_datablock(self):
        # Something else saved under the references' key is never replaced (it may hold the only user of the
        # person's image: review r15) nor read as references; a group naming another datablock type, even one with
        # the recorded name and token, proves nothing (review r14).
        steps, scene = bake_maps_steps, bpy.context.scene
        persons = scratch("RefsPersons", 0.25)
        scene[steps.SCRATCH_REFS] = persons   # Its only user.
        image = steps.scratch_image((8, 8), [])
        notes, name = {"images": [bake_maps_scratch.scratch_record(image)]}, image.name
        steps.hold_scratch(scene, notes)
        self.assertEqual(scene.get(steps.SCRATCH_REFS), persons, "a value saved under the key was replaced")
        self.assertEqual(persons.users, 1)
        steps.restore_notes(notes, scene, recover=False)
        self.assertNotIn(name, bpy.data.images, "the live cleanup left the scratch image")
        self.assertEqual(scene.get(steps.SCRATCH_REFS), persons)
        scene[steps.SCRATCH_REFS] = None   # A null saved under the key is a value too (review r16).
        image = steps.scratch_image((8, 8), [])
        notes, name = {"images": [bake_maps_scratch.scratch_record(image)]}, image.name
        steps.hold_scratch(scene, notes)
        for moment in ("staged", "cleaned up"):   # Never replaced meanwhile either: a save then keeps it (r17).
            self.assertIn(steps.SCRATCH_REFS, scene.keys(), "a null under the key was replaced (%s)" % moment)
            self.assertIsNone(scene[steps.SCRATCH_REFS])
            if moment == "staged":
                steps.restore_notes(notes, scene, recover=False)
        self.assertNotIn(name, bpy.data.images)
        scene[steps.SCRATCH_REFS] = {"pending": None}   # A null entry of another key beside this set's own (r17).
        image = steps.scratch_image((8, 8), [])
        notes, name = {"images": [bake_maps_scratch.scratch_record(image)]}, image.name
        steps.hold_scratch(scene, notes)
        self.assertEqual(set(scene[steps.SCRATCH_REFS].keys()), {"pending", notes["images"][0][1]})
        steps.restore_notes(notes, scene)
        self.assertNotIn(name, bpy.data.images)
        self.assertEqual(list(scene[steps.SCRATCH_REFS].keys()), ["pending"], "another key's null entry was dropped")
        del scene[steps.SCRATCH_REFS]
        gone = fx.plane("RefsGone")
        holder = fx.plane("RefsHolder")
        holder["pointer"] = gone
        bpy.data.objects.remove(gone)   # The holder's pointer is now null: a group would drop it, an Object never.
        scene[steps.SCRATCH_REFS] = holder
        other = steps.scratch_image((8, 8), [])
        record = list(bake_maps_scratch.scratch_record(other)[:3]) + ["0" * 32]
        steps.restore_notes({"images": [record]}, scene)
        self.assertIn("pointer", holder.keys(), "dropping references touched another datablock's properties")
        self.assertIn(other.name, bpy.data.images)
        decoy = bpy.data.objects.new(record[0], None)   # Its name and token, no Image; only the group uses it.
        decoy[bake_maps_scratch.SCRATCH_MARK] = record[1]
        persons = scratch("RefsUnproven", 0.25)   # The person's image under the same token: not ours, kept.
        scene[steps.SCRATCH_REFS] = {record[1]: decoy}
        steps.restore_notes({"images": [record]}, scene)
        self.assertIn(record[0], bpy.data.objects, "a reference to another datablock type was removed")
        self.assertEqual(decoy.users, 1, "the only reference to an unproven datablock was dropped (review r16)")
        self.assertIn(other.name, bpy.data.images, "an unproven image was removed")
        scene[steps.SCRATCH_REFS] = {record[1]: persons}
        steps.restore_notes({"images": [record]}, scene)
        self.assertEqual((persons.users, persons.name), (1, "RefsUnproven"), "the person's image lost its reference")
        # One record twice, live: the original renamed, a copy given its name and the reference remapped to it. The
        # original is proven once and removed once; the copy keeps the reference that is its only user (review r18).
        image = steps.scratch_image((8, 8), [])
        twice = bake_maps_scratch.scratch_record(image)
        notes = dict(steps.new_notes(), images=[twice, twice])
        scene[steps.SCRATCH_REFS] = {}
        steps.hold_scratch(scene, notes)
        image.name = "RefsTwiceMoved"
        copy = image.copy()
        copy.name = twice[0]
        scene[steps.SCRATCH_REFS][twice[1]] = copy
        steps.restore_notes(notes, scene, recover=False)
        self.assertNotIn("RefsTwiceMoved", bpy.data.images, "the proven original was left")
        self.assertEqual((scene[steps.SCRATCH_REFS][twice[1]], copy.users), (copy, 1), "the copy lost its reference")
        # A null under the recorded token before staging is never installed here, so never dropped; the image a fake
        # user keeps stays too (review r18).
        image = steps.scratch_image((8, 8), [])
        image.use_fake_user = True
        kept = bake_maps_scratch.scratch_record(image)
        scene[steps.SCRATCH_REFS] = {kept[1]: None}
        notes = dict(steps.new_notes(), images=[kept])
        steps.hold_scratch(scene, notes)
        self.assertIsNone(scene[steps.SCRATCH_REFS][kept[1]], "staging replaced a null it never installed")
        steps.restore_notes(notes, scene)
        self.assertIn(kept[1], scene[steps.SCRATCH_REFS].keys(), "a null this set never installed was dropped")
        self.assertIsNone(scene[steps.SCRATCH_REFS][kept[1]], "cleanup replaced a null it never installed")
        self.assertIn(kept[0], bpy.data.images, "an image in use was removed")
        # Through a save and the production load hook, in one restore tag: a scratch image this set held is removed,
        # while the person's image and an Object carrying the recorded name and its own token stay referenced.
        from angelo_agent import job_settings
        twin = list(record[:1]) + ["1" * 32] + list(record[2:])
        decoy[bake_maps_scratch.SCRATCH_MARK] = twin[1]
        held_image = steps.scratch_image((8, 8), [])
        held_name = held_image.name
        notes = dict(steps.new_notes(), images=[record, twin, bake_maps_scratch.scratch_record(held_image)])
        scene[steps.SCRATCH_REFS] = {record[1]: persons, twin[1]: decoy}
        steps.hold_scratch(scene, notes)
        scene[job_settings.TAG] = json.dumps({"job": "qa", "values": {}, "extras": {steps.NOTES_KEY: notes}})
        self.reopen("unproven.blend")
        refs = bpy.context.scene[steps.SCRATCH_REFS]
        self.assertNotIn(held_name, bpy.data.images, "the held scratch image was not removed on reopen")
        self.assertEqual((refs[record[1]].name, refs[twin[1]].name), ("RefsUnproven", record[0]))
        self.assertEqual((bpy.data.images["RefsUnproven"].users, bpy.data.objects[record[0]].users), (1, 1))

    def test_a_file_saved_mid_bake_removes_its_scratch_image_on_reopen_and_never_a_copy(self):
        # Saved mid-bake: one scratch image as it was, another that a handler copied and removed. Reopened in this
        # same process (new session UIDs), the load's restore removes the first through the scene's reference and
        # keeps the copy, which carries the second's token but is not it (review r12).
        # A third was copied and every use of it remapped to the copy (the scene's reference too) before its removal:
        # that copy takes the original name and survives as well. The production load hook
        # (job_ui._load_post) does the restore.
        from angelo_agent import job_settings
        steps, scene = bake_maps_steps, bpy.context.scene
        first, second, third = (steps.scratch_image((8, 8), []) for _ in range(3))
        notes = steps.new_notes()
        notes["images"] += [bake_maps_scratch.scratch_record(image) for image in (first, second, third)]
        steps.hold_scratch(scene, notes)
        copy, remapped = second.copy(), third.copy()
        first.name = "Original scratch renamed"
        third_name = third.name
        copy.name, copy.use_fake_user, first_name = "ReopenCopy", True, first.name
        third.name = "ReopenOriginal"
        remapped.name = third_name
        third.user_remap(remapped)
        self.assertEqual(scene[steps.SCRATCH_REFS][notes["images"][2][1]], remapped)
        bpy.data.images.remove(second)
        bpy.data.images.remove(third)
        scene[job_settings.TAG] = json.dumps({"job": "qa", "values": {}, "extras": {steps.NOTES_KEY: notes}})
        self.reopen("mid-bake.blend")
        self.assertNotIn(first_name, bpy.data.images, "the reopened file kept its scratch image")
        self.assertIn("ReopenCopy", bpy.data.images, "the copy was removed")
        self.assertIn(third_name, bpy.data.images, "the remapped namesake was removed")
        evidence = json.loads(bpy.context.scene[job_settings.RECOVERY_EVIDENCE])["qa"][0][steps.NOTES_KEY]
        self.assertEqual(evidence["images"], notes["images"][1:])
        # The remapped copy keeps the reference that is its only user, through another save (review r17).
        refs = bpy.context.scene.get(steps.SCRATCH_REFS)
        self.assertEqual(refs[notes["images"][2][1]].name, third_name)
        self.assertIsNone(refs.get(notes["images"][1][1]))
        self.reopen("mid-bake-again.blend")
        self.assertEqual(bpy.data.images[third_name].users, 1, "the remapped copy lost its only user")

    def test_a_token_recorded_twice_proves_nothing_while_the_rest_are_put_back(self):
        # One held image whose token two records name with different identities, and another valid one, in one
        # restore tag: reopened, the valid one is removed; the conflicted one, otherwise eligible, keeps its
        # reference (review r20: the conflict alone stops it).
        from angelo_agent import job_settings
        steps, scene = bake_maps_steps, bpy.context.scene
        conflicted, valid = steps.scratch_image((8, 8), []), steps.scratch_image((8, 8), [])
        first, other = bake_maps_scratch.scratch_record(conflicted), bake_maps_scratch.scratch_record(valid)
        names = (conflicted.name, valid.name)
        notes = dict(steps.new_notes(), images=[first, list(first[:2]) + [first[2] + 7, first[3]], other])
        scene[steps.SCRATCH_REFS] = {}
        steps.hold_scratch(scene, notes)
        scene[job_settings.TAG] = json.dumps({"job": "qa", "values": {}, "extras": {steps.NOTES_KEY: notes}})
        self.reopen("conflicted.blend")
        self.assertNotIn(names[1], bpy.data.images, "the valid scratch image was not put back")
        self.assertIn(names[0], bpy.data.images, "a conflicted record removed its image")
        self.assertEqual(bpy.context.scene[steps.SCRATCH_REFS][first[1]].name, names[0])

    def test_a_reopened_copy_that_took_the_name_while_its_original_stays_is_kept(self):
        # Saved mid-bake: the original renamed and kept (a fake user), a copy given the recorded name and the scene's
        # reference. Both carry the token, so which is the set's is unproven: reopened, nothing is removed and the
        # copy keeps its reference; likewise with the one record written twice for different identities (r19).
        from angelo_agent import job_settings
        steps, scene = bake_maps_steps, bpy.context.scene
        image = steps.scratch_image((8, 8), [])
        record = bake_maps_scratch.scratch_record(image)
        notes = dict(steps.new_notes(), images=[record, list(record[:2]) + [record[2] + 1, record[3]]])
        scene[steps.SCRATCH_REFS] = {}
        steps.hold_scratch(scene, notes)
        image.name, image.use_fake_user = "AmbiguousOriginal", True
        copy = image.copy()
        copy.name = record[0]
        scene[steps.SCRATCH_REFS][record[1]] = copy
        for variant, kept in (("one", notes["images"][:1]), ("twice", notes["images"])):
            scene[job_settings.TAG] = json.dumps({"job": "qa", "values": {}, "extras": {
                steps.NOTES_KEY: dict(notes, images=kept)}})
            self.reopen("ambiguous-%s.blend" % variant)
            scene = bpy.context.scene
            self.assertIn(record[0], bpy.data.images, "an ambiguous copy was removed (%s)" % variant)
            self.assertIn("AmbiguousOriginal", bpy.data.images)
            self.assertEqual(scene[steps.SCRATCH_REFS][record[1]].name, record[0], "the copy lost its reference")


class BakeDrainRemapCases(ModifierCase):
    """Held-input remaps that also close an instancing cycle while a guarded bake holds scene inputs."""
    group = "HELD_OUT"

    @staticmethod
    def _instancer(name, collection):
        ob = bpy.data.objects.new(name, None)
        ob.instance_type = 'COLLECTION'
        ob.instance_collection = collection
        return ob

    def _kit_showing(self, target_col, prefix):
        inner = bpy.data.collections.new(prefix + "Kit1")
        inner.objects.link(self._instancer(prefix + "Inst1", target_col))
        outer_kit = bpy.data.collections.new(prefix + "Kit0")
        outer_kit.objects.link(self._instancer(prefix + "Inst0", inner))
        return outer_kit

    def test_held_object_cycle_remap_during_guarded_bake_interrupts_bake_and_cuts_new_link(self):
        import warnings
        scene = bpy.context.scene
        target = fx.plane("BakeRemapObjectTarget")
        cycle_col = bpy.data.collections.new("BakeRemapObjectCycle")
        scene.collection.children.link(cycle_col)
        cycle_col.objects.link(target)
        home = bpy.data.collections.new("BakeRemapObjectHome")
        scene.collection.children.link(home)
        kit = self._kit_showing(cycle_col, "Obj")
        outer = self._instancer("BakeRemapObjectOuter", kit)
        home.objects.link(outer)

        mat = masked("BakeRemapObjectMat", 0.6)
        target.data.materials.append(mat)
        image = scratch("BakeRemapObjectDest", 0.5)
        pointed(mat, image)

        remapped, caught = [], []

        def on_depsgraph(_scene, graph):
            if graph.mode == 'RENDER' and not remapped:
                remapped.append(True)
                with warnings.catch_warnings(record=True) as w:
                    warnings.simplefilter("always")
                    target.user_remap(outer)
                caught.extend(str(item.message) for item in w if issubclass(item.category, RuntimeWarning))

        bpy.app.handlers.depsgraph_update_post.append(on_depsgraph)
        try:
            result = native_bake(target, [mat], image)
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(on_depsgraph)

        self.assertEqual(remapped, [True])
        self.assertEqual(result, {'CANCELLED'})
        self.assertTrue((values(image) == 0.5).all(), "interrupted bake wrote to destination image")
        self.assertIs(outer.instance_collection, kit)
        self.assertNotIn(outer, cycle_col.objects[:])
        self.assertIn(outer, home.objects[:])
        self.assertTrue(any("Removed object 'BakeRemapObjectOuter' from collection 'BakeRemapObjectCycle'" in m
                            for m in caught), caught)
        bpy.context.view_layer.update()

    def test_held_collection_cycle_remap_during_guarded_bake_interrupts_bake_and_keeps_users(self):
        import warnings
        scene = bpy.context.scene
        target = fx.plane("BakeRemapColTarget")
        cycle_col = bpy.data.collections.new("BakeRemapColCycle")
        scene.collection.children.link(cycle_col)
        old_col = bpy.data.collections.new("BakeRemapColOld")
        cycle_col.children.link(old_col)
        old_col.objects.link(target)
        kit = self._kit_showing(cycle_col, "Col")
        users_before = kit.users

        mat = masked("BakeRemapColMat", 0.6)
        target.data.materials.append(mat)
        image = scratch("BakeRemapColDest", 0.5)
        pointed(mat, image)

        remapped, caught = [], []

        def on_depsgraph(_scene, graph):
            if graph.mode == 'RENDER' and not remapped:
                remapped.append(True)
                with warnings.catch_warnings(record=True) as w:
                    warnings.simplefilter("always")
                    old_col.user_remap(kit)
                caught.extend(str(item.message) for item in w if issubclass(item.category, RuntimeWarning))

        bpy.app.handlers.depsgraph_update_post.append(on_depsgraph)
        try:
            result = native_bake(target, [mat], image)
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(on_depsgraph)

        self.assertEqual(remapped, [True])
        self.assertEqual(result, {'CANCELLED'})
        self.assertTrue((values(image) == 0.5).all(), "interrupted bake wrote to destination image")
        self.assertNotIn(kit, cycle_col.children[:])
        self.assertEqual(kit.users, users_before)
        self.assertTrue(any("Removed child collection 'ColKit0' of 'BakeRemapColCycle'" in m
                            for m in caught), caught)
        bpy.context.view_layer.update()


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else Path(os.environ["ANGELO_QA_DIR"]) / "bake-modifier-materials.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    bpy.context.preferences.filepaths.use_scripts_auto_execute = True   # The driver's Python runs (manifest).
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(DevCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(ReviewR8Cases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(HeldOutCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(BakeDrainRemapCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(ReopenCases)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    receipt.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": [str(test) for test, _trace in result.failures],
                                   "errors": [str(test) for test, _trace in result.errors],
                                   "numbers": RESULTS, "blender": bpy.app.version_string}, indent=2) + "\n")
    print("RECEIPT " + receipt.read_text())
    if not result.wasSuccessful():
        raise AssertionError("Modifier material node maps failed; see the receipt and process log")
