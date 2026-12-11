# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native object.bake launch guards, driven through the Bake Maps agent-start GUI suite."""

from threading import Event, get_ident
from time import perf_counter

import bpy
import numpy

import bake_maps_fixtures as fx
from bake_identity_fixtures import approve, gate_queue, nested_material, no_scratch, review, wait_for_job
from angelo_agent import bake_maps_held, bake_maps_lifecycle, job_animated_settings, job_settings, job_ui, ui
from angelo_agent.job_runners import native
from angelo_agent.bake_maps_steps import LIGHTS
from angelo_agent.scene_queries import object_handle


DIFFUSE = (0.2, 0.4, 0.6)
EMISSION = (0.6, 0.3, 0.1)
SENTINEL = 0.25


def material(name):
    tree = fx.Tree(name)
    return tree.surface(fx.principled(tree, **{"Base Color": (*DIFFUSE, 1), "Specular IOR Level": 0.0,
                                             "Emission Color": (*EMISSION, 1), "Emission Strength": 1}))


def filled(image, value=SENTINEL):
    image.pixels.foreach_set(numpy.full(len(image.pixels), value, numpy.float32))
    image.update()
    return image


def unaltered(image, value=SENTINEL):
    pixels = numpy.empty(len(image.pixels), numpy.float32)
    image.pixels.foreach_get(pixels)
    return numpy.all(pixels == value)


def context_removed(controller, workspace, check):
    window = ui.main_window()
    scene, original_layer = window.scene, window.view_layer
    target = fx.plane("Bake context receiver")
    target.data.materials.append(material("Bake context surface"))
    for change in ("layer", "source"):
        label = "removed-" + change
        if change == "layer":
            layer = scene.view_layers.new("Bake context layer")
            window.view_layer = layer
            layer_name, layer_lifetime = layer.name, layer.angelo_lifetime
            extras = {"mesh_maps": ["OBJECT_NORMAL"]}
        else:
            source = fx.plane("Bake context source", location=(0, 0, 0.03))
            source.data.materials.append(target.data.materials[0])
            extras = {"sources": [object_handle(source)], "extrusion": 0.1, "ray_distance": 0.2}
        callback_ran, worker_ended = [], []

        def remove(obj):
            if obj != target:
                return
            if change == "layer":
                scene.view_layers.remove(layer)
                replacement = scene.view_layers.new(layer_name)
                callback_ran.append(replacement.angelo_lifetime != layer_lifetime)
            else:
                source_uid, source_name = source.session_uid, source.name
                bpy.data.objects.remove(source)
                replacement = fx.plane(source_name, location=(0, 0, 0.03))
                callback_ran.append(replacement.session_uid != source_uid)

        def ended(obj):
            if obj == target:
                worker_ended.append(True)

        bpy.app.handlers.object_bake_pre.append(remove)
        bpy.app.handlers.object_bake_complete.append(ended)
        bpy.app.handlers.object_bake_cancel.append(ended)
        try:
            gate = gate_queue()   # The first native invoke may refuse before an operator job exists.
            call, _executor, replies = review(controller, label, target, [], queue=True, **extras)
            record = approve(controller, call, replies)
            gate.released = True
            yield from wait_for_job(controller, record, replies)
        finally:
            bpy.app.handlers.object_bake_pre.remove(remove)
            bpy.app.handlers.object_bake_complete.remove(ended)
            bpy.app.handlers.object_bake_cancel.remove(ended)
            window.view_layer = original_layer
            if change == "layer" and (new_layer := scene.view_layers.get(layer_name)) is not None:
                scene.view_layers.remove(new_layer)
        check(label + "_refused_before_native_worker", callback_ran == [True] and not worker_ended
              and record["status"] == "failed" and record["receipt"].get("error_code") == "STALE_CONTEXT")
        check(label + "_releases_scene_and_material_tokens", no_scratch(scene) and job_settings.TAG not in scene
              and not (workspace / "identity" / label).exists())


