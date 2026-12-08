# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which bakes the input hooks guard (review r6 MUST 1 and 2), driven through the Bake Maps agent-start GUI suite.

A plain bake (the stock Bake button) keeps Blender's behaviour: unrelated edits and duplicates during it neither stop it
nor discard its result. A Bake Maps set restores its staged changes before any user-visible copy, including the
clipboard and Copy Material, so a paste never carries the bake's temporary graph.
"""

from contextlib import contextmanager
from threading import Event, get_ident
from unittest.mock import patch

import bpy
import numpy

import bake_maps_fixtures as fx
from bake_identity_fixtures import approve, nested_material, review, wait_for_job
from angelo_agent import bake_maps_lifecycle, job_bake_targets, job_settings, job_ui, ui
from _bpy import _angelo_jobs

SENTINEL = 0.25
STAGED_PREFIX = "Angelo Bake "


def _view3d(window):
    area = next(area for area in window.screen.areas if area.type == 'VIEW_3D')
    return area, next(region for region in area.regions if region.type == 'WINDOW')


def _pixels(image):
    values = numpy.empty(len(image.pixels), numpy.float32)
    image.pixels.foreach_get(values)
    return values


@contextmanager
def hold_stock_bake_before_write(target):
    """Pause after Cycles sampling, before Blender can publish the stock bake's pixels."""
    from cycles import engine

    uid = target.session_uid
    ready, resume = Event(), Event()
    bake = engine.bake

    def hold(render_engine, graph, obj, *args):
        bake(render_engine, graph, obj, *args)
        if obj.original.session_uid == uid:
            ready.set()
            if not resume.wait(30):
                raise RuntimeError("Stock bake fixture did not release Cycles")

    with patch.object(engine, "bake", hold):
        try:
            yield ready, resume
        finally:
            resume.set()


