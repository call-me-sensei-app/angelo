# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake identity cases run by the GUI agent-start suite, with no model or provider."""

import os
from contextlib import contextmanager
from unittest.mock import patch

import bpy
import numpy

import bake_maps_fixtures as fx
import qa_hit
from qa_person import as_person
from angelo_agent import bake_maps_emit, bake_maps_held, job_outputs, job_ui, stale_binding, ui
from angelo_agent.blender_tools import BlenderExecutor
from angelo_agent.controller import Controller
from angelo_agent.files import FileWorkspace
from angelo_agent.job_store import TERMINAL
from angelo_agent.scene_queries import object_handle
from angelo_agent.tool_pump import ToolDispatchBudget


class QueueGate:
    """Hold the real manager's slot without a native scene writer, so admission can evaluate materials."""

    released = False

    def start(self):
        pass

    def poll(self):
        return None if self.released else {"progress": 0.0}

    def finish(self, _stopped):
        return "done", "", {}


@contextmanager
def controller_for(output, workspace):
    controller = Controller(output / "identity-chat")
    session = controller.state["id"]
    controller.set_document(ui.document_key())
    controller.files, controller.busy = FileWorkspace(workspace), True
    controller.state["options"]["approval"] = "ASK"
    ui._controllers[session] = controller
    try:
        yield controller
    finally:
        ui._controllers.pop(session, None)
        controller.busy = False
        controller.close()


def review(controller, name, target, node_maps, **settings):
    tool = "angelo_job_start"
    args = {"kind": "BAKE_MAPS", "output": "identity/" + name,
            "resolution": [64, 64], "samples": 1, **settings}
    if args.get("resolution") is None:
        args.pop("resolution", None)
    if node_maps:
        args["node_maps"] = node_maps
    if target is not None:
        args["target"] = object_handle(target)
    executor = BlenderExecutor(ui.main_window())
    replies = []
    controller.request_tool(name, tool, args, replies.append)
    controller.pump_tools(executor, controller.document, budget=ToolDispatchBudget(seconds=60))
    call = controller.pending.get(controller.state["id"] + "/" + name)
    assert call is not None and call.approval, replies
    return call, executor, replies


def approve(controller, call, replies):
    result = as_person(bpy.ops.angelo.approve, call_id=call.id, session_id=controller.state["id"])
    assert result == {'FINISHED'}, replies
    pending = controller.media_jobs.get(call.id)
    started = pending.started if pending is not None else replies[0]
    assert started.get("job") and started["status"] in {"queued", "running"}, started
    return job_ui.manager().record(started["job"])


def wait_for_job(controller, record, replies):
    while record["status"] not in TERMINAL or not replies:
        controller.pump_events()
        yield


def nested_material(name):
    """A numerical output exposed through two groups, and a varying closure that needs temporary group copies."""
    inner = bpy.data.node_groups.new(name + " Inner", "ShaderNodeTree")
    inner.interface.new_socket("Witness", in_out='OUTPUT', socket_type='NodeSocketFloat')
    inner.interface.new_socket("Surface", in_out='OUTPUT', socket_type='NodeSocketShader')
    output = inner.nodes.new("NodeGroupOutput")
    value = inner.nodes.new("ShaderNodeValue")
    value.outputs[0].default_value = 0.68
    bsdf = inner.nodes.new("ShaderNodeBsdfPrincipled")
    noise = inner.nodes.new("ShaderNodeTexNoise")
    inner.links.new(noise.outputs["Color"], bsdf.inputs["Base Color"])
    inner.links.new(value.outputs[0], output.inputs["Witness"])
    inner.links.new(bsdf.outputs[0], output.inputs["Surface"])
    outer = bpy.data.node_groups.new(name + " Outer", "ShaderNodeTree")
    socket = outer.interface.new_socket("Witness", in_out='OUTPUT', socket_type='NodeSocketFloat')
    outer.interface.new_socket("Surface", in_out='OUTPUT', socket_type='NodeSocketShader')
    nested = outer.nodes.new("ShaderNodeGroup")
    nested.node_tree = inner
    output = outer.nodes.new("NodeGroupOutput")
    outer.links.new(nested.outputs["Witness"], output.inputs["Witness"])
    outer.links.new(nested.outputs["Surface"], output.inputs["Surface"])
    tree = fx.Tree(name)
    node = tree.nodes.new("ShaderNodeGroup")
    node.name, node.node_tree = "Coating Layers", outer
    material = tree.surface(node.outputs["Surface"])
    return material, node, {"material": material.name, "node": node.name, "output": socket.identifier, "name": "Witness"}


def gate_queue():
    gate = QueueGate()
    job_ui.manager().submit("fixture", "queue gate", {"kind": "UV_LAYOUT", "minutes": 5}, gate)
    return gate


def rename_temporary_resources(target, material, renamed):
    """Establish actual same-name replacements while leaving the bake's resources usable."""
    def before_bake(obj):
        if obj != target or renamed:
            return
        nodes = material.node_tree.nodes
        group_node = next((node for node in nodes if node.type == 'GROUP'
                           and node.name.startswith("Angelo Bake ")), None)
        if group_node is None:
            return
        image, emit = nodes.active, next(node for node in nodes if node.type == 'EMISSION')
        for node in (image, emit):
            name = node.name
            node.name += " (renamed during bake)"
            replacement = nodes.new("ShaderNodeValue")
            replacement.name = name
            renamed[node.angelo_identifier] = replacement.angelo_identifier
        nodes.active, image.select = image, True
        group = group_node.node_tree
        name = group.name
        group.name += " (renamed during bake)"
        replacement = bpy.data.node_groups.new(name, "ShaderNodeTree")
        renamed["groups"] = group.session_uid, replacement.session_uid
        material.name = "Coating after launch"

    return before_bake