def destination_guard(controller, workspace, check):
    target = fx.plane("Normal guarded receiver")
    surface = material("Normal guarded surface")
    target.data.materials.append(surface)
    foreign = filled(bpy.data.images.new("Normal active image", 64, 64, float_buffer=True))
    edits = []

    def redirect(obj):
        if obj == target:
            surface.node_tree.nodes.active.image = foreign
            edits.append(True)

    bpy.app.handlers.object_bake_pre.append(redirect)
    try:
        call, _executor, replies = review(controller, "normal-foreign-image", target, [], mesh_maps=["OBJECT_NORMAL"])
        record = approve(controller, call, replies)
        yield from wait_for_job(controller, record, replies)
    finally:
        bpy.app.handlers.object_bake_pre.remove(redirect)
    check("invoked_destination_only_refusal_keeps_active_pixels", edits == [True] and record["status"] == "failed"
          and unaltered(foreign) and any("does not bake into the bake's image" in report["text"]
                                        for report in record["receipt"].get("reports", [])))
    check("invoked_destination_only_refusal_releases_ownership", no_scratch()
          and not (workspace / "identity/normal-foreign-image").exists())


def drain_before_lifetime_edit(controller, workspace, check, measured):
    """Exercise the same drain from RNA layer removal, ID deletion, held-input remap and a deep scene copy."""
    window = ui.main_window()
    scene = window.scene
    main_thread = get_ident()
    for edit in ("background-layer", "target-delete", "held-input-remap", "full-scene-copy"):
        target = fx.plane(edit + " receiver")
        surface, _group, asked = nested_material(edit + " surface")
        target.data.materials.append(surface)
        background = None
        remap_state = None
        if edit == "background-layer":
            background = bpy.data.scenes.new("Background set for the bake")
            layer = background.view_layers[0]
            layer_name = layer.name
            background.view_layers.new("Next render layer")
            scene.background_set = background
        elif edit == "held-input-remap":
            cycle_col = bpy.data.collections.new("Bake remap cycle")
            scene.collection.children.link(cycle_col)
            cycle_col.objects.link(target)
            home = bpy.data.collections.new("Bake remap home")
            scene.collection.children.link(home)
            inner = bpy.data.collections.new("Bake remap kit inner")
            inst_inner = bpy.data.objects.new("Bake remap inst inner", None)
            inst_inner.instance_type = 'COLLECTION'
            inst_inner.instance_collection = cycle_col
            inner.objects.link(inst_inner)
            kit = bpy.data.collections.new("Bake remap kit")
            inst_kit = bpy.data.objects.new("Bake remap inst kit", None)
            inst_kit.instance_type = 'COLLECTION'
            inst_kit.instance_collection = inner
            kit.objects.link(inst_kit)
            outer = bpy.data.objects.new("Bake remap outer", None)
            outer.instance_type = 'COLLECTION'
            outer.instance_collection = kit
            home.objects.link(outer)
            remap_state = (cycle_col, home, kit, inner, outer, inst_kit, inst_inner)
        action = saved_exposure = None
        if edit == "full-scene-copy":
            saved_exposure = scene.cycles.film_exposure
            target["bake copy witness"] = True
            scene.cycles.film_exposure = 1.75
            assert scene.keyframe_insert(data_path="cycles.film_exposure", frame=scene.frame_current)
            action = scene.animation_data.action
            _where, curve = job_animated_settings.channels(scene, ["cycles.film_exposure"])[0]
            assert not curve.mute
            original_nodes = sorted(node.name for node in surface.node_tree.nodes)

        evaluated, changed = Event(), False

        def after_evaluation(changed_scene, graph):
            if (get_ident() != main_thread and changed_scene == scene and graph.mode == 'RENDER'
                    and not evaluated.is_set()):
                evaluated.set()
        bpy.app.handlers.depsgraph_update_post.append(after_evaluation)
        try:
            call, _executor, replies = review(controller, edit, target, [asked], resolution=[768, 768], samples=64)
            record = approve(controller, call, replies)
            for _ in wait_for_job(controller, record, replies):
                if evaluated.is_set() and not changed:
                    assert bpy.app.is_job_running("OBJECT_BAKE")
                    if edit == "background-layer":
                        background.view_layers.remove(layer)
                        assert background.view_layers.get(layer_name) is None
                    elif edit == "target-delete":
                        name = target.name
                        bpy.data.objects.remove(target, do_unlink=True)
                        assert bpy.data.objects.get(name) is None
                    elif edit == "held-input-remap":
                        cycle_col, home, kit, _inner, outer, _inst_kit, _inst_inner = remap_state
                        target.user_remap(outer)
                        check("held_input_remap_broke_cycle_keeping_outer_kit",
                              outer.instance_collection == kit
                              and outer not in cycle_col.objects[:]
                              and outer in home.objects[:])
                        bpy.context.view_layer.update()
                    else:
                        staged = {node.node_tree.name for node in surface.node_tree.nodes
                                  if node.type == 'GROUP' and node.node_tree.name.startswith("Angelo Bake ")}
                        assert staged and curve.mute and not no_scratch(scene)
                        prefs = bpy.context.preferences.edit
                        flags = prefs.use_duplicate_material, prefs.use_duplicate_action
                        try:
                            prefs.use_duplicate_material = prefs.use_duplicate_action = True
                            with bpy.context.temp_override(window=window):
                                assert bpy.ops.scene.new(type='FULL_COPY') == {'FINISHED'}
                        finally:
                            prefs.use_duplicate_material, prefs.use_duplicate_action = flags
                        copied = window.scene
                        receiver = next(obj for obj in copied.objects if obj.get("bake copy witness"))
                        copied_material = receiver.data.materials[0]
                        assert copied_material != surface and copied.animation_data.action != action
                        copy_facts = {"scene": copied.name, "groups": sorted(staged), "nodes": original_nodes}
                        check("full_copy_keeps_clean_nodes_settings_and_action",
                              clean_copy(copied, copy_facts, cleanup_done=False))
                        check("full_copy_restored_the_source_action_before_duplication", not curve.mute)
                        measured["copy_after_bake_drain"] = copy_facts
                        window.scene = scene
                    changed = True
                    check(edit + "_edit_returned_after_the_worker_drained", not bpy.app.is_job_running("OBJECT_BAKE"))
                yield
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(after_evaluation)
            if background is not None:
                scene.background_set = None
                bpy.data.scenes.remove(background)
            if remap_state is not None:
                cycle_col, home, kit, inner, outer, inst_kit, inst_inner = remap_state
                for ob in (outer, inst_kit, inst_inner):
                    if ob.name in bpy.data.objects:
                        bpy.data.objects.remove(ob, do_unlink=True)
                for col in (cycle_col, home, kit, inner):
                    if col.name in bpy.data.collections:
                        bpy.data.collections.remove(col)
        if edit == "full-scene-copy":
            try:
                while not no_scratch(scene):
                    yield
            finally:
                if scene.animation_data is not None and scene.animation_data.action == action:
                    scene.animation_data_clear()
                if action is not None and action.users == 0:
                    bpy.data.actions.remove(action)
                scene.cycles.film_exposure = saved_exposure
        check_interrupted(check, edit, workspace, record, changed and evaluated.is_set(), scene)