def stock_bake_keeps_blenders_behaviour(check):
    """A stock bake survives frame, transform and copy edits between sampling and image writeback."""
    window = ui.main_window()
    scene = window.scene
    target = fx.plane("Stock bake receiver")
    other = fx.plane("Unrelated object", location=(4.0, 0.0, 0.0))
    tree = fx.Tree("Stock bake surface")
    expected = (0.6, 0.3, 0.1, 1.0)
    material = tree.surface(tree.node("ShaderNodeEmission", Color=expected).outputs[0])
    image = bpy.data.images.new("Stock bake image", 256, 128, alpha=True, float_buffer=True, is_data=True)
    image.pixels.foreach_set(numpy.full(len(image.pixels), SENTINEL, numpy.float32))
    image.update()
    baked_into = tree.nodes.new('ShaderNodeTexImage')
    baked_into.image = image
    for node in tree.nodes:
        node.select = node == baked_into
    tree.nodes.active = baked_into
    target.data.materials.append(material)
    ended, copies, samples = [], [], []
    render_engine, frame = scene.render.engine, scene.frame_current
    cycle_settings = {"samples": 4, "use_sample_subset": False, "use_adaptive_sampling": False, "time_limit": 0.0}
    saved_settings = {key: getattr(scene.cycles, key) for key in cycle_settings}

    def complete(*_args):
        ended.append("complete")

    def cancel(*_args):
        ended.append("cancel")

    bpy.app.handlers.object_bake_complete.append(complete)
    bpy.app.handlers.object_bake_cancel.append(cancel)
    edited = False

    def sample_job():
        running = bpy.app.is_job_running("OBJECT_BAKE")
        progress = _angelo_jobs.progress(scene, "OBJECT_BAKE")
        if not samples or (running, progress) != samples[-1]:
            samples.append((running, progress))
        return running

    try:
        scene.render.engine = 'CYCLES'
        for key, value in cycle_settings.items():
            setattr(scene.cycles, key, value)
        with hold_stock_bake_before_write(target) as (ready, resume):
            with bpy.context.temp_override(window=window, active_object=target, object=target,
                                           selected_objects=[target], selected_editable_objects=[target]):
                started = bpy.ops.object.bake('INVOKE_DEFAULT', type='EMIT', margin=0, target='IMAGE_TEXTURES',
                                              save_mode='INTERNAL', use_clear=False,
                                              use_selected_to_active=False) == {'RUNNING_MODAL'}
            check("stock_bake_started", started)
            while started and sample_job():
                if ready.is_set() and not resume.is_set():
                    scene.frame_set(scene.frame_current + 1)
                    other.location.x += 1.0
                    for source in (other, target):
                        duplicate = source.copy()
                        scene.collection.objects.link(duplicate)
                        copies.append(duplicate)
                    edited = sample_job()
                    resume.set()
                yield
        check("stock_bake_edited_while_running", edited)
        check("stock_bake_completed_after_unrelated_edits", ended == ["complete"])
        width, height = image.size
        channels = image.channels
        pixels = _pixels(image)
        centre, changed = None, 0
        if width and height and channels and pixels.size == width * height * channels:
            pixels = pixels.reshape(height, width, channels)
            centre = pixels[height // 2, width // 2].tolist()
            changed = int(numpy.count_nonzero(numpy.any(pixels != SENTINEL, axis=-1)))
        print("ANGELO_STOCK_BAKE", {
            "job_running_and_progress": samples, "sampling_finished": ready.is_set(),
            "edited_while_running": edited, "end_callbacks": ended, "centre_pixel": centre,
            "non_sentinel_pixels": changed, "active_node": getattr(tree.nodes.active, "name", None),
            "selected_nodes": [node.name for node in tree.nodes if node.select],
            "destination_node": baked_into.name, "image_size": (width, height), "channels": channels,
            "native_reports": _angelo_jobs.job_reports(scene, "OBJECT_BAKE"),
        }, flush=True)
        check("stock_bake_wrote_its_pixels", changed > 0 and channels == len(expected)
              and numpy.allclose(centre, expected, atol=0.02))
    finally:
        bpy.app.handlers.object_bake_complete.remove(complete)
        bpy.app.handlers.object_bake_cancel.remove(cancel)
        for key, value in saved_settings.items():
            setattr(scene.cycles, key, value)
        scene.render.engine = render_engine
        scene.frame_set(frame)
        for obj in copies + [other, target]:
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.images.remove(image)


def flat_target_invoked_custom_cage_rename(check):
    """Renaming a custom cage in object_bake_pre never breaks an invoked selected-to-active bake onto a flat target."""
    window = ui.main_window()
    scene = window.scene
    expected = (0.1, 0.2, 0.9, 1.0)
    render_engine = scene.render.engine
    cycle_settings = {"samples": 1, "use_sample_subset": False, "use_adaptive_sampling": False,
                      "time_limit": 0.0, "use_denoising": False}
    saved_settings = {key: getattr(scene.cycles, key) for key in cycle_settings}
    try:
        scene.render.engine = 'CYCLES'
        for key, value in cycle_settings.items():
            setattr(scene.cycles, key, value)
        for mode in ("rename-missing", "rename-impostor"):
            label = "flat-invoked-cage-" + mode
            low = fx.plane(label + " receiver")
            low.scale = (1.0, 1.0, 0.0)
            cage = fx.plane(label + " cage", location=(0.0, 0.0, 0.2))
            old_cage_name = cage.name
            high = fx.plane(label + " source", location=(0.0, 0.0, 0.1))
            impostor = None
            if mode == "rename-impostor":
                impostor = bpy.data.objects.new(label + " impostor", None)
                scene.collection.objects.link(impostor)
            low_tree = fx.Tree(label + " low")
            low_mat = low_tree.surface(fx.principled(low_tree, **{"Base Color": (0.1, 0.1, 0.1, 1.0)}))
            low.data.materials.append(low_mat)
            high_tree = fx.Tree(label + " high")
            high_mat = high_tree.surface(high_tree.node("ShaderNodeEmission", Color=expected).outputs[0])
            high.data.materials.append(high_mat)
            image = bpy.data.images.new(label + " dest", 64, 64, alpha=True, float_buffer=True, is_data=True)
            image.pixels.foreach_set(numpy.full(len(image.pixels), SENTINEL, numpy.float32))
            image.update()
            baked_into = low_tree.nodes.new('ShaderNodeTexImage')
            baked_into.image = image
            for node in low_tree.nodes:
                node.select = node == baked_into
            low_tree.nodes.active = baked_into
            window.view_layer.update()
            renamed, ended = [], []

            def on_pre(obj):
                if obj == low and not renamed:
                    cage.name = old_cage_name + " renamed"
                    if impostor is not None:
                        impostor.name = old_cage_name
                    renamed.append(cage.name)

            def on_complete(obj):
                if obj == low:
                    ended.append("complete")

            def on_cancel(obj):
                if obj == low:
                    ended.append("cancel")

            bpy.app.handlers.object_bake_pre.append(on_pre)
            bpy.app.handlers.object_bake_complete.append(on_complete)
            bpy.app.handlers.object_bake_cancel.append(on_cancel)
            try:
                with bpy.context.temp_override(window=window, active_object=low, object=low,
                                               selected_objects=[high, low], selected_editable_objects=[high, low]):
                    started = bpy.ops.object.bake(
                        'INVOKE_DEFAULT', type='EMIT', margin=2, target='IMAGE_TEXTURES', save_mode='INTERNAL',
                        use_clear=True, use_selected_to_active=True, use_cage=True, cage_object=old_cage_name,
                        max_ray_distance=0.5,
                    ) == {'RUNNING_MODAL'}
                while started and bpy.app.is_job_running("OBJECT_BAKE"):
                    yield
                reports = _angelo_jobs.job_reports(scene, "OBJECT_BAKE")
                centre = _pixels(image).reshape(64, 64, 4)[32, 32]
                old_gone_or_impostor = (old_cage_name not in bpy.data.objects if impostor is None
                                        else bpy.data.objects.get(old_cage_name) == impostor)
                check(label + "_baked_with_renamed_cage",
                      started and renamed == [cage.name] and old_gone_or_impostor
                      and ended == ["complete"] and reports == []
                      and numpy.allclose(centre, expected, atol=0.02))
            finally:
                for lst, fn in ((bpy.app.handlers.object_bake_pre, on_pre),
                                (bpy.app.handlers.object_bake_complete, on_complete),
                                (bpy.app.handlers.object_bake_cancel, on_cancel)):
                    if fn in lst:
                        lst.remove(fn)
                for obj in [o for o in (impostor, high, cage, low) if o is not None and o.name in bpy.data.objects]:
                    bpy.data.objects.remove(obj, do_unlink=True)
                for mat in (low_mat, high_mat):
                    if mat.name in bpy.data.materials:
                        bpy.data.materials.remove(mat)
                if image.name in bpy.data.images:
                    bpy.data.images.remove(image)
    finally:
        for key, value in saved_settings.items():
            setattr(scene.cycles, key, value)
        scene.render.engine = render_engine



def _tree_state(material):
    tree = material.node_tree
    return (
        tuple(sorted((node.name, node.bl_idname) for node in tree.nodes)),
        tuple(sorted((link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier)
                     for link in tree.links)),
        tuple(sorted((node.name, node.image.name.partition(".")[0])
                     for node in tree.nodes if node.type == 'TEX_IMAGE' and node.image is not None)),
        tuple(sorted((node.name, node.node_tree.name.startswith(STAGED_PREFIX))
                     for node in tree.nodes if node.type == 'GROUP' and node.node_tree is not None)),
    )


@contextmanager
def _shader_editor(window, target):
    area, _region = _view3d(window)
    previous = window.view_layer.objects.active
    window.view_layer.objects.active = target
    area.ui_type = 'ShaderNodeTree'
    try:
        region = next(region for region in area.regions if region.type == 'WINDOW')
        with bpy.context.temp_override(window=window, area=area, region=region, active_object=target, object=target):
            yield
    finally:
        area.type = 'VIEW_3D'
        window.view_layer.objects.active = previous


def _material_buffer(window, target, material, *, paste=False):
    with bpy.context.temp_override(window=window, object=target, active_object=target, material=material):
        operator = bpy.ops.material.paste if paste else bpy.ops.material.copy
        assert operator() == {'FINISHED'}


def _object_buffer(window, target=None):
    area, region = _view3d(window)
    if target is not None:
        with bpy.context.temp_override(window=window, area=area, region=region, active_object=target,
                                       object=target, selected_objects=[target]):
            assert bpy.ops.view3d.copybuffer() == {'FINISHED'}
        return None
    before = set(bpy.data.objects)
    with bpy.context.temp_override(window=window, area=area, region=region):
        assert bpy.ops.view3d.pastebuffer() == {'FINISHED'}
    return [obj for obj in bpy.data.objects if obj not in before]


def _add_image_witness(material, label):
    image = bpy.data.images.new(label + " original image", 16, 8)
    image.pack()
    node = material.node_tree.nodes.new('ShaderNodeTexImage')
    node.image = image


def clipboard_copies_restore_staging(controller, workspace, check):
    """Each writer sees a fresh staged graph. The cross-scene copy reaches it through a material dependency."""
    window = ui.main_window()
    for operation in ("object", "material", "node", "dependency"):
        label = "clipboard-" + operation
        target = fx.plane(label + " receiver")
        surface, _group, asked = nested_material(label + " surface")
        target.data.materials.append(surface)
        _add_image_witness(surface, label)
        original = _tree_state(surface)
        for node in surface.node_tree.nodes:
            node.select = True
        other_scene, external, pasted = None, None, []
        paste_into = bpy.data.materials.new(label + " paste target")
        paste_into.use_nodes = True
        if operation == "dependency":
            other_scene = bpy.data.scenes.new(label)
            external = bpy.data.objects.new(label + " external object", target.data.copy())
            other_scene.collection.objects.link(external)
        call, _executor, replies = review(controller, label, target, [asked])
        record = approve(controller, call, replies)
        copied = False
        try:
            for _ in wait_for_job(controller, record, replies):
                scratch_group = next((node.node_tree for node in surface.node_tree.nodes
                                      if node.type == 'GROUP' and node.node_tree is not None
                                      and node.node_tree.name.startswith(STAGED_PREFIX)), None)
                if scratch_group is not None and not copied:
                    scratch_name = scratch_group.name
                    if operation == "material":
                        _material_buffer(window, target, surface)
                    elif operation == "node":
                        with _shader_editor(window, target):
                            assert bpy.context.space_data.edit_tree == surface.node_tree
                            assert bpy.ops.node.clipboard_copy() == {'FINISHED'}
                    else:
                        _object_buffer(window, external if external is not None else target)
                    copied = True
                    check(label + "_source_restored_before_copy", _tree_state(surface) == original)
                    check(label + "_scratch_id_survives_the_outer_copy", bpy.data.node_groups.get(scratch_name)
                          == scratch_group)
                yield
            check(label + "_copied_while_staged", copied)
            if copied:
                if operation == "material":
                    _material_buffer(window, target, paste_into, paste=True)
                    actual = paste_into
                elif operation == "node":
                    target.data.materials[0] = paste_into
                    paste_into.node_tree.nodes.clear()
                    with _shader_editor(window, target):
                        assert bpy.ops.node.clipboard_paste() == {'FINISHED'}
                    actual = paste_into
                else:
                    pasted = _object_buffer(window)
                    actual = pasted[0].active_material if len(pasted) == 1 else None
                check(label + "_pasted_nodes_links_and_images", actual is not None and _tree_state(actual) == original)
        finally:
            for obj in pasted + [target] + ([external] if external is not None else []):
                bpy.data.objects.remove(obj, do_unlink=True)
            if other_scene is not None:
                bpy.data.scenes.remove(other_scene)


def texture_runner_guards_staging(controller, workspace, check):
    window = ui.main_window()
    scene = window.scene
    for operation in ("copy", "input-change"):
        label = "texture-" + operation
        target = fx.plane(label + " receiver")
        tree = fx.Tree(label + " surface")
        surface = tree.surface(fx.principled(tree, **{"Emission Color": (0.4, 0.2, 0.1, 1), "Emission Strength": 1}))
        target.data.materials.append(surface)
        _add_image_witness(surface, label)
        original = _tree_state(surface)
        evaluated, acted = Event(), False
        main_thread = get_ident()

        def after_evaluation(changed_scene, graph):
            if get_ident() != main_thread and changed_scene == scene and graph.mode == 'RENDER':
                evaluated.set()

        bpy.app.handlers.depsgraph_update_post.append(after_evaluation)
        try:
            call, _executor, replies = review(controller, label, target, [], kind="BAKE_TEXTURE", bake_type="EMIT",
                                               resolution=[512, 512], samples=128)
            record = approve(controller, call, replies)
            for _ in wait_for_job(controller, record, replies):
                staged = job_bake_targets.TEMPORARY_NODE in surface.node_tree.nodes
                if staged and not acted and bpy.app.is_job_running("OBJECT_BAKE"):
                    if operation == "copy":
                        _material_buffer(window, target, surface)
                        acted = True
                    elif evaluated.is_set():
                        shader = next(node for node in surface.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
                        shader.inputs["Emission Strength"].default_value = 0.7
                        acted = True
                yield
            check(label + "_acted_while_staged", acted)
            reason = (bake_maps_lifecycle.INPUTS_INTERRUPTED if operation == "copy"
                      else bake_maps_lifecycle.SAMPLED_INPUTS_CHANGED)
            check(label + "_reports_input_refusal", record["status"] == "failed" and record["reason"] == reason
                  and record["receipt"].get("error_code") == "STALE_REVISION"
                  and not (workspace / "identity" / label).exists())
            check(label + "_source_restored", _tree_state(surface) == original)
            if operation == "copy" and acted:
                paste_into = bpy.data.materials.new(label + " paste target")
                paste_into.use_nodes = True
                _material_buffer(window, target, paste_into, paste=True)
                check(label + "_pasted_nodes_links_and_images", _tree_state(paste_into) == original)
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(after_evaluation)
            bpy.data.objects.remove(target, do_unlink=True)


@contextmanager
def hold_job_poll():
    """Let the native worker and GUI run while holding the manager's next observation."""
    jobs = job_ui.manager()
    poll = jobs.poll
    with patch.object(jobs, "poll", lambda: True):
        yield jobs, poll


def _select_node(tree, selected):
    for node in tree.nodes:
        node.select = node == selected


def selected_node_dependencies(controller, workspace, check):
    label = "node-copy-selection"
    window = ui.main_window()
    target = fx.plane(label)
    surface, _group, asked = nested_material(label)
    target.data.materials.append(surface)
    _add_image_witness(surface, label)
    tree = surface.node_tree
    independent = tree.nodes.new("ShaderNodeValue")
    tree.nodes.active = next(node for node in tree.nodes if node.type == 'GROUP')
    original_ids = {node.angelo_identifier for node in tree.nodes}
    call, _executor, replies = review(controller, label, target, [asked])
    record = approve(controller, call, replies)
    try:
        with hold_job_poll() as (jobs, _poll):
            runner = jobs.runners[record["id"]]
            while runner.run is None:
                _poll()
                yield
            output = next(node for node in tree.nodes
                          if node.type == 'OUTPUT_MATERIAL' and node.angelo_identifier not in original_ids)
            with _shader_editor(window, target):
                _select_node(tree, independent)
                check("unrelated_selected_node_copies", bpy.ops.node.clipboard_copy() == {'FINISHED'})
                check("unselected_bake_node_does_not_stop_the_job", output in list(tree.nodes)
                      and record["status"] == "running" and not bake_maps_lifecycle.texture_input_refusal(runner))
                _select_node(tree, output)
                copied = bpy.ops.node.clipboard_copy()
                check("selected_temporary_output_without_id_links_drains_and_vanishes",
                      copied == {'CANCELLED'} and {node.angelo_identifier for node in tree.nodes} == original_ids)
        yield from wait_for_job(controller, record, replies)
        check("only_the_staged_selection_stopped_the_bake", record["status"] == "failed"
              and record["receipt"].get("error_code") == "STALE_REVISION"
              and not (workspace / "identity" / label).exists())
    finally:
        bpy.data.objects.remove(target, do_unlink=True)


def refused_restore_with_later_stock_bake(controller, workspace, check):
    from bake_legacy_copy_fixtures import refused_legacy_copies, seeded_clipboards

    label = "copy-refused-restore"
    window = ui.main_window()
    target = fx.plane(label)
    surface, _group, _asked = nested_material(label)
    target.data.materials.append(surface)
    stock_target = fx.plane(label + " stock", location=(4.0, 0.0, 0.0))
    stock_material, _group, _asked = nested_material(label + " stock")
    stock_target.data.materials.append(stock_material)
    stock_image = bpy.data.images.new(label + " stock destination", 768, 768, float_buffer=True)
    image_node = stock_material.node_tree.nodes.new("ShaderNodeTexImage")
    image_node.image = stock_image
    stock_material.node_tree.nodes.active, image_node.select = image_node, True
    original = _tree_state(surface)
    try:
        with seeded_clipboards(window, stock_target, stock_material) as (rig, clipboards), \
                hold_job_poll() as (jobs, poll):
            call, _executor, replies = review(controller, label, target, [], kind="BAKE_TEXTURE", bake_type="EMIT",
                                               samples=2048)
            record = approve(controller, call, replies)
            runner = jobs.runners[record["id"]]
            while not getattr(runner, "watching_inputs", False):
                poll()
                yield
            while bake_maps_lifecycle.worker_running(runner):
                yield
            bad_path = workspace / "refused-copy.blend"
            with patch.dict(bake_maps_lifecycle._copy_restorers,
                            {runner.identity: bake_maps_lifecycle.guard_work.work(lambda: False)}):
                try:
                    bpy.data.libraries.write(str(bad_path), {surface})
                except (OSError, RuntimeError):
                    refused = True
                else:
                    refused = False
                check("declined_restoration_aborts_library_write", refused and not bad_path.exists())
                material_count = len(bpy.data.materials)
                try:
                    copied = surface.copy()
                except RuntimeError:
                    copied = None
                check("declined_restoration_aborts_rna_copy", copied is None
                      and len(bpy.data.materials) == material_count)
                yield from refused_legacy_copies(window, target, surface, stock_target, rig, clipboards, check)
                check("declined_attempt_did_not_consume_restoration", _tree_state(surface) != original)
            clean_path = workspace / "clean-copy.blend"
            with hold_stock_bake_before_write(stock_target) as (ready, resume):
                with bpy.context.temp_override(window=window, active_object=stock_target, object=stock_target,
                                               selected_objects=[stock_target],
                                               selected_editable_objects=[stock_target]):
                    assert bpy.ops.object.bake('INVOKE_DEFAULT', type='EMIT', use_clear=False, margin=0,
                                              use_selected_to_active=False, target='IMAGE_TEXTURES',
                                              save_mode='INTERNAL') == {'RUNNING_MODAL'}
                while not ready.is_set() and bpy.app.is_job_running("OBJECT_BAKE"):
                    yield
                stock_was_running = ready.is_set() and bpy.app.is_job_running("OBJECT_BAKE")
                bpy.data.libraries.write(str(clean_path), {surface})
                check("retry_restores_while_a_different_native_bake_runs",
                      stock_was_running and bpy.app.is_job_running("OBJECT_BAKE")
                      and clean_path.is_file() and _tree_state(surface) == original)
                resume.set()
                while bpy.app.is_job_running("OBJECT_BAKE"):
                    yield
        yield from wait_for_job(controller, record, replies)
    finally:
        bpy.data.objects.remove(stock_target, do_unlink=True)
        bpy.data.objects.remove(target, do_unlink=True)
        bpy.data.images.remove(stock_image)


def escape_then_copy_and_queued_cleanup(controller, workspace, check):
    label = "escape-then-copy"
    window = ui.main_window()
    scene = window.scene
    target = fx.plane(label)
    surface, _group, _asked = nested_material(label)
    target.data.materials.append(surface)
    call, _executor, replies = review(controller, label, target, [], kind="BAKE_TEXTURE", bake_type="EMIT",
                                       resolution=[1024, 1024], samples=2048)
    record = approve(controller, call, replies)
    try:
        with hold_job_poll() as (jobs, poll):
            runner = jobs.runners[record["id"]]
            later, _executor, next_replies = review(controller, label + "-successor", target, [],
                                                     kind="BAKE_TEXTURE", bake_type="EMIT", queue=True)
            successor = approve(controller, later, next_replies)
            area, region = _view3d(window)
            window.event_simulate(type='ESC', value='PRESS', x=region.x + region.width // 2,
                                  y=region.y + region.height // 2)
            while not bake_maps_lifecycle.inputs_cancelled(runner) and bake_maps_lifecycle.worker_running(runner):
                yield
            check("escape_latched_on_its_guarded_job", bake_maps_lifecycle.inputs_cancelled(runner))
            with bpy.context.temp_override(window=window, area=area, region=region):
                bpy.data.libraries.write(str(workspace / "escape-copy.blend"), {surface})
            poll()
            check("copy_after_escape_keeps_the_cancelled_outcome", record["status"] == "cancelled"
                  and record["receipt"].get("error_code") != "STALE_REVISION")
            check("queued_successor_waits_during_deferred_cleanup",
                  scene.session_uid in job_settings.deferred_scenes and successor["status"] == "queued")
        yield from wait_for_job(controller, record, replies)
        yield from wait_for_job(controller, successor, next_replies)
        check("successor_started_after_scratch_cleanup", successor["status"] == "done")
    finally:
        bpy.data.objects.remove(target, do_unlink=True)


def copy_restore_without_window_or_scene(controller, workspace, check):
    """Copy restoration succeeds even when the caller context has window=None and scene=None."""
    label = "copy-no-scene-context"
    window = ui.main_window()
    scene = window.scene
    target = fx.plane(label)
    surface, _group, asked = nested_material(label)
    target.data.materials.append(surface)
    _add_image_witness(surface, label)
    original = _tree_state(surface)
    other_scene = bpy.data.scenes.new(label + " other")
    copied_material = None
    call, _executor, replies = review(controller, label, target, [asked])
    record = approve(controller, call, replies)
    try:
        copied = False
        null_context = False
        for _ in wait_for_job(controller, record, replies):
            scratch_group = next((node.node_tree for node in surface.node_tree.nodes
                                  if node.type == 'GROUP' and node.node_tree is not None
                                  and node.node_tree.name.startswith(STAGED_PREFIX)), None)
            if scratch_group is not None and not copied:
                window.scene = other_scene   # No window displays the bake's scene either.
                try:
                    # Do not read bpy.context.view_layer before copying so the copy path itself runs first.
                    with bpy.context.temp_override(window=None):
                        with bpy.context.temp_override(scene=None):
                            null_context = bpy.context.window is None and bpy.context.scene is None
                            copied_material = surface.copy()
                finally:
                    window.scene = scene
                copied = True
                check("copy_without_window_or_scene_restored_source_and_copy",
                      null_context and copied_material is not None
                      and _tree_state(surface) == original and _tree_state(copied_material) == original)
                check("copy_without_window_or_scene_preserved_outer_context",
                      bpy.context.window == window and bpy.context.scene == scene)
                with bpy.context.temp_override(window=None):
                    with bpy.context.temp_override(scene=None):
                        check("null_scene_context_view_layer_is_none", bpy.context.view_layer is None)
                with bpy.context.temp_override(scene=other_scene, view_layer=other_scene.view_layers[0]):
                    with bpy.context.temp_override(scene=None):
                        check("inherited_view_layer_with_null_scene_is_none",
                              bpy.context.scene is None and bpy.context.view_layer is None)
            yield
        check("copy_without_window_or_scene_stopped_the_bake_cleanly",
              copied and record["status"] == "failed" and record["receipt"].get("error_code") == "STALE_REVISION"
              and not (workspace / "identity" / label).exists())
    finally:
        if window.scene != scene:
            window.scene = scene
        if copied_material is not None and copied_material.name in bpy.data.materials:
            bpy.data.materials.remove(copied_material)
        bpy.data.objects.remove(target, do_unlink=True)
        if other_scene.name in bpy.data.scenes:
            bpy.data.scenes.remove(other_scene)


def delete_source_after_single_bake_commit(controller, workspace, check):
    """Deleting a high-poly source after single-image commit keeps pixels; Stop and destination edits still apply."""
    from angelo_agent.action_world import image_id
    from angelo_agent.scene_queries import object_handle

    window = ui.main_window()
    high_color = (0.6, 0.3, 0.1, 1.0)
    for mode in ("delete-before-teardown", "keep-and-copy", "explicit-stop", "destination-edit"):
        label = "post-commit-" + mode
        size = 64
        half = size // 2
        target = fx.plane(label + " receiver")
        low_tree = fx.Tree(label + " low")
        surface = low_tree.surface(fx.principled(low_tree, **{"Base Color": (0.1, 0.1, 0.1, 1)}))
        target.data.materials.append(surface)
        _add_image_witness(surface, label)
        original = _tree_state(surface)

        high = fx.plane(label + " high", location=(0.0, 0.0, 0.03))
        high_tree = fx.Tree(label + " high")
        high_mat = high_tree.surface(high_tree.node("ShaderNodeEmission", Color=high_color).outputs[0])
        high.data.materials.append(high_mat)

        image = bpy.data.images.new(label + " destination", size, size, alpha=True, float_buffer=True, is_data=True)
        image.pixels.foreach_set(numpy.full(len(image.pixels), SENTINEL, numpy.float32))
        image.update()
        paste_into = None
        end_callbacks = []

        def on_complete(obj):
            if obj == target:
                end_callbacks.append("complete")

        def on_cancel(obj):
            if obj == target:
                end_callbacks.append("cancel")

        if mode == "delete-before-teardown":
            bpy.app.handlers.object_bake_complete.append(on_complete)
            bpy.app.handlers.object_bake_cancel.append(on_cancel)
        held_job_id = None
        try:
            call, _executor, replies = review(
                controller, label, target, [], kind="BAKE_TEXTURE", bake_type="EMIT",
                resolution=None, image=image_id(image), sources=[object_handle(high)],
                extrusion=0.1, ray_distance=0.2, samples=1,
            )
            record = approve(controller, call, replies)
            if mode == "delete-before-teardown":
                # Synchronize deterministically at the native commit-to-teardown boundary: arm HOLD_AFTER_COMMIT
                # before the first event-loop yield (while the main thread still holds the job lock), then wait
                # for the native committed latch before deleting high so bake_interrupt_inputs wakes and drains
                # the committed worker inside bake_job_end.
                with hold_job_poll() as (jobs, _poll):
                    runner = jobs.runners[record["id"]]
                    held_job_id = runner.identity
                    held = _angelo_jobs.bake_inputs(held_job_id, "HOLD_AFTER_COMMIT")
                    while not bake_maps_lifecycle.inputs_committed(runner) and bake_maps_lifecycle.worker_running(runner):
                        yield
                    committed_before_delete = bake_maps_lifecycle.inputs_committed(runner)
                    centre_before = _pixels(image).reshape(size, size, 4)[half, half]
                    pixel_witness = bool(numpy.allclose(centre_before, high_color, atol=0.02))
                    worker_before_delete = bake_maps_lifecycle.worker_running(runner)
                    callbacks_before_delete = list(end_callbacks)
                    bpy.data.objects.remove(high, do_unlink=True)
                    high = None
                    worker_after_delete = bake_maps_lifecycle.worker_running(runner)
                yield from wait_for_job(controller, record, replies)
                final_centre = _pixels(image).reshape(size, size, 4)[half, half]
                receipt = record.get("receipt") or {}
                outputs = receipt.get("outputs") or []
                check(label + "_drained_committed_worker_before_teardown",
                      held and committed_before_delete and pixel_witness
                      and worker_before_delete and not worker_after_delete
                      and callbacks_before_delete == [] and end_callbacks == [])
                check(label + "_finished_with_receipt_and_committed_pixels",
                      record["status"] == "done" and record["reason"] == ""
                      and receipt.get("images") == [image.name]
                      and len(outputs) == 1 and outputs[0].get("name") == image.name
                      and outputs[0].get("map") == "EMIT"
                      and numpy.allclose(final_centre, high_color, atol=0.02)
                      and _tree_state(surface) == original and job_settings.TAG not in window.scene)
                continue
            with hold_job_poll() as (jobs, _poll):
                runner = jobs.runners[record["id"]]
                while bake_maps_lifecycle.worker_running(runner):
                    yield
                committed_flag = bake_maps_lifecycle.inputs_committed(runner)
                before_delete = _pixels(image).reshape(size, size, 4)[half, half]
                check(label + "_committed_before_source_delete",
                      committed_flag and numpy.allclose(before_delete, high_color, atol=0.02))
                bpy.data.objects.remove(high, do_unlink=True)
                high = None
                if mode == "keep-and-copy":
                    _material_buffer(window, target, surface)
                    check(label + "_copy_restored_staged_node_without_rolling_back",
                          _tree_state(surface) == original
                          and numpy.allclose(_pixels(image).reshape(size, size, 4)[half, half], high_color, atol=0.02))
                elif mode == "explicit-stop":
                    jobs.cancel(record["id"], by="fixture")
                else:
                    image.pixels.foreach_set(numpy.full(len(image.pixels), 0.875, numpy.float32))
                    image.update()
            yield from wait_for_job(controller, record, replies)
            centre = _pixels(image).reshape(size, size, 4)[half, half]
            if mode == "keep-and-copy":
                paste_into = bpy.data.materials.new(label + " paste")
                paste_into.use_nodes = True
                _material_buffer(window, target, paste_into, paste=True)
                check(label + "_finished_and_kept_committed_pixels",
                      record["status"] == "done" and numpy.allclose(centre, high_color, atol=0.02)
                      and _tree_state(surface) == original and _tree_state(paste_into) == original
                      and job_settings.TAG not in window.scene)
            elif mode == "explicit-stop":
                check(label + "_stop_still_cancelled_and_rolled_back",
                      record["status"] == "cancelled" and numpy.all(_pixels(image) == SENTINEL)
                      and _tree_state(surface) == original and job_settings.TAG not in window.scene)
            else:
                check(label + "_destination_edit_still_refused_and_preserved",
                      record["status"] == "failed" and record["receipt"].get("error_code") == "STALE_REVISION"
                      and numpy.all(_pixels(image) == 0.875) and _tree_state(surface) == original
                      and job_settings.TAG not in window.scene)
        finally:
            if held_job_id is not None:
                _angelo_jobs.bake_inputs(held_job_id, "RELEASE_AFTER_COMMIT")
            if mode == "delete-before-teardown":
                if on_complete in bpy.app.handlers.object_bake_complete:
                    bpy.app.handlers.object_bake_complete.remove(on_complete)
                if on_cancel in bpy.app.handlers.object_bake_cancel:
                    bpy.app.handlers.object_bake_cancel.remove(on_cancel)
            if high is not None and high.name in bpy.data.objects:
                bpy.data.objects.remove(high, do_unlink=True)
            bpy.data.objects.remove(target, do_unlink=True)
            if paste_into is not None and paste_into.name in bpy.data.materials:
                bpy.data.materials.remove(paste_into)
            if image.name in bpy.data.images:
                bpy.data.images.remove(image)