def linked_identity(controller, output, workspace, check):
    library = output / "coating-library.blend"
    stub = bpy.data.materials.new("Coating")
    bpy.data.libraries.write(str(library), {stub}, fake_user=True)
    bpy.data.materials.remove(stub)
    material, _node, request = nested_material("Coating")
    uid = material.session_uid
    target = fx.plane("Kiln panel")
    target.data.materials.append(material)
    gate = gate_queue()
    def handler(obj):
        if obj == target:
            material.name = "Coating after launch"
    bpy.app.handlers.object_bake_pre.append(handler)
    try:
        call, executor, replies = review(controller, "nested", target, [request], queue=True, mesh_maps=["MATERIAL_ID"])
        with bpy.data.libraries.load(str(library), link=True) as (_source, loaded):
            loaded.materials = [material.name]
        linked, = loaded.materials
        check("a_real_linked_material_shares_the_approved_name", linked.library is not None and linked.name == material.name)
        check("linked_namesake_preserves_controller_precondition",
              stale_binding.same(call.precondition, controller._precondition(call, executor)))
        material.name = "Coating at dispatch"
        check("renaming_the_assigned_material_preserves_controller_precondition",
              target.material_slots[0].material == material
              and stale_binding.same(call.precondition, controller._precondition(call, executor)))
        record = approve(controller, call, replies)
        check("approved_nested_map_queued", record["status"] == "queued")
        material.name = "Coating at bake start"
        gate.released = True
        yield from wait_for_job(controller, record, replies)
    finally:
        bpy.app.handlers.object_bake_pre.remove(handler)
    receipt = record["receipt"]
    assert record["status"] == "done", record
    files = {item["map"]: item["file"] for item in receipt["outputs"]}
    pixels = fx.read_file(workspace / "identity/nested" / files["Witness"])
    check("exposed_nested_output_baked_the_expected_value", abs(float(pixels[32, 32, 0]) - 0.68) <= 1 / 255)
    node_map, = receipt["node_maps"]
    palette, = receipt["material_ids"]
    check("receipts_follow_the_original_material_uid", node_map["material_uid"] == palette["material_uid"] == uid
          and node_map["material"] == palette["current_material"] == material.name
          and palette["material"] == "Coating at bake start")
    color = fx.read_file(workspace / "identity/nested" / files["MaterialID"])[32, 32, :3]
    check("the_receipt_color_matches_the_material_id_pixels",
          "#%02X%02X%02X" % tuple(round(float(value) * 255) for value in color) == palette["color"])
    check("bake_left_no_scratch_images_or_restore_references", no_scratch())

    # Renaming a material preserves its session binding. Editing the staged tree invalidates
    # its samples, but cleanup must still find the owned nodes and leave their namesakes alone.
    renamed = {}
    handler = rename_temporary_resources(target, material, renamed)
    bpy.app.handlers.object_bake_pre.append(handler)
    try:
        call, _executor, replies = review(controller, "nested-namesakes", target, [dict(request, material=material.name)])
        record = approve(controller, call, replies)
        yield from wait_for_job(controller, record, replies)
    finally:
        bpy.app.handlers.object_bake_pre.remove(handler)
    check("editing_the_staged_tree_refused_publication", record["status"] == "failed"
          and record["receipt"].get("error_code") == "STALE_REVISION"
          and not (workspace / "identity/nested-namesakes").exists())
    group, new_group = renamed.pop("groups", (None, None))
    group_ids = {each.session_uid for each in bpy.data.node_groups}
    node_ids = {each.angelo_identifier for each in material.node_tree.nodes}
    check("renamed_temporary_nodes_and_groups_removed_namesakes_kept", len(renamed) == 2
          and node_ids.isdisjoint(renamed) and set(renamed.values()) <= node_ids
          and group is not None and group not in group_ids and new_group in group_ids)
    check("stale_bake_left_no_scratch_images_or_restore_references", no_scratch())


def no_scratch(scene=None):
    from angelo_agent.bake_maps_scratch import SCRATCH_MARK, SCRATCH_REFS
    scene = scene if scene is not None else bpy.context.scene
    return (not any(image.get(SCRATCH_MARK) for image in bpy.data.images)
            and SCRATCH_REFS not in scene and bake_maps_held.REFERENCES not in scene
            and bake_maps_held.OWNERSHIP not in scene
            and all(bake_maps_held.OWNERSHIP not in material for material in bpy.data.materials))


def atlas_without_one_material(controller, workspace, check):
    material, _node, asked = nested_material("Atlas Engobe")
    left = fx.plane("Atlas Glazed", uvs=((0, 0), (0.5, 0), (0.5, 1), (0, 1)))
    right = fx.plane("Atlas Bare", uvs=((0.5, 0), (1, 0), (1, 1), (0.5, 1)), location=(3, 0, 0))
    left.data.materials.append(material)
    right.data.materials.append(bpy.data.materials.new("Atlas Unglazed Material"))
    call, _executor, replies = review(controller, "atlas", None, [asked], atlas=True,
                                      targets=[object_handle(left), object_handle(right)])
    record = approve(controller, call, replies)
    yield from wait_for_job(controller, record, replies)
    assert record["status"] == "done", record
    entry = next(item for item in record["receipt"]["outputs"] if item["map"] == "Witness")
    pixels = fx.read_file(workspace / "identity/atlas" / entry["file"])
    check("atlas_fills_zero_only_where_the_plan_did_not_read_the_node_material",
          abs(float(pixels[32, 16, 0]) - 0.68) <= 1 / 255 and float(pixels[32, 48, 0]) == 0.0)