def clean_copy(scene, facts, *, cleanup_done=True):
    curves = job_animated_settings.channels(scene, ["cycles.film_exposure"])
    receiver = next(obj for obj in scene.objects if obj.get("bake copy witness"))
    nodes = receiver.data.materials[0].node_tree.nodes
    return (len(curves) == 1 and not curves[0][1].mute and scene.cycles.film_exposure == 1.75
            and job_settings.TAG not in scene and bake_maps_held.REFERENCES not in scene
            and sorted(node.name for node in nodes) == facts["nodes"]
            and (not cleanup_done or (no_scratch(scene)
                                     and not any(name in bpy.data.node_groups for name in facts["groups"]))))


def check_interrupted(check, label, workspace, record, edited, scene):
    check(label + "_left_no_outputs_or_scratch", edited and record["status"] == "failed"
          and record["reason"] == bake_maps_lifecycle.INPUTS_INTERRUPTED
          and record["receipt"].get("error_code") == "STALE_REVISION"
          and not (workspace / "identity" / label).exists() and no_scratch(scene))


def delete_sampled_image(controller, workspace, check):
    """Remove a shader image once Cycles is past destination setup and sampling a lighting pass."""
    label = "delete-sampled-image"
    target = fx.plane("Textured bake receiver")
    scene = ui.main_window().scene
    image = filled(bpy.data.images.new("Baked shader texture", 64, 64, float_buffer=True))
    tree = fx.Tree("Textured bake surface")
    texture = tree.nodes.new('ShaderNodeTexImage')
    texture.image = image
    target.data.materials.append(tree.surface(fx.principled(tree, **{"Base Color": texture.outputs["Color"]})))
    maps = [{"map": "COMBINED", "passes": ["DIRECT", "INDIRECT", "EMIT", "DIFFUSE", "GLOSSY"]}]
    call, _executor, replies = review(controller, label, target, [], light_maps=maps,
                                      resolution=[256, 256], samples=64, format="OPEN_EXR")
    record = approve(controller, call, replies)
    replacement = None
    for _ in wait_for_job(controller, record, replies):
        runner = job_ui.manager().runners.get(record["id"])
        progress = native().progress(scene, "OBJECT_BAKE")
        if (replacement is None and runner is not None and runner.run is not None
                and runner.run.step.bake_type == LIGHTS and progress is not None and progress > 0):
            name, uid = image.name, image.session_uid
            bpy.data.images.remove(image, do_unlink=True)
            check(label + "_returned_after_drain", not bpy.app.is_job_running("OBJECT_BAKE"))
            replacement = filled(bpy.data.images.new(name, 64, 64, float_buffer=True))
            assert replacement.session_uid != uid
            texture.image = replacement
        yield
    check_interrupted(check, label, workspace, record, replacement is not None and unaltered(replacement), scene)