def callback_refusals(controller, workspace, check):
    for edit in ("swap-group", "disable-output", "disconnect-emission", "switch-cycles-output",
                 "relink-packed-component", "lose-packed-material", "wire-source"):
        label = edit.replace("-", " ").title()
        material, node, asked = nested_material(label)
        target = fx.plane(label)
        target.data.materials.append(material)
        maps, settings = [asked], {}
        if edit in {"lose-packed-material", "relink-packed-component"}:
            source = fx.split_plane(label + " Source", ((0, 0), (0.5, 0), (0.5, 1), (0, 1)),
                                    ((0.5, 0), (1, 0), (1, 1), (0.5, 1)))
            source.location.z = 0.03
            other, second_node, extra = nested_material(label + " Second")
            source.data.materials.append(material)
            source.data.materials.append(other)
            maps.append(dict(extra, name="SecondWitness"))
            settings.update(sources=[object_handle(source)], extrusion=0.1, ray_distance=0.2)
        elif edit == "wire-source":
            curve = bpy.data.curves.new(label, 'CURVE')
            curve.dimensions, curve.bevel_depth = '3D', 0.02
            spline = curve.splines.new('POLY')
            spline.points.add(1)
            spline.points[0].co, spline.points[1].co = (-0.6, 0, 0.06, 1), (0.6, 0, 0.06, 1)
            strand = bpy.data.objects.new(label + " Strand", curve)
            bpy.context.scene.collection.objects.link(strand)
            curve.materials.append(material)
            remaining = fx.plane(label + " Backing", location=(0, 0, 0.03))
            other, _node, _asked = nested_material(label + " Backing")
            remaining.data.materials.append(other)
            settings.update(sources=[object_handle(strand), object_handle(remaining)], extrusion=0.12,
                            ray_distance=0.2)
        changes = []

        def mutate(obj):
            if obj != target or changes:
                return
            manager = job_ui.manager()
            run = manager.runners[manager.running].run
            choices = bake_maps_emit.node_outputs(run.step.emits, run.plan.mesh)
            if len(choices) != len(maps):
                return
            if edit == "swap-group":
                node.node_tree = node.node_tree.copy()
            elif edit == "disable-output":
                socket = next(output for output in node.outputs if output.identifier == asked["output"])
                socket.enabled = False
            elif edit == "disconnect-emission":
                tree = material.node_tree
                emission = tree.get_output_node('CYCLES').inputs["Surface"].links[0].from_node
                tree.links.remove(emission.inputs["Color"].links[0])
            elif edit == "switch-cycles-output":
                alternative = next(output for output in material.node_tree.nodes
                                   if output.type == 'OUTPUT_MATERIAL' and output.target == 'ALL')
                alternative.target, alternative.is_active_output = 'CYCLES', True
            elif edit == "relink-packed-component":
                tree = other.node_tree
                link = next(link for link in tree.links
                            if link.from_node == second_node and link.to_node.bl_idname == "ShaderNodeCombineColor")
                socket = link.to_socket
                tree.links.remove(link)
                substitute = tree.nodes.new("ShaderNodeValue")
                tree.links.new(substitute.outputs[0], socket)
            elif edit == "lose-packed-material":
                for face in source.data.polygons:
                    face.material_index = 1
                source.data.update()
            elif edit == "wire-source":
                curve.bevel_depth = 0.0
            changes.append(True)

        bpy.app.handlers.object_bake_pre.append(mutate)
        try:
            call, _executor, replies = review(controller, edit, target, maps, **settings)
            record = approve(controller, call, replies)
            yield from wait_for_job(controller, record, replies)
        finally:
            bpy.app.handlers.object_bake_pre.remove(mutate)
        receipt = record["receipt"]
        check(edit + "_returned_a_failed_job_with_scene_effects", changes and record["status"] == "failed"
              and replies[0].get("job") == record["id"] and replies[0].get("scene_changed") is True
              and receipt.get("scene_changed") is True)
        if edit in {"lose-packed-material", "wire-source"}:
            check(edit + "_invalidated_the_sampled_inputs", receipt.get("error_code") == "STALE_REVISION")
        else:
            check(edit + "_kept_admitted_display_facts", record["detail"]["node_maps"][0]["output"] == "Witness"
                  and receipt.get("error_code") == "STALE_REVISION")
        check(edit + "_cleaned_up_without_publishing", no_scratch() and not (workspace / "identity" / edit).exists())