def lighting_destinations(controller, workspace, check):
    maps = [{"map": "DIFFUSE", "passes": ["COLOR"]}, {"map": "COMBINED", "passes": ["EMIT"]}]
    for change, report in (("rename-pass", ""), ("remove-pass", "is missing or linked"),
                           ("remove-hits", "is missing or linked"), ("empty-slot", ""),
                           ("foreign-slot", "does not bake into the bake's image")):
        target = fx.plane("Lighting " + change)
        surface, spare = material(change + " used"), material(change + " unused")
        target.data.materials.append(surface)
        target.data.materials.append(None if change == "empty-slot" else spare)
        snapshots, untouched = [], []

        def edit(obj):
            if obj != target:
                return
            jobs = job_ui.manager()
            run = jobs.runners[jobs.running].run
            if run.step.bake_type != LIGHTS:
                return
            first, later = run.images
            images = [first, later, run.cover_image, run.hits_image]
            if change == "rename-pass":
                later.name = "Renamed lighting destination"
            elif change in {"remove-pass", "remove-hits"}:
                removed = later if change == "remove-pass" else run.hits_image
                images.remove(removed)
                name = removed.name
                bpy.data.images.remove(removed)
                images.append(bpy.data.images.new(name, 64, 64, float_buffer=True))
            elif change == "foreign-slot":
                foreign = bpy.data.images.new("Unused slot's own image", 64, 64, float_buffer=True)
                spare.node_tree.nodes.active.image = foreign
                images.append(foreign)
            snapshots.extend(filled(image) for image in images)

        def ended(obj):
            if obj == target and report and snapshots:
                untouched.append(all(unaltered(image) for image in snapshots))

        bpy.app.handlers.object_bake_pre.append(edit)
        bpy.app.handlers.object_bake_complete.append(ended)
        bpy.app.handlers.object_bake_cancel.append(ended)
        try:
            call, _executor, replies = review(controller, change, target, [], light_maps=maps, format="OPEN_EXR")
            record = approve(controller, call, replies)
            yield from wait_for_job(controller, record, replies)
        finally:
            bpy.app.handlers.object_bake_pre.remove(edit)
            bpy.app.handlers.object_bake_complete.remove(ended)
            bpy.app.handlers.object_bake_cancel.remove(ended)
        folder = workspace / "identity" / change
        if report:
            check(change + "_refused_before_any_surviving_destination_was_written", untouched == [True]
                  and record["status"] == "failed" and not folder.exists()
                  and any(report in item["text"] for item in record["receipt"].get("reports", [])))
        else:
            assert record["status"] == "done", record
            files = {entry["map"]: entry["file"] for entry in record["receipt"]["outputs"]}
            check(change + "_baked_both_passes", all(
                numpy.allclose(fx.read_file(folder / files[key])[32, 32, :3], expected, atol=0.02)
                for key, expected in (("DiffusePassColor", DIFFUSE), ("CombinedEmit", EMISSION))))
            if change == "empty-slot":
                check("an_unused_empty_slot_is_admitted", target.material_slots[1].material is None)
        check(change + "_released_lighting_ownership", no_scratch() and job_settings.TAG not in bpy.context.scene)