def ordinary_callback_bakes(controller, workspace, check):
    """Source edits invalidate an admitted set even in non-Emit steps."""
    from angelo_agent.bake_maps_lifecycle import SAMPLED_INPUTS_CHANGED
    from angelo_agent.bake_maps_steps import LIGHTS

    color = (0.2, 0.45, 0.65)
    for kind, bake_type, settings in (
        ("normal", "NORMAL", {}),
        ("lighting", LIGHTS, {"light_maps": [{"map": "DIFFUSE", "passes": ["COLOR"]}]}),
    ):
        target = fx.plane(kind + " receiver")
        source = fx.plane(kind + " source", location=(0, 0, 0.03))
        tree = fx.Tree(kind + " flat")
        flat = tree.surface(fx.principled(tree, **{"Base Color": (*color, 1.0)}))
        replacement = flat.copy()
        source.data.materials.append(flat)
        target.data.materials.append(flat)
        pass_types = []

        def swap(obj):
            if obj != target:
                return
            manager = job_ui.manager()
            run = manager.runners[manager.running].run
            if run.step.bake_type == bake_type:
                pass_types.append(run.step.bake_type)
                source.material_slots[0].material = replacement

        bpy.app.handlers.object_bake_pre.append(swap)
        try:
            call, _executor, replies = review(controller, kind, target, [], format="OPEN_EXR",
                                              sources=[object_handle(source)], extrusion=0.1, ray_distance=0.2,
                                              **settings)
            record = approve(controller, call, replies)
            yield from wait_for_job(controller, record, replies)
        finally:
            bpy.app.handlers.object_bake_pre.remove(swap)
        check(kind + "_refuses_the_source_edit", source.material_slots[0].material == replacement
              and pass_types == [bake_type] and record["status"] == "failed" and no_scratch()
              and record["reason"] == SAMPLED_INPUTS_CHANGED
              and not (workspace / "identity" / kind).exists())


def sampled_inputs_change_between_steps(controller, workspace, check):
    from angelo_agent.bake_maps_lifecycle import SAMPLED_INPUTS_CHANGED
    from angelo_agent.job_bake_maps import TextureSetRunner
    from bake_guard_fixtures import grid

    colors = ((0.15, 0.3, 0.6), (0.7, 0.4, 0.2))
    for label in ("face-reassignment", "shader-value-edit", "cycles-setting-edit"):
        surfaces = []
        for index, (color, roughness) in enumerate(zip(colors, (0.2, 0.8))):
            tree = fx.Tree(f"{label} surface {index}")
            surfaces.append(tree.surface(fx.principled(tree, **{"Base Color": (*color, 1), "Roughness": roughness})))
        target = grid(label + " receiver", 2, surfaces)
        next_bake, changed = TextureSetRunner._next, False
        scene = ui.main_window().scene
        seed = scene.cycles.seed

        def hold_between_steps(runner):
            if runner.plans[0].target == target and runner.done == 1 and not changed:
                return
            return next_bake(runner)

        try:
            with patch.dict(os.environ, {"ANGELO_BAKE_DISABLE_AOV": "1"}), patch.object(
                    TextureSetRunner, "_next", hold_between_steps):
                call, _executor, replies = review(controller, label, target, [], format="OPEN_EXR")
                record = approve(controller, call, replies)
                for _ in wait_for_job(controller, record, replies):
                    runner = job_ui.manager().runners.get(record["id"])
                    if runner is not None and runner.done == 1 and runner.run is None and not changed:
                        _tile, sampled = runner.sums[0]["BASE_COLOR"][0]
                        check(label + "_first_map_sampled_both_surfaces",
                              numpy.allclose(sampled[(16, 48), 32, :3], colors, atol=0.02))
                        if label == "face-reassignment":
                            target.data.polygons[0].material_index = 1
                            target.data.update()
                            assert {face.material_index for face in target.data.polygons} == {0, 1}
                        elif label == "shader-value-edit":
                            tree = surfaces[0].node_tree
                            shader = next(node for node in tree.nodes if node.type == 'BSDF_PRINCIPLED')
                            shader.inputs["Roughness"].default_value = 0.65
                            tree.update_tag()
                        else:
                            scene.cycles.seed = seed + 1
                        changed = True
                    yield
        finally:
            scene.cycles.seed = seed
        check(label + "_refused_set_publication", changed and record["status"] == "failed"
              and record["reason"] == SAMPLED_INPUTS_CHANGED
              and record["receipt"].get("error_code") == "STALE_REVISION"
              and not (workspace / "identity" / label).exists() and no_scratch())

    label = "source-pixels-before-publication"
    target = fx.plane(label)
    image = bpy.data.images.new(label, 8, 8)
    tree = fx.Tree(label)
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    target.data.materials.append(tree.surface(fx.principled(tree, **{"Base Color": texture.outputs["Color"]})))
    publish, edited = TextureSetRunner._publish_set, []

    def paint_before_publication(runner):
        if runner.plans[0].target == target:
            assert runner.done == runner.total and runner.writer.results
            pixels = numpy.full(len(image.pixels), 0.5, numpy.float32)
            image.pixels.foreach_set(pixels)
            edited.append(True)
        return publish(runner)

    with patch.object(TextureSetRunner, "_publish_set", paint_before_publication):
        call, _executor, replies = review(controller, label, target, [], format="OPEN_EXR")
        record = approve(controller, call, replies)
        yield from wait_for_job(controller, record, replies)
    check(label + "_refused_publication", edited == [True] and record["status"] == "failed"
          and record["reason"] == SAMPLED_INPUTS_CHANGED and abs(image.pixels[0] - 0.5) <= 1 / 255
          and not (workspace / "identity" / label).exists() and no_scratch())


def switch_scene_between_steps(controller, workspace, check):
    from angelo_agent import job_settings
    window = ui.main_window()
    scene = window.scene
    target = fx.plane("Panel in two scenes")
    material, _node, asked = nested_material("Panel coating")
    target.data.materials.append(material)
    other = bpy.data.scenes.new("Second bake fixture scene")
    other.collection.objects.link(target)
    other.view_layers[0].objects.active = target
    launches, switches = [], []

    def started(obj):
        if obj == target:
            launches.append(window.scene.name)

    def completed(obj):
        if obj == target and not switches:
            window.scene = other
            switches.append(window.scene == other)

    bpy.app.handlers.object_bake_pre.append(started)
    bpy.app.handlers.object_bake_complete.append(completed)
    try:
        call, _executor, replies = review(controller, "switch-scene", target, [asked], mesh_maps=["MATERIAL_ID"])
        record = approve(controller, call, replies)
        yield from wait_for_job(controller, record, replies)
        check("another_scene_with_the_same_target_cannot_start_step_two", switches == [True]
              and launches == [scene.name] and record["status"] == "failed"
              and record["receipt"].get("error_code") == "STALE_CONTEXT"
              and not (workspace / "identity/switch-scene").exists())
        check("scene_switch_cleans_the_admitted_scene", no_scratch(scene) and no_scratch(other)
              and all(job_settings.TAG not in item for item in (scene, other)))
    finally:
        bpy.app.handlers.object_bake_pre.remove(started)
        bpy.app.handlers.object_bake_complete.remove(completed)
        window.scene = scene
        bpy.data.scenes.remove(other)


def stale_queue(controller, workspace, check):
    for change in ("delete", "undo"):
        material, _node, asked = nested_material("Queue " + change)
        target = fx.plane("Queue " + change)
        target.data.materials.append(material)
        if change == "undo":
            assert bpy.ops.ed.undo_push(message="Bake fixture baseline") == {'FINISHED'}
        gate = gate_queue()
        call, _executor, replies = review(controller, change, target, [asked], queue=True)
        record = approve(controller, call, replies)
        assert record["status"] == "queued", record
        if change == "delete":
            bpy.data.materials.remove(material)
        else:
            generation = job_ui.undo_generation()
            target["fixture edit"] = True
            assert bpy.ops.ed.undo_push(message="Bake fixture edit") == {'FINISHED'}
            assert bpy.ops.ed.undo() == {'FINISHED'} and job_ui.undo_generation() > generation
        gate.released = True
        with patch.object(job_outputs.Staging, "create", side_effect=AssertionError("a stale bake opened staging")) as create:
            job_ui.manager().poll()
            assert record["status"] in TERMINAL, record
        yield from wait_for_job(controller, record, replies)
        receipt = record["receipt"]
        check(change + "_before_start_refused_without_staging", not create.called and record["status"] == "failed"
              and receipt.get("scene_changed") is False
              and receipt.get("error_code") == ("STALE_CONTEXT" if change == "undo" else "STALE_REVISION")
              and no_scratch() and not (workspace / "identity" / change).exists())


def _simulate_click(win, x, y):
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=x, y=y)
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=x, y=y)