def _set_destination(surface, image):
    tree = surface.node_tree
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image, node.select = image, True
    tree.nodes.active = node
    return node


def destination_roles(controller, workspace, check):
    """The right face samples the image written by the left face, and writes a separate destination."""
    from bake_copy_scope_fixtures import hold_job_poll

    window = ui.main_window()
    scene = window.scene
    uv = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    for change in ("control", "sampled-edit", "stop-during-sampling", "stop-after-write"):
        label = "dual-role-" + change
        target = fx.split_plane(label, uv, uv)
        left, right = material(label + " left"), material(label + " right")
        target.data.materials.append(left)
        target.data.materials.append(right)
        source = filled(bpy.data.images.new(label + " input and output", 768, 768, float_buffer=True, is_data=True))
        sink = filled(bpy.data.images.new(label + " output", 768, 768, float_buffer=True, is_data=True))
        sampled = _set_destination(right, source)
        shader = next(node for node in right.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
        right.node_tree.links.new(sampled.outputs["Color"], shader.inputs["Emission Color"])
        _set_destination(left, source)
        _set_destination(right, sink)
        call, _executor, replies = review(controller, label, target, [], kind="BAKE_TEXTURE", bake_type="EMIT",
                                           samples=512, resolution=None)
        record = approve(controller, call, replies)
        try:
            with hold_job_poll() as (jobs, _poll):
                runner = jobs.runners[record["id"]]
                if change in {"sampled-edit", "stop-during-sampling"}:
                    while bake_maps_lifecycle.worker_running(runner):
                        progress = native().progress(scene, "OBJECT_BAKE") or 0
                        if 0 < progress < 1:
                            break
                        yield
                    check(label + "_edited_during_sampling", bake_maps_lifecycle.worker_running(runner))
                    filled(source if change == "sampled-edit" else sink, 0.75)
                    if change == "stop-during-sampling":
                        jobs.cancel(record["id"], by="fixture")
                while bake_maps_lifecycle.worker_running(runner):
                    yield
                if change == "sampled-edit":
                    check("sampled_destination_edit_blocks_its_dependent_write_before_rollback",
                          unaltered(source, 0.75) and unaltered(sink))
                elif change == "stop-after-write":
                    check("both_images_written_before_the_later_stop", not unaltered(source) and not unaltered(sink))
                    filled(sink, 0.875)
                    jobs.cancel(record["id"], by="fixture")
            yield from wait_for_job(controller, record, replies)
            if change == "control":
                check("same_image_can_be_read_and_written_without_invalidating_the_job",
                      record["status"] == "done" and not unaltered(source) and not unaltered(sink))
            elif change == "sampled-edit":
                check("dual_role_edit_refuses_publication", record["status"] == "failed"
                      and record["receipt"].get("error_code") == "STALE_REVISION"
                      and not (workspace / "identity" / label).exists())
            else:
                check(label + "_only_the_bakes_current_write_was_restored",
                      record["status"] == "cancelled" and unaltered(source)
                      and unaltered(sink, 0.875 if change == "stop-after-write" else 0.75))
        finally:
            bpy.data.objects.remove(target, do_unlink=True)
            bpy.data.images.remove(source)
            bpy.data.images.remove(sink)


def failed_load_rolls_back(controller, workspace, check):
    from bake_copy_scope_fixtures import hold_job_poll

    label = "failed-load-bake"
    scene = ui.main_window().scene
    target = fx.plane(label)
    surface = material(label)
    target.data.materials.append(surface)
    image = filled(bpy.data.images.new(label, 64, 64, float_buffer=True))
    _set_destination(surface, image)
    bad_file = workspace / "unreadable-bake.blend"
    bad_file.write_bytes(b"BLENDER-v530")
    call, _executor, replies = review(controller, label, target, [], kind="BAKE_TEXTURE", bake_type="EMIT",
                                       resolution=None)
    record = approve(controller, call, replies)
    try:
        with hold_job_poll() as (jobs, _poll):
            runner = jobs.runners[record["id"]]
            while bake_maps_lifecycle.worker_running(runner):
                yield
            check("failed_load_fixture_has_a_committed_write", not unaltered(image))
            try:
                result = bpy.ops.wm.open_mainfile(filepath=str(bad_file))
            except RuntimeError:
                result = {'CANCELLED'}
            check("failed_load_keeps_the_original_scene_and_rolls_back_the_bake", result == {'CANCELLED'}
                  and ui.main_window().scene == scene and unaltered(image)
                  and record["status"] == "interrupted" and record["reason"] == "file_closed")
            check("failed_load_retired_both_bake_owners", not runner.watching_inputs
                  and not bake_maps_lifecycle.copy_cleanup(runner.identity))
    finally:
        bpy.data.objects.remove(target, do_unlink=True)
        bpy.data.images.remove(image)


def destructive_edits_after_evaluation(controller, workspace, check, measured):
    """Probe sub-ID edits as soon as the GUI can run after a dense render evaluation."""
    window = ui.main_window()
    scene = window.scene
    target = fx.plane("Dense evaluation receiver")
    surface = material("Dense evaluation surface")
    target.data.materials.append(surface)
    width, height = 72, 60
    vertices = [(x / width, y / height, 0) for y in range(height + 1) for x in range(width + 1)]
    faces = []
    for y in range(height):
        for x in range(width):
            corner = y * (width + 1) + x
            faces.append((corner, corner + 1, corner + width + 2, corner + width + 1))
    objects = []
    for index in range(6):
        mesh = bpy.data.meshes.new(f"Dense bake input {index}")
        mesh.from_pydata(vertices, [], faces)
        obj = bpy.data.objects.new(mesh.name, mesh)
        scene.collection.objects.link(obj)
        obj.location.x = 3 + 2 * index
        modifier = obj.modifiers.new("Subdivision", 'SUBSURF')
        modifier.levels, modifier.render_levels = 1, 2
        mesh.materials.append(surface)
        mesh.materials.append(surface)
        objects.append(obj)
    node = surface.node_tree.nodes.new("ShaderNodeValue")
    main_thread, before, after = get_ident(), [], []

    def evaluation_pre(changed_scene):
        if get_ident() != main_thread and changed_scene == scene and not before:
            before.append(perf_counter())

    def evaluation_post(changed_scene, graph):
        if get_ident() != main_thread and changed_scene == scene and graph.mode == 'RENDER' and not after:
            after.append(perf_counter())

    bpy.app.handlers.depsgraph_update_pre.append(evaluation_pre)
    bpy.app.handlers.depsgraph_update_post.append(evaluation_post)
    edited = False
    try:
        call, _executor, replies = review(controller, "dense-evaluation-edits", target, [], kind="BAKE_TEXTURE",
                                           bake_type="EMIT", resolution=[768, 768], samples=256)
        record = approve(controller, call, replies)
        for _ in wait_for_job(controller, record, replies):
            if not edited and before:
                edit_started = perf_counter()
                check("gui_reaches_destructive_edits_after_native_evaluation", bool(after) and after[0] <= edit_started)
                if after:
                    measured["dense_bake_evaluation"] = {
                        "objects": len(objects), "input_faces": len(faces) * len(objects),
                        "evaluation_ms": round((after[0] - before[0]) * 1000, 3),
                        "evaluation_end_to_gui_edit_ms": round((edit_started - after[0]) * 1000, 3),
                    }
                objects[0].modifiers.remove(objects[0].modifiers[0])
                with bpy.context.temp_override(window=window, active_object=objects[1], object=objects[1],
                                               selected_editable_objects=[objects[1]]):
                    applied = bpy.ops.object.modifier_apply(modifier=objects[1].modifiers[0].name)
                with bpy.context.temp_override(window=window, active_object=objects[2], object=objects[2]):
                    removed = bpy.ops.object.material_slot_remove()
                previous = window.view_layer.objects.active
                window.view_layer.objects.active = objects[3]
                objects[3].select_set(True)
                try:
                    entered = bpy.ops.object.mode_set(mode='EDIT')
                    exited = bpy.ops.object.mode_set(mode='OBJECT')
                finally:
                    window.view_layer.objects.active = previous
                surface.node_tree.nodes.remove(node)
                edited = all(result == {'FINISHED'} for result in (applied, removed, entered, exited))
            yield
        check("dense_edit_fixture_exercised_each_sub_id_edit", edited)
    finally:
        bpy.app.handlers.depsgraph_update_pre.remove(evaluation_pre)
        bpy.app.handlers.depsgraph_update_post.remove(evaluation_post)
        for obj in objects + [target]:
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