def _outliner_rename(win, outliner, mode, target_id, new_name):
    space = outliner.spaces.active
    region = next(r for r in outliner.regions if r.type == "WINDOW")
    saved_mode, saved_filter = space.display_mode, space.filter_text
    seen = []
    try:
        space.display_mode = mode
        space.filter_text = target_id.name
        with bpy.context.temp_override(window=win, area=outliner, region=region):
            bpy.ops.outliner.select_all(action="DESELECT")
        outliner.tag_redraw()
        yield
        yield
        row_h = 20.0 * bpy.context.preferences.system.ui_scale
        # Points in the Outliner's own region pixels, mapped to the window through qa_hit (Blender's own region:
        # RAW, never mirrored), never by hand.
        across = (min(120, max(40, region.width // 4)), region.width // 2, max(60, region.width - 200))
        for x in across:
            for row in range(0, 8):
                _rx, ry = region.view2d.view_to_region(0.0, -(row + 0.5) * row_h, clip=False)
                y = int(round(ry))
                if y <= 0 or y >= region.height:
                    continue
                cx, cy = qa_hit.ipoint(qa_hit.RAW, region, (x, y, 0, 0))
                _simulate_click(win, cx, cy)
                yield
                with bpy.context.temp_override(window=win, area=outliner, region=region):
                    selected = list(bpy.context.selected_ids)
                if selected:
                    seen.append((cx, cy, [item.name for item in selected]))
                if target_id in selected:
                    with bpy.context.temp_override(window=win, area=outliner, region=region):
                        result = bpy.ops.outliner.item_rename("INVOKE_DEFAULT", use_active=True)
                    assert result == {"FINISHED"}, result
                    outliner.tag_redraw()
                    yield
                    yield
                    for ch in new_name:
                        win.event_simulate(type="NONE", value="PRESS", unicode=ch, x=cx, y=cy)
                    win.event_simulate(type="RET", value="PRESS", x=cx, y=cy)
                    win.event_simulate(type="RET", value="RELEASE", x=cx, y=cy)
                    yield
                    yield
                    return
        with bpy.context.temp_override(window=win, area=outliner, region=region):
            bpy.ops.outliner.select_all(action="SELECT")
            all_sel = [item.name for item in bpy.context.selected_ids]
        v2d_top = region.view2d.region_to_view(0, region.height)
        v2d_bot = region.view2d.region_to_view(0, 0)
        raise AssertionError(
            "Outliner row not found for %s in %s (region=%s, v2d=%s..%s, seen=%s, all_sel=%s)"
            % (target_id.name, mode, (region.x, region.y, region.width, region.height), v2d_top, v2d_bot, seen, all_sel))
    finally:
        space.filter_text = saved_filter
        space.display_mode = saved_mode
        outliner.tag_redraw()


def _batch_rename_collection(win, old_name, new_name):
    area = next((a for a in win.screen.areas if a.type == "VIEW_3D"), win.screen.areas[0])
    region = next(r for r in area.regions if r.type == "WINDOW")
    action = {
        "name": "", "type": "REPLACE", "set_name": "", "set_method": "SUFFIX",
        "strip_chars": set(), "strip_part": set(), "replace_src": old_name, "replace_dst": new_name,
        "replace_match_case": True, "use_replace_regex_src": False, "use_replace_regex_dst": False,
        "case_method": "UPPER", "op_add": False, "op_remove": False,
    }
    with bpy.context.temp_override(window=win, area=area, region=region):
        result = bpy.ops.wm.batch_rename("INVOKE_DEFAULT", data_type="COLLECTION", data_source="ALL",
                                           actions=[action])
    assert result == {"RUNNING_MODAL"}, result
    yield
    yield
    vx, vy = region.x + region.width // 2, region.y + region.height // 2
    win.event_simulate(type="RET", value="PRESS", x=vx, y=vy)
    win.event_simulate(type="RET", value="RELEASE", x=vx, y=vy)
    yield
    yield


def outliner_cosmetic_renames(controller, workspace, check):
    """Outliner renames of a held material and image, and confirming an unchanged name (F2 + Enter)
    on a held collection, still publish during Bake Maps, while actually renaming the containing
    collection refuses with STALE_REVISION."""
    from angelo_agent.bake_maps_lifecycle import SAMPLED_INPUTS_CHANGED
    from angelo_agent.job_bake_maps import TextureSetRunner

    win = ui.main_window()
    scene = win.scene
    host = bpy.data.collections.new("OutlinerHostCol")
    scene.collection.children.link(host)
    target = fx.plane("Outliner Target")
    scene.collection.objects.unlink(target)
    host.objects.link(target)
    image = bpy.data.images.new("OutlinerTexImg", 8, 8)
    tree = fx.Tree("OutlinerCoatMat")
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    noise = tree.nodes.new("ShaderNodeTexNoise")
    material = tree.surface(fx.principled(tree, **{"Base Color": tex.outputs["Color"],
                                                   "Roughness": noise.outputs["Fac"]}))
    target.data.materials.append(material)

    next_bake = TextureSetRunner._next

    def run_outliner_step(label, actions):
        renamed = False

        def hold_between_steps(runner):
            if runner.plans[0].target == target and runner.done == 1 and not renamed:
                return
            return next_bake(runner)

        with patch.dict(os.environ, {"ANGELO_BAKE_DISABLE_AOV": "1"}), patch.object(
                TextureSetRunner, "_next", hold_between_steps):
            call, _executor, replies = review(controller, label, target, [], format="OPEN_EXR")
            record = approve(controller, call, replies)
            for _ in wait_for_job(controller, record, replies):
                runner = job_ui.manager().runners.get(record["id"])
                if runner is not None and runner.done == 1 and runner.run is None and not renamed:
                    from angelo_agent import card_host, connect_hero, intro
                    if card_host._active is not None:
                        card_host.close("fixture")
                    if intro._open:
                        intro._close(bpy.context, None)
                    connect_hero._dismissed = True
                    connect_hero.fade_out()
                    outliner = next((a for a in win.screen.areas if a.type == "OUTLINER"), None)
                    changed_area = outliner is None
                    saved_type = None
                    if changed_area:
                        outliner = next((a for a in win.screen.areas if a.type == "VIEW_3D"), win.screen.areas[0])
                        saved_type = outliner.type
                        outliner.type = "OUTLINER"
                        yield
                        yield
                    try:
                        for mode, target_id, new_name in actions:
                            yield from _outliner_rename(win, outliner, mode, target_id, new_name)
                    finally:
                        if changed_area:
                            outliner.type = saved_type
                            yield
                    renamed = True
                yield
        return renamed, record

    try:
        renamed, record = yield from run_outliner_step(
            "outliner-cosmetic",
            (("LIBRARIES", material, "OutlinerCoatRenamed"),
             ("LIBRARIES", image, "OutlinerTexRenamed")),
        )
        check("outliner_cosmetic_renames_applied",
              renamed and material.name == "OutlinerCoatRenamed" and image.name == "OutlinerTexRenamed")
        check("outliner_cosmetic_renames_still_publish",
              record["status"] == "done" and (workspace / "identity/outliner-cosmetic").is_dir() and no_scratch())

        unchanged_confirmed, unchanged_record = yield from run_outliner_step(
            "outliner-collection-unchanged",
            (("VIEW_LAYER", host, ""),),
        )
        check("outliner_unchanged_collection_confirm_still_publishes",
              unchanged_confirmed and host.name == "OutlinerHostCol"
              and unchanged_record["status"] == "done"
              and (workspace / "identity/outliner-collection-unchanged").is_dir() and no_scratch())

        col_renamed, col_record = yield from run_outliner_step(
            "outliner-collection-rename",
            (("VIEW_LAYER", host, "OutlinerHostRenamed"),),
        )
        check("outliner_collection_rename_refuses",
              col_renamed and host.name == "OutlinerHostRenamed" and col_record["status"] == "failed"
              and col_record["reason"] == SAMPLED_INPUTS_CHANGED
              and col_record["receipt"].get("error_code") == "STALE_REVISION"
              and not (workspace / "identity/outliner-collection-rename").exists() and no_scratch())
    finally:
        if target.name in bpy.data.objects:
            mesh = target.data
            bpy.data.objects.remove(target, do_unlink=True)
            if mesh.name in bpy.data.meshes:
                bpy.data.meshes.remove(mesh, do_unlink=True)
        if material.name in bpy.data.materials:
            bpy.data.materials.remove(material, do_unlink=True)
        if image.name in bpy.data.images:
            bpy.data.images.remove(image, do_unlink=True)
        if host.name in bpy.data.collections:
            bpy.data.collections.remove(host, do_unlink=True)


def collection_name_order_batch_rename(controller, workspace, check):
    """Collection renames via Batch Rename between passes refuse with STALE_REVISION (both a
    cosmetic containing collection rename and Collection Info Separate Children A->Z)."""
    from angelo_agent.bake_maps_lifecycle import SAMPLED_INPUTS_CHANGED
    from angelo_agent.job_bake_maps import TextureSetRunner

    win = ui.main_window()
    scene = win.scene
    host = bpy.data.collections.new("ColOrderHost")
    parent = bpy.data.collections.new("ColOrderParent")
    col_a = bpy.data.collections.new("ColOrder_A")
    col_b = bpy.data.collections.new("ColOrder_B")
    scene.collection.children.link(host)
    scene.collection.children.link(parent)
    parent.children.link(col_a)
    parent.children.link(col_b)

    target = fx.plane("ColOrder Target")
    scene.collection.objects.unlink(target)
    host.objects.link(target)
    target_tree = fx.Tree("ColOrder Target Mat")
    target_mat = target_tree.surface(fx.principled(target_tree))
    target.data.materials.append(target_mat)

    mat_a_tree = fx.Tree("ColOrder Mat A")
    noise_a = mat_a_tree.nodes.new("ShaderNodeTexNoise")
    mat_a = mat_a_tree.surface(fx.principled(
        mat_a_tree, **{"Base Color": (0.85, 0.15, 0.15, 1.0), "Roughness": noise_a.outputs["Fac"]}))
    mat_b_tree = fx.Tree("ColOrder Mat B")
    noise_b = mat_b_tree.nodes.new("ShaderNodeTexNoise")
    mat_b = mat_b_tree.surface(fx.principled(
        mat_b_tree, **{"Base Color": (0.15, 0.25, 0.85, 1.0), "Roughness": noise_b.outputs["Fac"]}))
    child_obj_a = fx.plane("ColOrder Piece A", location=(0, 0, 0.03))
    mesh_b = bpy.data.meshes.new("ColOrder Piece B")
    mesh_b.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2), (0, 2, 3)])
    mesh_b.uv_layers.new(name="UVMap")
    child_obj_b = bpy.data.objects.new("ColOrder Piece B", mesh_b)
    child_obj_b.location = (0, 0, 0.08)
    scene.collection.objects.unlink(child_obj_a)
    col_a.objects.link(child_obj_a)
    col_b.objects.link(child_obj_b)
    child_obj_a.data.materials.append(mat_a)
    child_obj_b.data.materials.append(mat_b)

    src_mesh = bpy.data.meshes.new("ColOrder Source Mesh")
    src_mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    src_mesh.materials.append(mat_a)
    source = bpy.data.objects.new("ColOrder Source", src_mesh)
    host.objects.link(source)

    gn_tree = bpy.data.node_groups.new("ColOrder GN", "GeometryNodeTree")
    gn_tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    gn_tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gin = gn_tree.nodes.new("NodeGroupInput")
    gout = gn_tree.nodes.new("NodeGroupOutput")
    cinfo = gn_tree.nodes.new("GeometryNodeCollectionInfo")
    cinfo.inputs["Collection"].default_value = parent
    cinfo.inputs["Separate Children"].default_value = True
    inst = gn_tree.nodes.new("GeometryNodeInstanceOnPoints")
    inst.inputs["Pick Instance"].default_value = True
    inst.inputs["Instance Index"].default_value = 0
    realize = gn_tree.nodes.new("GeometryNodeRealizeInstances")
    gn_tree.links.new(gin.outputs["Geometry"], inst.inputs["Points"])
    gn_tree.links.new(cinfo.outputs["Instances"], inst.inputs["Instance"])
    gn_tree.links.new(inst.outputs["Instances"], realize.inputs["Geometry"])
    gn_tree.links.new(realize.outputs["Geometry"], gout.inputs["Geometry"])
    mod = source.modifiers.new("ColOrder Nodes", "NODES")
    mod.node_group = gn_tree

    def evaluated_source_signature(*, force_reexec=False):
        if force_reexec:
            source.update_tag()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = source.evaluated_get(depsgraph)
        eval_mesh = eval_obj.to_mesh()
        try:
            mat = (eval_mesh.materials[eval_mesh.polygons[0].material_index]
                   if eval_mesh.polygons and eval_mesh.materials else None)
            z = round(eval_mesh.vertices[0].co.z, 3) if eval_mesh.vertices else None
            return (mat.name if mat else None, len(eval_mesh.polygons), z)
        finally:
            eval_obj.to_mesh_clear()

    next_bake = TextureSetRunner._next
    try:
        for case, check_name, renamed_col, old_name, new_name, expected_after in (
            ("collection-batch-cosmetic", "cosmetic_collection_batch_rename_refuses",
             host, "ColOrderHost", "ColOrderHostRenamed", ("ColOrder Mat A", 1, 0.03)),
            ("collection-batch-order", "name_ordered_collection_batch_rename_refuses",
             col_a, "ColOrder_A", "ColOrder_Z", ("ColOrder Mat B", 2, 0.08)),
        ):
            sig_before = evaluated_source_signature()
            changed = False

            def hold_between_steps(runner):
                if runner.plans[0].target == target and runner.done == 1 and not changed:
                    return
                return next_bake(runner)

            with patch.dict(os.environ, {"ANGELO_BAKE_DISABLE_AOV": "1"}), patch.object(
                    TextureSetRunner, "_next", hold_between_steps):
                call, _executor, replies = review(
                    controller, case, target, [], format="OPEN_EXR",
                    sources=[object_handle(source)], extrusion=0.2, ray_distance=0.4)
                record = approve(controller, call, replies)
                for _ in wait_for_job(controller, record, replies):
                    runner = job_ui.manager().runners.get(record["id"])
                    if runner is not None and runner.done == 1 and runner.run is None and not changed:
                        yield from _batch_rename_collection(win, old_name, new_name)
                        changed = True
                    yield
            sig_after = evaluated_source_signature(force_reexec=True)
            check(check_name,
                  sig_before == ("ColOrder Mat A", 1, 0.03) and sig_after == expected_after
                  and changed and renamed_col.name == new_name and record["status"] == "failed"
                  and record["reason"] == SAMPLED_INPUTS_CHANGED
                  and record["receipt"].get("error_code") == "STALE_REVISION"
                  and not (workspace / "identity" / case).exists() and no_scratch())
    finally:
        for obj in (source, child_obj_a, child_obj_b, target):
            if obj.name in bpy.data.objects:
                mesh = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                if mesh.name in bpy.data.meshes:
                    bpy.data.meshes.remove(mesh, do_unlink=True)
        if gn_tree.name in bpy.data.node_groups:
            bpy.data.node_groups.remove(gn_tree, do_unlink=True)
        for mat in (target_mat, mat_a, mat_b):
            if mat.name in bpy.data.materials:
                bpy.data.materials.remove(mat, do_unlink=True)
        for col in (col_a, col_b, parent, host):
            if col.name in bpy.data.collections:
                bpy.data.collections.remove(col, do_unlink=True)


def run_cases(output, workspace, check, measured):
    from bake_guard_fixtures import measure_guards
    from bake_launch_fixtures import (
        context_removed, delete_sampled_image, destination_guard, destination_roles, destructive_edits_after_evaluation,
        drain_before_lifetime_edit, failed_load_rolls_back, lighting_destinations,
    )

    from bake_copy_scope_fixtures import (
        clipboard_copies_restore_staging, copy_restore_without_window_or_scene,
        delete_source_after_single_bake_commit, escape_then_copy_and_queued_cleanup,
        flat_target_invoked_custom_cage_rename, refused_restore_with_later_stock_bake,
        selected_node_dependencies, stock_bake_keeps_blenders_behaviour,
        texture_runner_guards_staging,
    )

    with controller_for(output, workspace) as controller:
        yield from clipboard_copies_restore_staging(controller, workspace, check)
        yield from copy_restore_without_window_or_scene(controller, workspace, check)
        yield from texture_runner_guards_staging(controller, workspace, check)
        yield from delete_source_after_single_bake_commit(controller, workspace, check)
        yield from selected_node_dependencies(controller, workspace, check)
        yield from refused_restore_with_later_stock_bake(controller, workspace, check)
        yield from escape_then_copy_and_queued_cleanup(controller, workspace, check)
        yield from linked_identity(controller, output, workspace, check)
        yield from outliner_cosmetic_renames(controller, workspace, check)
        yield from collection_name_order_batch_rename(controller, workspace, check)
        yield from atlas_without_one_material(controller, workspace, check)
        yield from callback_refusals(controller, workspace, check)
        yield from ordinary_callback_bakes(controller, workspace, check)
        yield from sampled_inputs_change_between_steps(controller, workspace, check)
        yield from switch_scene_between_steps(controller, workspace, check)
        yield from context_removed(controller, workspace, check)
        yield from destination_guard(controller, workspace, check)
        yield from delete_sampled_image(controller, workspace, check)
        yield from lighting_destinations(controller, workspace, check)
        yield from destination_roles(controller, workspace, check)
        yield from destructive_edits_after_evaluation(controller, workspace, check, measured)
        yield from measure_guards(controller, workspace, check, measured, review, approve, wait_for_job)
        yield from stale_queue(controller, workspace, check)
        yield from drain_before_lifetime_edit(controller, workspace, check, measured)
        yield from failed_load_rolls_back(controller, workspace, check)
    # The stock bake runs after the chat cases; it does not use the chat. In r16a, run first, the Controller this
    # fixture builds next found its first call cancelled ("Blender chat disconnected"); the cause is not yet known.
    yield from stock_bake_keeps_blenders_behaviour(check)
    yield from flat_target_invoked_custom_cage_rename(check)
